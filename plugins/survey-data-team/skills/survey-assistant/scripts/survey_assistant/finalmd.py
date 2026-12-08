"""最终版「逻辑标注 Markdown」适配器（A1 路径 4）。

输入是客户/项目负责人已确认的最终版问卷 Markdown，特征：
  - 逐题 `#### Q7b｜单选题（核心题）`
  - 逐题 `**题干：**` + Markdown 选项表
  - 逐题 `> **逻辑标注｜Q7b**` 区块（equation、跳转去向、必答、选项来源）
  - 附录 C 给出修正版 equation 表（条件 / 动作 / 结果）
  - 附录 D 给出 S2c 级联题省-市表

这份文件是编程语法 + CODE 的人工汇总版，优先级高于旧 PDF 设计稿。
输出仍是标准 Spec，下游 A2/A3/A7 不需要知道来源格式。
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from .platform import describe_expr, expr_atoms, parse_expr
from .spec import (
    END, L_DISPLAY, L_PIPE, L_SKIP,
    T_DROPDOWN, T_MULTI, T_OPEN, T_SINGLE, T_UNKNOWN,
    LogicRule, Option, Question, Spec, now_str,
)

Q_HEAD_RE = re.compile(r"^####\s+([A-Za-z]+\d+[a-z]*)\｜(.+?)\s*$")
FIELD_RE = re.compile(r"^\s*>\s*-\s*\*\*(.+?)\*\*\s*[：:]\s*(.*)$")
TABLE_ROW_RE = re.compile(r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|\s*$")
RULE_RE = re.compile(
    r"^\s*(\d+)\.\s*\*\*条件\*\*\s*`([^`]+)`\s*\n"
    r"\s*\*\*动作\*\*\s*`([^`]+)`\s*[\s　]*\*\*结果\*\*\s*`([^`]+)`",
    re.M,
)
PIPE_SRC_RE = re.compile(r"关联\s*\[\s*([A-Za-z]+\d+[a-z]*)\s*\]\s*选中项")
TARGET_RE = re.compile(r"^([A-Za-z]+\d+[a-z]*)_(\d+)$")


def _section(text: str, start: str, end: Optional[str] = None) -> str:
    i = text.find(start)
    if i < 0:
        return ""
    j = text.find(end, i + len(start)) if end else len(text)
    return text[i:j if j >= 0 else len(text)]


def _qtype(label: str) -> str:
    if "单选题" in label:
        return T_SINGLE
    if "多选题" in label:
        return T_MULTI
    if "级联题" in label:
        return T_DROPDOWN
    if "开放题" in label:
        return T_OPEN
    return T_UNKNOWN


def _strip_md(s: str) -> str:
    return s.replace("**", "").strip()


# ----------------------------------------------------------- 逐题解析

def parse_questions(text: str) -> Tuple[List[Question], List[str]]:
    lines = text.splitlines()
    heads: List[Tuple[int, str, str]] = []
    for i, line in enumerate(lines):
        m = Q_HEAD_RE.match(line)
        if m:
            heads.append((i, m.group(1), m.group(2)))

    qs: List[Question] = []
    warns: List[str] = []

    for k, (start, qid, label) in enumerate(heads):
        end = heads[k + 1][0] if k + 1 < len(heads) else len(lines)
        chunk = lines[start + 1:end]
        qtype = _qtype(label)
        q = Question(
            id=qid, order=len(qs) + 1, qtype=qtype,
            locator=f"md:L{start + 1}",
        )
        if qtype == T_UNKNOWN:
            warns.append(f"{qid}：未识别题型标签「{label}」")
            q.notes.append(f"未识别题型标签「{label}」，请人工确认")

        mmax = re.search(r"最多选\s*(\d+)\s*项", label)
        if mmax:
            q.max_choices = int(mmax.group(1))

        in_table = False
        pipe_source = ""
        ann_expr: Optional[Dict[str, Any]] = None

        for line in chunk:
            # 题干 / 说明
            m = re.match(r"^\*\*题干：\*\*\s*(.+)$", line)
            if m:
                q.text = _strip_md(m.group(1))
                continue
            m = re.match(r"^\*\*题目说明：\*\*\s*(.+)$", line)
            if m:
                q.notes.append("题目说明：" + _strip_md(m.group(1)))
                continue

            # 选项表
            if "| # | 选项 | 选项属性 |" in line:
                in_table = True
                continue
            if in_table:
                if not line.strip().startswith("|"):
                    in_table = False
                else:
                    mr = TABLE_ROW_RE.match(line)
                    if mr:
                        code, opt, attr = (x.strip() for x in mr.groups())
                        if code in ("#", "") or set(code) <= set("-: "):
                            continue
                        if code == "<动态>":
                            q.notes.append("选项不固定：由上游选中项动态生成")
                            continue
                        if code.isdigit():
                            other = "其他请注明" in attr
                            q.options.append(Option(code=code, label=opt, other=other))
                            if other:
                                q.open_text = True
                            if attr and attr not in ("—", "-", "选项固定", "选项随机",
                                                     "选项固定&其他请注明",
                                                     "选项固定 & 其他请注明"):
                                q.notes.append(f"选项 {code} 属性：{attr}")
                        continue

            # 逻辑标注字段
            mf = FIELD_RE.match(line)
            if not mf:
                continue
            field, val = mf.group(1).strip(), mf.group(2).strip()
            if field == "显示条件（equation）":
                if "无规则" in val:
                    q.notes.append("显示条件：无规则（全员展示）")
                else:
                    expr_text = val.strip("` ")
                    try:
                        ann_expr = parse_expr(expr_text)
                        q.notes.append(f"显示条件（equation）：{expr_text}")
                    except ValueError as e:
                        warns.append(f"{qid}：逐题标注的 equation 解析失败（{e}）：{expr_text}")
            elif field == "显示条件（人话）":
                q.notes.append("显示条件（人话）：" + val)
            elif field == "不满足时（跳转去向）":
                q.notes.append("不满足时（跳转去向）：" + val)
            elif field == "选项顺序":
                q.notes.append("选项顺序：" + val)
            elif field == "必答":
                if "必答" in val and "非必答" not in val:
                    q.required = True
            elif field == "选项来源":
                mp = PIPE_SRC_RE.search(val)
                if mp:
                    pipe_source = mp.group(1)
                    q.notes.append("选项来源：" + val)
            elif field == "逻辑备注":
                q.notes.append(val)

        if pipe_source:
            q.logic.append(LogicRule(
                kind=L_PIPE, when=None, target=qid, source=pipe_source,
                raw=f"关联 [{pipe_source}] 选中项（最终版逻辑标注）",
                locator="finalmd:逻辑标注"))
        elif qtype in (T_SINGLE, T_MULTI) and not q.options:
            warns.append(f"{qid}：单选/多选题无选项，也未标注关联引用来源")

        # 兜底：附录 C 没给显示规则时，用逐题标注补一条
        if ann_expr is not None and not any(r.kind == L_DISPLAY for r in q.logic):
            q.logic.append(LogicRule(
                kind=L_DISPLAY, when=None, target=qid, expr=ann_expr,
                raw="逐题标注：" + describe_expr(ann_expr),
                locator="finalmd:逻辑标注"))

        qs.append(q)

    return qs, warns


# ----------------------------------------------------------- 附录 C：修正版 equation

def parse_equation_rules(text: str, qs: List[Question]) -> Tuple[List[str], Dict[str, Any]]:
    byid = {q.id: q for q in qs}
    warns: List[str] = []
    stats: Dict[str, Any] = {
        "rows": 0, "skip": 0, "display": 0, "option_display": 0,
        "expr_refs": 0, "dangling_refs": [], "dangling_targets": [],
        "targets": set(), "condition_qs": set(),
    }

    sec = _section(text, "## 附录 C", "## 附录 D")
    for m in RULE_RE.finditer(sec):
        n = int(m.group(1))
        cond, action, result = m.group(2).strip(), m.group(3).strip(), m.group(4).strip()
        stats["rows"] += 1
        try:
            expr = parse_expr(cond)
        except ValueError as e:
            warns.append(f"附录C!R{n}：条件解析失败（{e}）：{cond}")
            continue

        atoms = expr_atoms(expr)
        stats["expr_refs"] += len(atoms)
        for aq, code in atoms:
            stats["condition_qs"].add(aq)
            if aq not in byid:
                msg = f"附录C!R{n}：条件引用不存在的题 {aq}_{code}"
                stats["dangling_refs"].append(msg)
                warns.append(msg)
            elif code not in {o.code for o in byid[aq].options}:
                msg = (f"附录C!R{n}：条件引用 {aq}_{code}，但 {aq} 的选项中没有 {code}"
                       f"（实际有 {[o.code for o in byid[aq].options]}）")
                stats["dangling_refs"].append(msg)
                warns.append(msg)

        if "结束" in action or "终止" in action:
            hosts = sorted({q for q, _ in atoms} & set(byid))
            for h in hosts:
                byid[h].logic.append(LogicRule(
                    kind=L_SKIP, when=None, target=END, expr=expr,
                    raw=f"{cond} → {action}", locator=f"附录C!R{n}"))
                stats["skip"] += 1
            if not hosts:
                warns.append(f"附录C!R{n}：提前结束规则找不到可挂载的题目")
            continue

        if "显示" in action or "出示" in action:
            for t in [x.strip() for x in result.split(",") if x.strip()]:
                if t == "(空)":
                    continue
                mt = TARGET_RE.match(t)
                qid, optcode = (mt.group(1), mt.group(2)) if mt else (t, "")
                stats["targets"].add(qid)
                if qid not in byid:
                    msg = f"附录C!R{n}：显示目标 {t} 在题目清单中不存在"
                    stats["dangling_targets"].append(msg)
                    warns.append(msg)
                    continue
                if mt and optcode not in {o.code for o in byid[qid].options}:
                    msg = f"附录C!R{n}：选项级显示 {t}，但 {qid} 没有选项 {optcode}"
                    stats["dangling_targets"].append(msg)
                    warns.append(msg)
                byid[qid].logic.append(LogicRule(
                    kind=L_DISPLAY, when=None, target=qid, expr=expr,
                    option_code=optcode, raw=f"{cond} → 显示 {t}",
                    locator=f"附录C!R{n}"))
                stats["display"] += 1
                if optcode:
                    stats["option_display"] += 1
            continue

        warns.append(f"附录C!R{n}：未识别动作「{action}」")

    stats["targets"] = sorted(stats["targets"])
    stats["condition_qs"] = sorted(stats["condition_qs"])
    return warns, stats


# ----------------------------------------------------------- 附录 D：级联题

def parse_cascade(text: str, qs: List[Question]) -> Tuple[int, List[str]]:
    byid = {q.id: q for q in qs}
    q = byid.get("S2c")
    if q is None:
        return 0, ["附录D：找不到 S2c，级联题未解析"]
    sec = _section(text, "## 附录 D", "## 附录 E")
    pairs: List[List[str]] = []
    for line in sec.splitlines():
        m = TABLE_ROW_RE.match(line)
        if not m:
            continue
        p1, p2 = (x.strip() for x in m.group(1, 2))
        if p1 in ("一级（省级）", "一级") or not p1 or set(p1) <= set("-: "):
            continue
        for city in re.split(r"[、,，]", p2):
            city = city.strip()
            if city:
                pairs.append([p1, city])
    q.cascade = pairs
    if pairs:
        q.notes.append(f"级联题，共 {len(pairs)} 组 (一级, 二级) 配对")
    return len(pairs), []


# ----------------------------------------------------------- 自检

def validate_final(qs: List[Question], stats: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    byid = {q.id: q for q in qs}
    checks: Dict[str, Any] = {}

    q7b = byid.get("Q7b")
    checks["Q7b_option6"] = bool(q7b and any(
        o.code == "6" and "年纪比较大" in o.label for o in q7b.options))

    checks["Q6b_present"] = "Q6b" in byid
    checks["S3_present"] = "S3" in byid
    checks["Q4bx_pipe"] = any(r.kind == L_PIPE and r.source == "Q4b"
                              for r in byid.get("Q4bx", Question("", 0)).logic)
    checks["Q7ax_pipe"] = any(r.kind == L_PIPE and r.source == "Q7a"
                              for r in byid.get("Q7ax", Question("", 0)).logic)
    checks["Q7cx_pipe"] = any(r.kind == L_PIPE and r.source == "Q7c"
                              for r in byid.get("Q7cx", Question("", 0)).logic)
    checks["Q11_max3"] = bool(byid.get("Q11") and byid["Q11"].max_choices == 3)

    q2b = byid.get("Q2b")
    opt_disp = {(q.id, r.option_code) for q in qs for r in q.logic
                if r.kind == L_DISPLAY and r.option_code}
    checks["Q2b_6_display"] = ("Q2b", "6") in opt_disp
    checks["Q2b_1_5_display"] = all(("Q2b", str(i)) in opt_disp for i in range(1, 6))

    q13_expr_ok = False
    for q in qs:
        for r in q.logic:
            if r.kind == L_DISPLAY and r.target == "Q13" and r.expr:
                refs = {(a, c) for a, c in expr_atoms(r.expr)}
                q13_expr_ok = ("Q6b", "1") in refs and ("Q6b", "2") in refs
    checks["Q13_includes_Q6b"] = q13_expr_ok

    warns: List[str] = []
    for k, v in checks.items():
        if not v:
            warns.append(f"最终版自检未通过：{k}（请人工核对最终版逻辑标注）")
    return checks, warns


# ----------------------------------------------------------- 主入口

def build_spec(md_path: str) -> Tuple[Spec, Dict[str, Any]]:
    with open(md_path, "r", encoding="utf-8") as f:
        text = f.read()

    qs, warns = parse_questions(text)
    if not qs:
        raise RuntimeError(f"{md_path}：未识别到任何 `#### 题号｜题型` 题目")

    w2, stats = parse_equation_rules(text, qs)
    warns.extend(w2)
    pairs, w3 = parse_cascade(text, qs)
    warns.extend(w3)
    checks, w4 = validate_final(qs, stats)
    warns.extend(w4)

    opt_disp = [(q.id, r.option_code) for q in qs for r in q.logic
                if r.kind == L_DISPLAY and r.option_code]
    if opt_disp:
        warns.append(
            "存在 %d 条选项级显示逻辑，A2 对齐与 A3 审核需单独处理：%s"
            % (len(opt_disp), "、".join(f"{a}_{b}" for a, b in opt_disp)))

    all_user = []
    sec = _section(text, "## 附录 C", "## 附录 D")
    for line in sec.splitlines():
        if "`S1`" in line and "共" in line:
            all_user = re.findall(r"`([A-Za-z]+\d+[a-z]*)`", line)
            break
    if all_user:
        warns.append(
            "全员展示题 %d 题（equation 中无规则，配置时逐条打勾）：%s"
            % (len(all_user), "、".join(all_user)))

    title_m = re.search(r"^#\s+(.+)$", text, re.M)
    title = title_m.group(1).strip() if title_m else ""
    basis = ""
    mb = re.search(r"依据：(.+)$", text, re.M)
    if mb:
        basis = mb.group(1).strip()

    spec = Spec(
        questions=qs,
        meta={
            "source_file": os.path.basename(md_path),
            "source_format": "final_logic_markdown",
            "adapter": "finalmd.py",
            "title": title,
            "basis": basis,
            "authority": "客户确认的最终版（编程语法 + CODE 汇总），PDF 仅历史对照",
            "cascade_pairs": pairs,
            "checks": checks,
            "equation_stats": stats,
            "parsed_at": now_str(),
        },
        warnings=warns,
        unparsed=[],
    )
    return spec, stats
