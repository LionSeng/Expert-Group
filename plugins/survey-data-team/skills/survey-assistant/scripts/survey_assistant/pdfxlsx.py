"""PDF 转 Excel 问卷适配器（第三种真实格式）。

与另两种格式的区别：
  - platform.py : 平台「题目导出表」+ 独立 equation 表，逻辑是布尔表达式
  - parse.py    : 自由文本 / 结构化表格，逻辑写在题干括注里
  - 本模块      : PDF 转成的 Excel。合并单元格把一行的左右栏拆到多列，
                  一个单元格塞了多题/多选项（用 \\n 分隔），题号写成
                  「Q4a｜标题」，显示逻辑是独立的「Q3选择…者展示 · 单选」行。

策略：不复用 parse_lines（它的矩阵识别会被多列空格骗到），而是先做
「布局还原」把 xlsx 拍平成线性文本行，再按本格式的句式单独解析。
共用 spec.py 数据模型与 flowchart.py 报告层。
"""

from __future__ import annotations

import os
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from .spec import (END, L_DISPLAY, L_SKIP, T_DROPDOWN, T_MULTI, T_SINGLE,
                   T_UNKNOWN, Condition, LogicRule, Option, Question, Spec,
                   now_str)

QID = r"[A-Za-z]{1,4}\d{1,4}[a-zA-Z]?"
QID_LINE_RE = re.compile(rf"^\s*({QID})\s*[｜|]\s*(.*)$")
BRACKET_RE = re.compile(r"[（(【\[]([^）)】\]]{2,120})[）)】\]]")
CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7,
          "八": 8, "九": 9, "十": 10}

# 附录/说明行，不进题目
APPENDIX_KW = ["主要验证指标", "投放前检查", "不要直接解释为因果"]
NOTE_PREFIX = ["平台配置", "分析建议", "以下题目仅用于", "健康假设的分析注意事项",
               "投放前检查", "主要验证指标"]

# 显示逻辑行：含「者展示/者作答/展示」且有条件或标注
LOGIC_KW = ["者展示", "者作答", "者显示", "所有人展示", "展示 ·", "紧接"]
DISP_CLEAN_RE = re.compile(r"(者展示|者作答|者显示|展示|作答)\s*$")


# --------------------------------------------------------------- 布局还原

def _clean_cell(v: Any) -> str:
    if v is None:
        return ""
    s = str(v).replace("\u3000", " ").replace("\xa0", " ")
    return s.replace("\r\n", "\n").replace("\r", "\n")


def flatten(path: str) -> Tuple[List[Tuple[str, str]], Dict[str, Any]]:
    """把 PDF 转的 xlsx 拍平成 [(文本, 定位)]。

    同一 Excel 行里，左右栏被拆到不同列；单元格内部用 \\n 分了多视觉行。
    按 (单元格内行号, 列号) 排序后拼接，可还原「□ 18–24岁 □ 25–34岁」这类并排选项。
    """
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True)  # 不能 read_only：合并单元格没写 dimension
    lines: List[Tuple[str, str]] = []
    sheet_names: List[str] = []
    for ws in wb.worksheets:
        sheet_names.append(ws.title)
        for ri, row in enumerate(ws.iter_rows(values_only=True), 1):
            cells: List[Tuple[int, int, str]] = []
            for ci, v in enumerate(row):
                s = _clean_cell(v)
                if not s.strip():
                    continue
                for si, part in enumerate(s.split("\n")):
                    part = part.strip()
                    if part:
                        cells.append((si, ci, part))
            groups: Dict[int, List[Tuple[int, str]]] = {}
            for si, ci, part in cells:
                groups.setdefault(si, []).append((ci, part))
            for si in sorted(groups):
                text = " ".join(p for _, p in sorted(groups[si]))
                text = re.sub(r"\s+", " ", text).strip()
                if text:
                    lines.append((text, f"xlsx:{ws.title}!R{ri}#{si}"))
    wb.close()
    return lines, {"sheets": sheet_names, "rows": len(lines)}


