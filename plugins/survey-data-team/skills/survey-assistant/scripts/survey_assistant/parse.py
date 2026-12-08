"""问卷结构化解析：把行块/表格变成 Question 列表。

两条路径：
  1. 结构化表格（Excel/Word 表头含「题号/题干/题型/选项/逻辑」）→ 按列映射
  2. 自由文本 → 状态机逐行识别题号、选项、逻辑、矩阵
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from . import logic as LG
from .readers import Document, Line, Table
from .spec import (END, T_DROPDOWN, T_MATRIX, T_MULTI, T_NUMERIC, T_OPEN,
                   T_RANK, T_SCALE, T_SINGLE, T_UNKNOWN, Option, Question, Spec,
                   now_str)

CIRCLED = {"①": "1", "②": "2", "③": "3", "④": "4", "⑤": "5", "⑥": "6", "⑦": "7",
           "⑧": "8", "⑨": "9", "⑩": "10", "⑪": "11", "⑫": "12", "⑬": "13",
           "⑭": "14", "⑮": "15"}

# ---------------------------------------------------------------- 表头识别

ID_KEYS = ["题号", "编号", "变量名", "变量", "题项编号", "qid", "question id", "题目编号"]
TEXT_KEYS = ["题干", "题目", "问题", "题目内容", "问卷内容", "问题内容", "题项内容", "question"]
TYPE_KEYS = ["题型", "类型", "题目类型", "question type"]
OPT_KEYS = ["选项", "备选", "选项内容", "选项及编码", "编码", "选项说明", "answer options", "选项与编码"]
LOGIC_KEYS = ["逻辑", "跳转", "跳转逻辑", "出示逻辑", "显示条件", "逻辑说明", "跳转说明",
              "显示逻辑", "备注逻辑", "逻辑关系", "skip logic", "display logic"]
REQ_KEYS = ["必答", "是否必答", "必填", "是否必填"]


def _find_col(header: List[str], keys: List[str]) -> Optional[int]:
    norm = [re.sub(r"\s+", "", h).lower() for h in header]
    for i, h in enumerate(norm):
        for k in keys:
            if h == k.lower():
                return i
    for i, h in enumerate(norm):
        for k in keys:
            if k.lower() in h:
                return i
    return None


def _detect_structured(t: Table) -> Optional[Dict[str, int]]:
    """在表格前 5 行里找表头行，返回列映射。"""
    for ri, row in enumerate(t.rows[:5]):
        if sum(1 for c in row if c) < 2:
            continue
        cols = {
            "id": _find_col(row, ID_KEYS),
            "text": _find_col(row, TEXT_KEYS),
            "type": _find_col(row, TYPE_KEYS),
            "opt": _find_col(row, OPT_KEYS),
            "logic": _find_col(row, LOGIC_KEYS),
            "req": _find_col(row, REQ_KEYS),
        }
        if cols["id"] is not None and cols["text"] is not None:
            cols["_header_row"] = ri
            return cols
    return None


# ---------------------------------------------------------------- 选项解析

OPT_CELL_SPLIT = re.compile(r"[\n；;]+|(?<=[^\d])\s{2,}")
OPT_ITEM_RE = re.compile(
    r"^\s*[\(（【\[]?\s*(?P<code>[A-Za-z]{1,2}|\d{1,3}|[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮])"
    r"\s*[\)）】\]]?\s*(?:[\.、:：=＝]|\s)\s*(?P<label>.+)$"
)


def parse_option_text(text: str) -> List[Option]:
    """解析一格里/一行里的选项，支持 1.男 / 1=男 / A、男 / ①男 等写法。"""
    opts: List[Option] = []
    for chunk in OPT_CELL_SPLIT.split(text or ""):
        chunk = chunk.strip()
        if not chunk:
            continue
        m = OPT_ITEM_RE.match(chunk)
        if m:
            code = CIRCLED.get(m.group("code"), m.group("code"))
            label = m.group("label").strip()
        else:
            code, label = "", chunk
        other = bool(re.search(r"其他|其它", label)) and bool(
            re.search(r"注明|说明|填写|___|__", label)
        )
        opts.append(Option(code=code.upper(), label=label, other=other))
    return opts


def _fill_codes(opts: List[Option]) -> List[Option]:
    """没写编码的选项按顺序补 1,2,3…。"""
    n = 0
    for o in opts:
        if not o.code:
            n += 1
            while any(x.code == str(n) for x in opts):
                n += 1
            o.code = str(n)
    return opts


# ---------------------------------------------------------------- 题型识别

MULTI_KW = ["多选", "可多选", "不定项", "多项选择"]
RANK_KW = ["排序", "按顺序", "由高到低", "由低到高"]
MATRIX_KW = ["矩阵", "每行", "分别评价", "逐项评价", "每一行"]
OPEN_KW = ["开放题", "开放", "请填写", "请具体", "请说明", "请注明", "请描述", "请列举"]
NUM_KW = ["数字", "几岁", "周岁", "多少元", "多少次", "人数", "金额", "百分比"]
SCALE_KW = ["量表", "评分", "打分", "满意度", "同意度", "重要性", "NPS", "推荐意愿"]
DROPDOWN_KW = ["下拉", "下拉框", "下拉菜单"]


def _looks_scale(q: Question) -> bool:
    t = q.text
    if re.search(r"(\d+)\s*[-~至到]\s*(\d+)\s*分", t):
        return True
    if any(k in t for k in SCALE_KW):
        return True
    codes = [o.code for o in q.options]
    if not (codes and all(c.isdigit() for c in codes) and _is_seq(codes) and len(codes) >= 4):
        return False
    hit = sum(1 for o in q.options
              if re.search(r"分|非常|满意|同意|重要|不太|极其", o.label))
    return hit >= len(q.options) * 0.6


def detect_type(q: Question) -> None:
    t = q.text
    if q.rows:
        q.qtype = T_MATRIX
        if not q.cols:
            q.notes.append("矩阵题只有行标签，列标签缺失，请人工补充")
    elif any(k in t for k in MATRIX_KW) and q.options:
        q.qtype = T_MATRIX
    elif any(k in t for k in RANK_KW):
        q.qtype = T_RANK
    elif any(k in t for k in MULTI_KW) or q.max_choices:
        q.qtype = T_MULTI
    elif any(k in t for k in DROPDOWN_KW):
        q.qtype = T_DROPDOWN
    elif not q.options:
        m = re.search(r"(\d+)\s*[-~至到]\s*(\d+)\s*分", t)
        if m:
            q.qtype = T_SCALE
            q.scale = {"min": int(m.group(1)), "max": int(m.group(2)),
                       "min_label": "", "max_label": ""}
        elif any(k in t for k in SCALE_KW):
            q.qtype = T_SCALE
        elif any(k in t for k in NUM_KW):
            q.qtype = T_NUMERIC
        elif any(k in t for k in OPEN_KW) or re.search(r"_{3,}", t):
            q.qtype = T_OPEN
            q.open_text = True
        else:
            q.qtype = T_UNKNOWN
            q.notes.append("无选项且未识别出题型，请人工确认")
    elif _looks_scale(q):
        codes = [o.code for o in q.options]
        q.qtype = T_SCALE
        q.scale = {"min": int(codes[0]), "max": int(codes[-1]),
                   "min_label": q.options[0].label, "max_label": q.options[-1].label}
    else:
        q.qtype = T_SINGLE


def _is_seq(codes: List[str]) -> bool:
    try:
        nums = [int(c) for c in codes]
    except ValueError:
        return False
    return nums == list(range(nums[0], nums[0] + len(nums)))


def detect_meta(q: Question) -> None:
    t = q.text
    m = re.search(r"最多[^0-9]{0,4}?(\d+)\s*项", t)
    if m:
        q.max_choices = int(m.group(1))
    if re.search(r"必答|必填|\*\s*$", t) or t.strip().startswith("*"):
        q.required = True
    if any(o.other for o in q.options):
        q.open_text = True
    if re.search(r"_{3,}|（请注明）|\(请注明\)", t) and not q.options:
        q.open_text = True


# ---------------------------------------------------------------- 结构化表格

TYPE_LABEL = {
    "单选": T_SINGLE, "单选题": T_SINGLE, "radio": T_SINGLE, "single": T_SINGLE,
    "多选": T_MULTI, "多选题": T_MULTI, "checkbox": T_MULTI, "multi": T_MULTI,
    "开放": T_OPEN, "开放题": T_OPEN, "文本": T_OPEN, "填空": T_OPEN, "text": T_OPEN,
    "数字": T_NUMERIC, "数值": T_NUMERIC, "numeric": T_NUMERIC,
    "量表": T_SCALE, "评分": T_SCALE, "打分": T_SCALE, "scale": T_SCALE,
    "矩阵": T_MATRIX, "矩阵题": T_MATRIX, "表格": T_MATRIX, "matrix": T_MATRIX,
    "排序": T_RANK, "排序题": T_RANK, "rank": T_RANK,
    "下拉": T_DROPDOWN, "下拉框": T_DROPDOWN, "dropdown": T_DROPDOWN,
}


def parse_structured(t: Table, cols: Dict[str, int]) -> Tuple[List[Question], List[str]]:
    warns: List[str] = []
    hr = cols["_header_row"]
    groups: Dict[str, Question] = {}
    order: List[str] = []
    declared: Dict[str, str] = {}
    last: Optional[Question] = None
    for ri, row in enumerate(t.rows[hr + 1:], start=hr + 2):
        def cell(key: str) -> str:
            i = cols.get(key)
            return row[i].strip() if i is not None and i < len(row) else ""

        qid = cell("id").upper()
        text = cell("text")
        if not qid and not text:
            continue
        if not qid:
            # 无题号但有题干 → 归属上一题，多半是矩阵的行标签
            if last is not None and text:
                last.rows.append(text)
            else:
                warns.append(f"{t.locator}!R{ri}：有题干无题号，且无上一题可归属，已跳过")
            continue

        q = groups.get(qid)
        if q is None:
            q = Question(id=qid, order=len(order) + 1, text=text, locator=f"{t.locator}!R{ri}")
            groups[qid] = q
            order.append(qid)
            last = q
            tt = cell("type")
            if tt:
                declared[qid] = tt
            if cell("req") in ("是", "Y", "y", "1", "必答", "必填"):
                q.required = True
            opts = parse_option_text(cell("opt"))
            if opts:
                q.options = _fill_codes(opts)
            for r in LG.extract_rules(cell("logic"), qid, f"{t.locator}!R{ri}"):
                q.logic.append(r)
        else:
            extra = parse_option_text(cell("opt"))
            if extra:
                q.options.extend(_fill_codes(extra))
            elif text:
                q.rows.append(text)
    qs = [groups[i] for i in order]
    for q in qs:
        detect_meta(q)
        detect_type(q)
        # 源文件声明的题型优先级高于启发式推断
        label = declared.get(q.id, "")
        key = re.sub(r"\s+", "", label).lower()
        if key in TYPE_LABEL:
            if q.qtype != TYPE_LABEL[key]:
                q.notes.append(f"题型按源文件声明「{label}」修正（原推断 {q.qtype}）")
            q.qtype = TYPE_LABEL[key]
            q.notes = [n for n in q.notes if "未识别出题型" not in n]
        elif label:
            q.notes.append(f"源文件声明题型「{label}」未识别，请人工确认")
    return qs, warns


# ---------------------------------------------------------------- 自由文本

OPT_LINE_RE = re.compile(
    r"^\s*(?:[\(（【\[]\s*(?P<c1>[A-Za-z]{1,2}|\d{1,2}|[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮])\s*[\)）】\]]"
    r"|(?P<c2>[A-Za-z]{1,2}|\d{1,2}|[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮])\s*[\.、:：\)）]"
    r"|(?P<c3>[-•·▪*])\s+)\s*(?P<label>\S.*)$"
)
QSTART_ID_RE = re.compile(
    rf"^\s*(?:【|\[)?\s*(?P<id>{LG.QID})\s*(?:】|\])?\s*[\.、:：\)）]?\s*(?P<text>\S.*)$"
)
QSTART_NUM_RE = re.compile(r"^\s*(?P<id>\d{1,3})\s*[\.、:：\)）]\s*(?P<text>\S.*)$")
QSTART_CN_RE = re.compile(r"^\s*第\s*(?P<id>[一二三四五六七八九十\d]+)\s*题[\.、:：]?\s*(?P<text>.*)$")
SECTION_RE = re.compile(
    r"^\s*(?:第[一二三四五六七八九十]+部分|[A-H]部分|PART\s*\d+|模块[一二三四五六七八九十\d]+|"
    r"【[^】]{2,20}】|\[[^\]]{2,20}\])\s*[:：]?\s*.{0,24}$", re.I
)
BRACKET_RE = re.compile(r"[（\(【\[]([^）\)】\]]{2,120})[）\)】\]]")

QUESTION_HINT = ["请问", "您", "你是否", "是否", "哪些", "什么", "多少", "请选择",
                 "以下", "最近", "过去", "平时", "通常", "请问您"]


def _is_question_like(text: str) -> bool:
    t = text.strip()
    if not t:
        return False
    if re.search(r"[？?]", t):
        return True
    if any(k in t for k in QUESTION_HINT):
        return True
    return len(t) >= 16


def _opt_match(line: str) -> Optional[Tuple[str, str]]:
    m = OPT_LINE_RE.match(line)
    if not m:
        return None
    code = m.group("c1") or m.group("c2") or ""
    code = CIRCLED.get(code, code).upper()
    label = m.group("label").strip()
    if not label:
        return None
    return code, label


def parse_lines(lines: List[Line]) -> Tuple[List[Question], List[dict], List[str]]:
    qs: List[Question] = []
    unparsed: List[dict] = []
    warns: List[str] = []
    cur: Optional[Question] = None
    section = ""

    def flush() -> None:
        nonlocal cur
        if cur is not None:
            detect_meta(cur)
            detect_type(cur)
            qs.append(cur)
            cur = None

    def detect_new_question(text: str) -> Optional[Tuple[str, str, str]]:
        """返回 (题号, 题干, 备注)；不是题目起点则返回 None。"""
        om = _opt_match(text)

        m = QSTART_ID_RE.match(text)
        if m and not om:
            return m.group("id").upper(), m.group("text").strip(), ""

        m = QSTART_CN_RE.match(text)
        if m:
            return (f"Q{len(qs) + 1}", (m.group("text") or text).strip(),
                    f"原文题号：第{m.group('id')}题")

        m = QSTART_NUM_RE.match(text)
        if not m:
            return None
        body = m.group("text")
        question_like = _is_question_like(body)
        if cur is not None and cur.options and not question_like:
            return None  # 已有选项 → 这是选项行
        if cur is not None and not cur.options and not question_like and len(body) <= 14:
            return None  # 短且无问号 → 选项行
        return m.group("id"), body.strip(), ""

    for ln in lines:
        text = ln.text.strip()
        if not text:
            continue

        if SECTION_RE.match(text):
            flush()
            section = text.strip("【】[] :：")
            continue

        is_logic_line = LG._looks_like_logic(text) and not _is_question_like(text)

        new_q = None if is_logic_line else detect_new_question(text)
        created = new_q is not None
        if created:
            flush()
            qid, body, note = new_q
            cur = Question(id=qid, order=len(qs) + 1, text=body, locator=ln.locator)
            if section:
                cur.notes.append(f"所属部分：{section}")
            if note:
                cur.notes.append(note)

        # 括注里的逻辑：只从本行提取，避免同一段被重复挂载
        if cur is not None:
            for seg in BRACKET_RE.findall(text):
                if not LG._looks_like_logic(seg):
                    continue
                found = LG.extract_rules(seg, cur.id, ln.locator)
                for r in found:
                    cur.logic.append(r)
                if created:
                    rep = "{{" + (found[0].source or cur.id) + "}}" if found and \
                        found[0].kind == "pipe" else ""
                    for l, r_ in (("（", "）"), ("(", ")"), ("【", "】"), ("[", "]")):
                        cur.text = cur.text.replace(f"{l}{seg}{r_}", rep)
            cur.text = cur.text.strip()

        if is_logic_line:
            if cur is None:
                warns.append(f"{ln.locator}：逻辑行「{text[:40]}」找不到归属题目，请人工确认")
                unparsed.append({"text": text, "locator": ln.locator})
            else:
                for r in LG.extract_rules(text, cur.id, ln.locator):
                    cur.logic.append(r)
            continue

        if created:
            continue  # 本行已作为题干消费，不能再当续行拼接
        if cur is None:
            unparsed.append({"text": text, "locator": ln.locator})
            continue

        om = _opt_match(text)
        if om:
            cur.options.append(_make_opt(*om))
            continue

        # 矩阵：首行是列标签，其后每行首列是行标签
        if re.search(r"\s{2,}|\t", text) and not text.endswith("？"):
            parts = [p for p in re.split(r"\s{2,}|\t", text) if p.strip()]
            if len(parts) >= 2:
                if not cur.cols:
                    cur.cols = parts
                else:
                    cur.rows.append(parts[0])
                continue

        # 题干续行
        if cur.options or cur.rows:
            unparsed.append({"text": text, "locator": ln.locator})
        else:
            cur.text = (cur.text + " " + text).strip()

    flush()
    for q in qs:
        if q.options:
            _fill_codes(q.options)
    return qs, unparsed, warns


def _make_opt(code: str, label: str) -> Option:
    other = bool(re.search(r"其他|其它", label)) and bool(
        re.search(r"注明|说明|填写|___|__", label)
    )
    return Option(code=code, label=label, other=other)


# ---------------------------------------------------------------- 矩阵表

def attach_matrices(qs: List[Question], tables: List[Table],
                    lines: Optional[List[Line]] = None) -> List[str]:
    """把独立的表格当作矩阵题挂到对应的题上。

    约定：表格首行首列是题号或行标签名（如「品牌」），首行其余是列标签，
    首列其余是行标签。归属优先级：文档位置（表格前最近的题干）> 首格题号 > 兜底搜索。
    """
    warns: List[str] = []
    if not qs:
        return warns
    by_id = {q.id.upper(): q for q in qs}
    for t in tables:
        if len(t.rows) < 2 or len(t.rows[0]) < 2:
            continue
        head = t.rows[0]
        first = head[0].strip().upper()
        cols = [c for c in head[1:] if c]
        rows = [r[0].strip() for r in t.rows[1:] if r and r[0].strip()]
        if not cols or not rows:
            continue

        target: Optional[Question] = None
        if lines is not None:
            idxs = [i for i, l in enumerate(lines) if l.locator.startswith(t.locator + "!")]
            if idxs:
                for j in range(idxs[0] - 1, -1, -1):
                    if lines[j].kind == "cell":
                        continue
                    m = QSTART_ID_RE.match(lines[j].text.strip())
                    if m and m.group("id").upper() in by_id:
                        target = by_id[m.group("id").upper()]
                    break
        if target is None and first in by_id:
            target = by_id[first]
        if target is None:
            for q in reversed(qs):
                if not q.options and not q.rows:
                    target = q
                    break
        if target is None:
            warns.append(f"{t.locator}：表格未能归属到题目，请人工确认")
            continue
        if target.rows or target.cols:
            warns.append(f"{t.locator}：{target.id} 已有矩阵内容，本次表格被忽略，请确认是否重复")
            continue
        target.rows = rows
        target.cols = cols
        target.qtype = T_MATRIX
        target.notes = [n for n in target.notes if "未识别出题型" not in n]
        target.notes.append(f"矩阵行/列来自 {t.locator}")
    return warns


# ---------------------------------------------------------------- 入口

def parse_document(doc: Document, source_name: str = "") -> Spec:
    spec = Spec()
    structured_locators = set()
    questions: List[Question] = []

    # 路径 1：结构化表格
    for t in doc.tables:
        cols = _detect_structured(t)
        if cols:
            qs, warns = parse_structured(t, cols)
            questions.extend(qs)
            spec.warnings.extend(warns)
            structured_locators.add(t.locator)

    # 路径 2：自由文本
    # 表格行会同时以 kind="cell" 出现在 lines 里。若先让文本解析器吃掉它们，
    # 矩阵表就会被挂到错误的题上，所以默认只解析段落，表格交给 attach_matrices。
    if not questions:
        plain = [l for l in doc.lines if l.kind != "cell"]
        cells = [l for l in doc.lines if l.kind == "cell"]
        questions, unparsed, warns = parse_lines(plain)
        spec.unparsed.extend(unparsed)
        spec.warnings.extend(warns)
        if not questions and cells:
            questions, unparsed, warns = parse_lines(cells)
            spec.unparsed.extend(unparsed)
            spec.warnings.extend(warns)
        spec.warnings.extend(attach_matrices(questions, doc.tables, doc.lines))
    else:
        rest = [t for t in doc.tables if t.locator not in structured_locators]
        spec.warnings.extend(attach_matrices(questions, rest, doc.lines))
        spec.unparsed = [
            {"text": l.text, "locator": l.locator}
            for l in doc.lines
            if l.locator.split("!")[0] not in structured_locators
        ][:200]
        if spec.unparsed:
            spec.warnings.append(
                f"有 {len(spec.unparsed)} 行文本未被结构化表格覆盖，请确认是否漏读")

    # 逻辑校验：目标题号是否存在
    ids = {q.id for q in questions}
    for q in questions:
        for n in q.notes:
            if "请人工" in n or "未识别" in n or "缺失" in n:
                spec.warnings.append(f"{q.id}：{n}")
        for r in q.logic:
            if r.target != END and r.target not in ids:
                spec.warnings.append(
                    f"{q.id} 的{r.kind}逻辑指向不存在的题号 {r.target}（原文：{r.raw[:40]}）"
                )
            if r.when and r.when.q not in ids:
                spec.warnings.append(
                    f"{q.id} 的{r.kind}逻辑依赖不存在的题号 {r.when.q}（原文：{r.raw[:40]}）"
                )
            if r.kind == "skip" and r.target == q.id:
                spec.warnings.append(f"{q.id} 存在指向自身的跳转，请人工确认")

    spec.questions = questions
    spec.meta = {
        "source_file": source_name or doc.path,
        "source_format": doc.fmt,
        "parsed_at": now_str(),
        "question_count": len(questions),
        "logic_count": sum(len(q.logic) for q in questions),
        "reader_warnings": doc.warnings,
    }
    if not questions:
        spec.warnings.append("未解析出任何题目，请检查源文件格式或改用结构化模板")
    return spec
