"""逻辑抽取：跳转 / 出示 / 引用。

输入是一行文本（可能来自自由文本，也可能来自 Excel 的「逻辑」列），
输出是结构化的 LogicRule。条件表达式统一成 Condition。
"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from .spec import (END, L_DISPLAY, L_PIPE, L_SKIP, Condition, LogicRule)

# 题号：S1 / Q12 / A3b / B10
QID = r"[A-Za-z]{1,4}\d{1,4}[a-zA-Z]?"
QID_RE = re.compile(rf"(?<![A-Za-z0-9])({QID})(?![A-Za-z0-9])")

# 逻辑类型关键词
SKIP_KW = ["跳转", "跳至", "跳到", "跳转到", "转向", "转入", "终止访问", "终止",
           "结束访问", "提前结束", "跳过", "不需回答", "不用回答", "无需回答"]
DISPLAY_KW = ["出示", "显示", "可见", "才回答", "才出示", "才显示", "仅当", "只有当",
              "仅限", "本题仅", "满足以下条件时", "符合以下条件"]
PIPE_KW = ["引用", "带入", "插入", "替换为", "填入", "自动带入", "piping", "pipe", "取自"]

# 条件运算符（长词在前，避免被短词抢先匹配）
OP_MAP = [
    ("大于等于", ">="), ("小于等于", "<="), ("不等于", "!="), ("不是", "!="),
    (">=", ">="), ("<=", "<="), ("!=", "!="), ("<>", "!="), ("≠", "!="),
    ("大于", ">"), ("小于", "<"), ("等于", "="), ("包含", "in"),
    (">", ">"), ("<", "<"), ("=", "="),
    ("选择", "="), ("选", "="), ("回答", "="), ("答", "="), ("为", "="), ("是", "="),
]
OP_ALT = "|".join(re.escape(k) for k, _ in OP_MAP)

# 取值：1 / 1-3 / 1,2,3 / A / 1~3 / 1至3
_VAL = r"[0-9A-Za-z]+(?:\s*[-~至到]\s*[0-9A-Za-z]+)?"
VALS = rf"{_VAL}(?:\s*(?:[、,，/]|或|和|及)\s*{_VAL})*"
COND_RE = re.compile(rf"(?P<q>{QID})\s*(?:的)?\s*(?:答案|选项|结果|中)?\s*(?P<op>{OP_ALT})\s*(?P<vals>{VALS})")
# 用中文标签写条件：Q1选「男」
COND_LABEL_RE = re.compile(
    rf"(?P<q>{QID})\s*(?:的)?\s*(?:答案|选项|结果)?\s*(?:选择|选|回答|答|为|是)\s*"
    r"[「『“\"'](?P<vals>[^」』”\"']+)[」』”\"']"
)

ARROW_RE = re.compile(rf"(?:->|→|⇒|=>)\s*(?P<t>{QID}|结束|终止|END)", re.I)
SKIP_TARGET_RE = re.compile(rf"(?:跳转到|跳转至|跳转|跳至|跳到|转向|转入|进入)\s*(?:第)?\s*(?P<t>{QID})")
END_RE = re.compile(r"(终止访问|终止|结束访问|提前结束|结束|END)", re.I)


def _norm_op(raw: str) -> str:
    for k, v in OP_MAP:
        if raw == k:
            return v
    return "="


def _split_vals(raw: str) -> List[str]:
    parts = re.split(r"\s*(?:[、,，/]|或|和|及)\s*", raw)
    out: List[str] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        m = re.match(r"^(\d+)\s*[-~至到]\s*(\d+)$", p)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            step = 1 if b >= a else -1
            out.extend(str(i) for i in range(a, b + step, step))
        else:
            out.append(p)
    return out


def parse_condition(text: str) -> Optional[Condition]:
    """从文本里抽第一个条件表达式。"""
    m = COND_LABEL_RE.search(text)
    if m:
        vals = [v.strip() for v in re.split(r"[、,，/]|或|和", m.group("vals")) if v.strip()]
        return Condition(q=m.group("q").upper(), op="=", values=vals, raw=m.group(0))
    m = COND_RE.search(text)
    if not m:
        return None
    op = _norm_op(m.group("op"))
    vals = _split_vals(m.group("vals"))
    if op in (">", ">=", "<", "<=") and vals and not vals[0].isdigit():
        op = "="  # 「Q1>男」这类写法不成立，退回等于
    return Condition(q=m.group("q").upper(), op=op, values=vals, raw=m.group(0))


def _all_qids(text: str) -> List[str]:
    return [m.group(1).upper() for m in QID_RE.finditer(text)]


def _looks_like_logic(text: str) -> bool:
    if any(k in text for k in SKIP_KW + DISPLAY_KW + PIPE_KW):
        return True
    if ARROW_RE.search(text):
        return True
    if COND_RE.search(text) and len(_all_qids(text)) >= 1 and re.search(r"[→⇒]|->", text):
        return True
    return False


def extract_rules(line: str, attached_qid: str, locator: str = "") -> List[LogicRule]:
    """从一行里抽取全部逻辑规则。attached_qid 是这行所归属的题号。"""
    rules: List[LogicRule] = []
    segments = [s for s in re.split(r"[；;]|(?<=[。])", line) if s.strip()]
    for seg in segments:
        seg = seg.strip()
        kinds = set()
        if any(k in seg for k in SKIP_KW) or ARROW_RE.search(seg):
            kinds.add(L_SKIP)
        if any(k in seg for k in DISPLAY_KW):
            kinds.add(L_DISPLAY)
        if any(k in seg.lower() for k in PIPE_KW):
            kinds.add(L_PIPE)
        if not kinds:
            continue

        cond = parse_condition(seg)
        cond_qids = {cond.q} if cond else set()
        qids = _all_qids(seg)
        others = [q for q in qids if q not in cond_qids]
        # 归属题号本身出现在句首时，它不是"另一个题"
        others = [q for q in others if q != attached_qid.upper()] or others

        for kind in kinds:
            target = ""
            source = ""
            if kind == L_SKIP:
                m = SKIP_TARGET_RE.search(seg) or ARROW_RE.search(seg)
                if m:
                    t = m.group("t")
                    target = END if t.upper() in ("结束", "终止", "END") else t.upper()
                elif END_RE.search(seg):
                    target = END
                elif others:
                    target = others[-1]
                else:
                    target = attached_qid.upper()
            elif kind == L_DISPLAY:
                target = others[0] if others else attached_qid.upper()
            else:  # pipe
                source = others[0] if others else (cond.q if cond else "")
                target = attached_qid.upper()

            if not target:
                continue
            rules.append(
                LogicRule(
                    kind=kind,
                    when=cond,
                    target=target,
                    source=source,
                    raw=seg,
                    locator=locator,
                )
            )
    return rules


def describe_rule(r: LogicRule) -> str:
    from .platform import describe_rule_cond
    w = describe_rule_cond(r)
    label = f"出示 {r.target}"
    if r.option_code:
        label = f"出示 {r.target} 的第 {r.option_code} 个选项"
    if r.kind == L_SKIP:
        return f"当 {w} → 跳至 {r.target}"
    if r.kind == L_DISPLAY:
        return f"当 {w} → {label}"
    return f"{r.target} 引用 {r.source or '?'} 的答案（条件 {w}）"