# ------------------------------------------------ PDF 坐标还原（历史对照源；最终以编程语法 + CODE 为准）

# CJK 部首补充区（U+2E80–2EFF）没有 NFKC 映射，需手工补。
# 本问卷实际出现的只有 4 个；康熙部首区（U+2F00–2FDF）直接 NFKC 即可。
_RADICAL = {"⻓": "长", "⻔": "门", "⻛": "风", "⻜": "飞"}


def _norm_compat(s: str) -> str:
    out = []
    for ch in s:
        o = ord(ch)
        if 0x2E80 <= o <= 0x2EFF:
            out.append(_RADICAL.get(ch, ch))
        elif 0x2F00 <= o <= 0x2FDF:
            out.append(unicodedata.normalize("NFKC", ch))
        else:
            out.append(ch)
    return "".join(out)


def flatten_pdf(path: str) -> Tuple[List[Tuple[str, str]], Dict[str, Any]]:
    """用 pypdf 的文本片段坐标还原真实阅读顺序。

    pypdf 默认的 extract_text() 按内容流顺序输出，双栏问卷里题干会全部
    排到页首、选项全部排到页尾，无法归属。visitor_text 回调能拿到每个
    片段的 (x, y)，按 y 聚成视觉行、行内按 x 排序即可还原。
    """
    from pypdf import PdfReader

    reader = PdfReader(path)
    lines: List[Tuple[str, str]] = []
    for pi, pg in enumerate(reader.pages, 1):
        items: List[Tuple[float, float, str]] = []

        def visit(text, cm, tm, font, size):
            t = _norm_compat(text)
            if t.strip():
                items.append((tm[4], tm[5], t))

        pg.extract_text(visitor_text=visit)
        items.sort(key=lambda z: (z[1], z[0]))

        groups: List[List[Tuple[float, str]]] = []
        cur_y: Optional[float] = None
        cur: List[Tuple[float, str]] = []
        for x, y, t in items:
            if cur_y is None or abs(y - cur_y) <= 2.6:
                if cur_y is None:
                    cur_y = y
                cur.append((x, t))
            else:
                groups.append(cur)
                cur, cur_y = [(x, t)], y
        if cur:
            groups.append(cur)

        for k, g in enumerate(groups, 1):
            s = ""
            prev_x: Optional[float] = None
            for x, t in sorted(g):
                if prev_x is not None and x - prev_x > 32:
                    s += " "
                s += t
                prev_x = x
            s = re.sub(r"\s+", " ", s).strip()
            # 坐标还原会在汉字间误插空格（原 PDF 排版无此空格）
            s = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", s)
            if s:
                lines.append((s, f"pdf:p{pi}L{k}"))

    # PDF 里长选项会在括号中途换行（如「（仅"…"者显 / 示）」），拼接回去
    merged: List[Tuple[str, str]] = []
    for t, loc in lines:
        if merged:
            prev = merged[-1][0]
            if prev.count("（") + prev.count("(") > prev.count("）") + prev.count(")"):
                merged[-1] = (prev + t, merged[-1][1])
                continue
        merged.append((t, loc))
    return merged, {"pages": len(reader.pages)}


# --------------------------------------------------------------- 文本工具

def _key(s: str) -> str:
    s = s.replace("／", "/").replace("，", ",").replace("、", ",").replace("；", ";")
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"[「」『』“”\"'（）()【】\[\]:：·。?？]", "", s)
    return s.lower()


def _is_logic_line(s: str) -> bool:
    if "□" in s:
        return False
    return any(k in s for k in LOGIC_KW)


def _is_appendix(s: str) -> bool:
    return any(k in s for k in APPENDIX_KW)


def _is_note(s: str) -> bool:
    s = s.strip()
    if "□" in s:
        return False
    if s in ("单选。", "多选。"):
        return True
    return any(s.startswith(k) for k in NOTE_PREFIX)


def _or(atoms: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not atoms:
        return None
    return atoms[0] if len(atoms) == 1 else {"op": "||", "args": atoms}


def _and(parts: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    parts = [p for p in parts if p]
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else {"op": "&&", "args": parts}


def _atom(q: str, code: str) -> Dict[str, Any]:
    return {"type": "atom", "q": q, "code": str(code)}


def _split_labels(raw: str) -> List[str]:
    # 只用 ／ / 、 分隔；中文选项文字里的「，」是内容，不是分隔符
    return [x.strip() for x in re.split(r"[/／、]|或", raw) if x.strip()]


def _codes_for_labels(q: Question, labels: List[str], warns: List[str],
                      locator: str) -> List[str]:
    out: List[str] = []
    for lab in labels:
        k = _key(lab)
        hit = [o.code for o in q.options
               if _key(o.label) == k or (len(k) >= 3 and k in _key(o.label))]
        if not hit:
            # 退一步：允许选项标签包含条件词
            hit = [o.code for o in q.options
                   if len(k) >= 3 and _key(o.label) in k]
        fuzzy = False
        if not hit and len(k) >= 3:
            # 问卷正文常把选项写简（「尝试过但没做完」vs「尝试过，但没有做完」）
            fk = re.sub(r"[但,，、/／\s]", "", k)
            for o in q.options:
                ok = re.sub(r"[但,，、/／\s]", "", _key(o.label))
                sa, sb = set(fk), set(ok)
                if fk and ok and len(sa & sb) / max(len(sa), len(sb)) >= 0.8:
                    hit.append(o.code)
                    fuzzy = True
        if not hit:
            warns.append(f"{locator}：条件标签「{lab}」在 {q.id} 的选项中未找到，该条件未生成")
        else:
            if fuzzy:
                warns.append(f"{locator}：条件标签「{lab}」按模糊匹配到 "
                             f"{q.id}={','.join(hit)}，原文写法不同，需人工确认")
            out.extend(hit)
    seen: List[str] = []
    for c in out:
        if c not in seen:
            seen.append(c)
    return seen


# --------------------------------------------------------------- 条件解析

def parse_clause(clause: str, by_id: Dict[str, Question], warns: List[str],
                 locator: str) -> Optional[Dict[str, Any]]:
    """解析一个条件子句 → expr 子树；返回 None 表示无条件/未识别。"""
    c = clause.strip()
    c = DISP_CLEAN_RE.sub("", c).strip()
    c = re.sub(r"^\s*仅\s*", "", c).strip()
    if not c or "所有人" in c or c.startswith("展示"):
        return None

    # Q3或Q6选择“很愿意／比较愿意”
    m = re.match(
        rf"^\s*({QID})(?:\s*或\s*({QID}))?\s*选择\s*[「『“\"']([^」』”\"']+)[」』”\"']", c)
    if m:
        qids = [m.group(1)] + ([m.group(2)] if m.group(2) else [])
        labels = _split_labels(m.group(3))
        atoms: List[Dict[str, Any]] = []
        for qid in qids:
            q = by_id.get(qid)
            if q is None:
                warns.append(f"{locator}：条件引用题号 {qid} 尚未解析（是否为前置题？）")
                continue
            for code in _codes_for_labels(q, labels, warns, locator):
                atoms.append(_atom(qid, code))
        return _or(atoms)

    # Q2选择前三项
    m = re.match(rf"^\s*({QID})\s*选择前\s*([一二三四五六七八九十\d]+)\s*项", c)
    if m:
        qid = m.group(1)
        n = CN_NUM.get(m.group(2)) or (int(m.group(2)) if m.group(2).isdigit() else 0)
        q = by_id.get(qid)
        if q is None:
            warns.append(f"{locator}：条件引用题号 {qid} 尚未解析")
            return None
        return _or([_atom(qid, o.code) for o in q.options[:n]])

    # Q3有意愿（术语 → 该题「很愿意/比较愿意」）
    m = re.match(rf"^\s*({QID})\s*有意愿", c)
    if m:
        qid = m.group(1)
        q = by_id.get(qid)
        if q is None:
            warns.append(f"{locator}：条件引用题号 {qid} 尚未解析")
            return None
        codes = _codes_for_labels(q, ["很愿意", "比较愿意"], warns, locator)
        return _or([_atom(qid, x) for x in codes])

    # Q13选择任一付费价格区间
    m = re.match(rf"^\s*({QID})\s*选择任一付费价格区间", c)
    if m:
        qid = m.group(1)
        q = by_id.get(qid)
        if q is None:
            warns.append(f"{locator}：条件引用题号 {qid} 尚未解析")
            return None
        codes = [o.code for o in q.options
                 if not re.search(r"免费|无法判断|不想|没想好", o.label)]
        warns.append(f"{locator}：「{qid}选择任一付费价格区间」按排除法推断为 "
                     f"{qid}={','.join(codes)}，需人工确认（正式口径应来自平台配置）")
        return _or([_atom(qid, x) for x in codes])

    # 仅“尝试过但没做完”者显示（未写题号 → 全局找标签）
    m = re.search(r"[「『“\"']([^」』”\"']+)[」』”\"']", c)
    if m:
        lab = m.group(1).strip()
        atoms = []
        for q in by_id.values():
            for code in _codes_for_labels(q, [lab], [], locator):
                atoms.append(_atom(q.id, code))
        if atoms:
            return _or(atoms[:8])
        warns.append(f"{locator}：条件标签「{lab}」在已解析题目中未找到，该条件未生成")

    warns.append(f"{locator}：条件句式未识别「{c[:45]}」，该显示逻辑记为待确认")
    return None


def parse_display_line(line: str, by_id: Dict[str, Question], warns: List[str],
                       locator: str) -> Tuple[Optional[Dict[str, Any]], str,
                                              Optional[int], List[str]]:
    """解析显示逻辑行 → (expr, 题型标注, 最多项数, 备注)"""
    segs = [s.strip() for s in line.split("·") if s.strip()]
    cond_seg = segs[0] if segs else line
    tags = segs[1:]

    qtype = ""
    max_choices = None
    notes: List[str] = []
    for t in tags:
        if "多选" in t or "可多选" in t:
            qtype = T_MULTI
        elif "单选" in t:
            qtype = T_SINGLE
        m = re.search(r"最多\s*([一二三四五六七八九十\d]+)\s*项", t)
        if m:
            max_choices = CN_NUM.get(m.group(1)) or (
                int(m.group(1)) if m.group(1).isdigit() else None)
        if "紧接" in t:
            notes.append("顺序约束：" + t)
        if "互斥" in t:
            notes.append("互斥约束：" + t)
        if "互斥" in cond_seg:
            pass
    if "互斥" in cond_seg:
        notes.append("互斥约束：" + cond_seg.split("；")[-1].strip())

    # 条件段按「且 / ，」切子句（保护引号内的分隔符）
    protected = cond_seg
    holders: Dict[str, str] = {}
    for i, m in enumerate(re.finditer(r"[「『“\"'][^」』”\"']*[」』”\"']", protected)):
        ph = f"__PH{i}__"
        holders[ph] = m.group(0)
        protected = protected.replace(m.group(0), ph, 1)
    clauses = [DISP_CLEAN_RE.sub("", x).strip()
               for x in re.split(r"\s*且\s*|[,，]\s*", protected) if x.strip()]
    # 只丢掉「纯标注」子句，不能把带「者展示」的条件句整条删掉
    clauses = [x for x in clauses
               if x and not re.fullmatch(r"(单选|多选|展示|者展示|者作答|.*互斥.*)", x)]
    exprs = []
    for cl in clauses:
        for ph, raw in holders.items():
            cl = cl.replace(ph, raw)
        e = parse_clause(cl, by_id, warns, locator)
        if e:
            exprs.append(e)
    return _and(exprs), qtype, max_choices, notes


# --------------------------------------------------------------- 主解析

def parse(path: str) -> Spec:
    is_pdf = os.path.splitext(path)[1].lower() == ".pdf"
    lines, info = flatten_pdf(path) if is_pdf else flatten(path)
    spec = Spec()
    spec.meta = {
        "title": "",
        "source_file": path,
        "source_format": "pdf（原始问卷 · 坐标还原）" if is_pdf
                          else "pdf→xlsx（转换产物）",
        "adapter": "pdfxlsx.py",
        "parsed_at": now_str(),
    }
    spec.meta.update(info)
    warns: List[str] = []
    unparsed: List[Dict[str, str]] = []

    # 封面/引言：第一个题号行之前
    first = next((i for i, (t, _) in enumerate(lines) if QID_LINE_RE.match(t)), len(lines))
    head = [t for t, _ in lines[:first]]
    for t in head:
        if "认知及意愿调研" in t or "个人记忆与" in t or "全封闭式问卷" in t:
            spec.meta["title"] = (spec.meta.get("title", "") + " " + t).strip()
        m = re.search(r"版本日期[：:]\s*([\d年月日]+)", t)
        if m:
            spec.meta["version_date"] = m.group(1)
        unparsed.append({"text": t[:100], "locator": "封面/引言"})

    # 按题号行切段
    segments: List[Tuple[str, str, str, List[Tuple[str, str]]]] = []
    cur_id = cur_title = cur_loc = ""
    cur_lines: List[Tuple[str, str]] = []
    for t, loc in lines[first:]:
        m = QID_LINE_RE.match(t)
        if m:
            if cur_id:
                segments.append((cur_id, cur_title, cur_loc, cur_lines))
            cur_id, cur_title, cur_loc = m.group(1), m.group(2).strip(), loc
            cur_lines = []
        else:
            cur_lines.append((t, loc))
    if cur_id:
        segments.append((cur_id, cur_title, cur_loc, cur_lines))

    by_id: Dict[str, Question] = {}
    placeholder_n = 0

    def new_question(qid: str, title: str, loc: str, is_ph: bool = False) -> Question:
        q = Question(id=qid, order=len(spec.questions) + 1, text="", locator=loc)
        # 尾部标注「重点题 / 核心题」从标题剥出来
        m = re.search(r"\s+(重点题|核心题)\s*$", title)
        if m:
            q.notes.append("原文标注：" + m.group(1))
            title = title[:m.start()].strip()
        q.notes.append(f"原文题号行：{title}")
        if is_ph:
            q.notes.append("PDF 转 Excel 后题号行缺失，此 ID 为占位，需人工补正")
        return q

    for qid, title, loc, seg_lines in segments:
        # 段内既无选项也无逻辑行 → 分节标题，不是题
        has_body = any(("□" in t) or _is_logic_line(t) for t, _ in seg_lines)
        if not has_body:
            unparsed.append({"text": f"{qid}｜{title}", "locator": loc})
            for t, l in seg_lines:
                unparsed.append({"text": t[:100], "locator": l})
            continue

        q = new_question(qid, title, loc)
        spec.questions.append(q)
        by_id[qid] = q

        for t, l in seg_lines:
            if _is_appendix(t):
                unparsed.append({"text": t[:100], "locator": l})
                continue

            if _is_logic_line(t):
                # 当前题已有选项 → 说明上一题结束，这段是「缺题号的新题」
                if q.options:
                    placeholder_n += 1
                    ph_id = f"Q?{placeholder_n}"
                    q = new_question(ph_id, "(题号缺失)", l, is_ph=True)
                    spec.questions.append(q)
                    by_id[ph_id] = q
                    warns.append(f"{l}：出现显示逻辑行但无题号行，已建占位题 {ph_id}；"
                                 f"按上下文推测为 Q11/Q12/Q14b 之一，需人工确认")
                expr, qt, mx, notes = parse_display_line(t, by_id, warns, l)
                if qt:
                    q.qtype = qt
                if mx:
                    q.max_choices = mx
                q.notes.extend(notes)
                r = LogicRule(kind=L_DISPLAY, when=None, target=q.id, raw=t,
                              locator=l, expr=expr)
                q.logic.append(r)
                continue

            if "□" in t:
                for part in re.split(r"□", t)[1:]:
                    label = part.strip()
                    if not label:
                        continue
                    # 选项内括注：选项级显示 / 结束问卷
                    for seg in BRACKET_RE.findall(label):
                        inner = seg.strip()
                        if "结束问卷" in inner or "终止" in inner or "致谢" in inner:
                            q.logic.append(LogicRule(
                                kind=L_SKIP, when=Condition(q=q.id, op="=",
                                                            values=[str(len(q.options) + 1)],
                                                            raw=inner),
                                target=END, raw=inner, locator=l))
                            label = label.replace(f"（{seg}）", "").replace(f"({seg})", "").strip()
                        elif "者显示" in inner or "者展示" in inner:
                            code = str(len(q.options) + 1)
                            e, _, _, _ = parse_display_line(inner, by_id, warns, l)
                            q.logic.append(LogicRule(
                                kind=L_DISPLAY, when=None, target=q.id, raw=inner,
                                locator=l, expr=e, option_code=code))
                            q.notes.append(f"第 {code} 个选项有独立显示条件（原文：{inner}）")
                            label = label.replace(f"（{seg}）", "").replace(f"({seg})", "").strip()
                    label = re.sub(r"\s+", " ", label).strip()
                    if not label:
                        continue
                    code = str(len(q.options) + 1)
                    other = bool(re.search(r"其他|其它", label))
                    q.options.append(Option(code=code, label=label, other=other))
                    if "下拉" in label:
                        q.qtype = T_DROPDOWN
                continue

            if _is_note(t):
                q.notes.append(t[:120])
                continue

            # 其余作题干：逻辑行在前不影响题干归属，只有选项出现后才算题干结束
            if not q.options:
                sep = "" if (q.text and re.search(r"[\u4e00-\u9fff，。、；：？）】]$", q.text[-1])
                            and re.match(r"^[\u4e00-\u9fff（【]", t)) else " "
                q.text = (q.text + sep + t).strip() if q.text else t
            else:
                q.notes.append("题干续行/说明：" + t[:120])

        # 题干兜底：有些题（S2a 等）题号行标题就是题干，后面直接跟选项
        if not q.text:
            title_note = next((n.split("：", 1)[1] for n in q.notes
                               if n.startswith("原文题号行：")), "")
            if title_note:
                q.text = title_note

        if q.qtype == T_UNKNOWN:
            q.qtype = T_SINGLE if q.options else T_UNKNOWN
        if q.qtype == T_UNKNOWN:
            warns.append(f"{q.locator}：{q.id} 无选项且未识别出题型，请人工确认")

    # 逻辑校验：条件引用的题号/编码是否存在
    for q in spec.questions:
        for r in q.logic:
            if not r.expr:
                continue
            for a in _expr_atoms(r.expr):
                tq = by_id.get(a["q"])
                if tq is None:
                    warns.append(f"{q.id}：显示条件引用「{a['q']}」，但问卷中无此题")
                elif tq.options and a["code"] not in {o.code for o in tq.options}:
                    warns.append(f"{q.id}：显示条件引用 {a['q']}={a['code']}，"
                                 f"{a['q']} 无此选项编码")

    spec.warnings = warns
    spec.unparsed = unparsed
    return spec


def _expr_atoms(e: Dict[str, Any]) -> List[Dict[str, Any]]:
    if e.get("type") == "atom":
        return [e]
    out: List[Dict[str, Any]] = []
    for a in e.get("args", []):
        out.extend(_expr_atoms(a))
    return out


def build_spec(path: str) -> Spec:
    return parse(path)
