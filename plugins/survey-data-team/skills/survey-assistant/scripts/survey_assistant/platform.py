"""问卷平台导出文件适配器（A1 路径 3）。

适配「问卷星 / 类似平台」的两份导出：
  1) 题目导出表 xlsx —— 4 列：题型标签 / 题号或选项码 / 文本 / 备注
  2) 逻辑方程式表 xlsx —— 3 列：条件 / 动作 / 结果

与自由文本解析的关键差别：
  - 题型由 A 列【】声明，不做关键词猜测
  - 逻辑不在题干里，而在 equation 表的布尔表达式里，直接编译成结构化条件
  - 选项码是 "1.0" 浮点形式，统一规范化为 "1"
  - 级联题是 (一级, 二级) 配对，单独存 cascade
  - 支持选项级显示（如 Q2b_6：只显示该题第 6 个选项）

输出仍然是标准 Spec，下游（对齐/质检/出表）不需要知道来源格式。
"""

from __future__ import annotations

import os
import re
import warnings
from typing import Any, Dict, List, Optional, Tuple

from .spec import (
    END, L_DISPLAY, L_PIPE, L_SKIP,
    T_DROPDOWN, T_MATRIX, T_MULTI, T_NUMERIC, T_OPEN,
    T_RANK, T_SCALE, T_SINGLE, T_UNKNOWN,
    Condition, LogicRule, Option, Question, Spec, now_str,
)

# 题号允许双字母后缀：S1 / S2a / Q4bx / Q7ax / Q13a
QID_RE = re.compile(r"^[A-Za-z]+\d+[a-z]*$")
OPTCODE_RE = re.compile(r"^(\d+)\.0$")
ATOM_RE = re.compile(r"([A-Za-z]+\d*[a-z]*)_(\d+)==true")
TYPE_TAG_RE = re.compile(r"【[^】]*题[^】]*】")

TYPE_MAP = {
    "单选题": T_SINGLE, "多选题": T_MULTI, "级联题": T_DROPDOWN,
    "下拉题": T_DROPDOWN, "矩阵题": T_MATRIX, "量表题": T_SCALE,
    "排序题": T_RANK, "填空题": T_OPEN, "数字题": T_NUMERIC,
    "开放题": T_OPEN,
}


def _s(v: Any) -> str:
    return "" if v is None else str(v).strip().replace("\n", " ").replace("\r", " ")


# ----------------------------------------------------------- 布尔表达式解析

class ExprParser:
    """解析 equation 表条件列：支持 && / || / 括号 / Q2_1==true 原子。"""

    def __init__(self, text: str):
        self.s = text
        self.i = 0

    def _skip(self) -> None:
        while self.i < len(self.s) and self.s[self.i].isspace():
            self.i += 1

    def parse(self) -> Dict[str, Any]:
        e = self._or()
        self._skip()
        if self.i < len(self.s):
            raise ValueError(f"条件表达式在第 {self.i} 字符处未解析完：{self.s[self.i:]}")
        return e

    def _or(self) -> Dict[str, Any]:
        args = [self._and()]
        while True:
            self._skip()
            if self.s.startswith("||", self.i):
                self.i += 2
                args.append(self._and())
            else:
                break
        return args[0] if len(args) == 1 else {"op": "||", "args": args}

    def _and(self) -> Dict[str, Any]:
        args = [self._atom()]
        while True:
            self._skip()
            if self.s.startswith("&&", self.i):
                self.i += 2
                args.append(self._atom())
            else:
                break
        return args[0] if len(args) == 1 else {"op": "&&", "args": args}

    def _atom(self) -> Dict[str, Any]:
        self._skip()
        if self.i < len(self.s) and self.s[self.i] == "(":
            self.i += 1
            e = self._or()
            self._skip()
            if self.i < len(self.s) and self.s[self.i] == ")":
                self.i += 1
            return e
        m = ATOM_RE.match(self.s, self.i)
        if not m:
            raise ValueError(f"无法识别的原子条件：{self.s[self.i:][:50]}")
        self.i = m.end()
        return {"type": "atom", "q": m.group(1), "code": m.group(2)}


def parse_expr(text: str) -> Dict[str, Any]:
    return ExprParser(text).parse()


def expr_atoms(e: Dict[str, Any]) -> List[Tuple[str, str]]:
    """收集表达式里引用的 (题号, 选项码)。"""
    if e.get("type") == "atom":
        return [(e["q"], e["code"])]
    out: List[Tuple[str, str]] = []
    for a in e.get("args", []):
        out.extend(expr_atoms(a))
    return out


def describe_expr(e: Optional[Dict[str, Any]]) -> str:
    if not e:
        return "无条件"
    if e.get("type") == "atom":
        return f'{e["q"]}={e["code"]}'
    joiner = " 且 " if e.get("op") == "&&" else " 或 "
    parts = [describe_expr(a) for a in e.get("args", [])]
    return "(" + joiner.join(parts) + ")"


def describe_rule_cond(r: LogicRule) -> str:
    """优先用结构化表达式描述，兼容旧的 when 字段。"""
    if r.expr:
        return describe_expr(r.expr)
    return r.when.describe() if r.when else "无条件"


# ----------------------------------------------------------- 题目导出表

def _read_rows(path: str) -> Tuple[str, List[List[str]]]:
    import openpyxl
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.active
    rows = [[_s(v) for v in r] for r in ws.iter_rows(values_only=True)]
    return ws.title, rows


def parse_question_export(path: str) -> Tuple[List[Question], Dict[str, Any], List[str]]:
    sheet, rows = _read_rows(path)
    qs: List[Question] = []
    warns: List[str] = []
    meta: Dict[str, Any] = {"title": "", "welcome": "", "sheet": sheet}
    cur: Optional[Question] = None

    def cell(row: List[str], idx: int) -> str:
        return row[idx] if idx < len(row) else ""

    for i, row in enumerate(rows, 1):
        a, b, c, d = (cell(row, k) for k in range(4))
        if a in ("问卷标题", "问卷欢迎语"):
            if a == "问卷标题":
                meta["title"] = b or c
            else:
                meta["welcome"] = b or c
            continue
        if not any((a, b, c, d)):
            continue

        # 新题：A 列【题型】 + B 列题号
        if a.startswith("【") and QID_RE.fullmatch(b):
            if cur is not None:
                qs.append(cur)
            label = a.strip("【】").split("，")[0].split(",")[0].strip()
            qtype = TYPE_MAP.get(label, T_UNKNOWN)
            raw_text = c
            text = TYPE_TAG_RE.sub("", raw_text).strip()
            cur = Question(id=b, order=len(qs) + 1, qtype=qtype,
                           text=text, locator=f"{sheet}!R{i}")
            if qtype == T_UNKNOWN:
                cur.notes.append(f"未识别题型标签「{a}」，请人工确认")
                warns.append(f"{b}：未识别题型标签「{a}」")
            m = re.search(r"最多选\s*(\d+)\s*项", raw_text)
            if m:
                cur.max_choices = int(m.group(1))
            if d:
                cur.notes.append(f"题目备注：{d}")
            continue

        if cur is None:
            continue

        # 选项行：B 列 "1.0"
        om = OPTCODE_RE.fullmatch(b)
        if om:
            code = om.group(1)
            label = c
            other = "其他" in label and ("请注明" in d or "请注明" in label)
            cur.options.append(Option(code=code, label=label, other=other))
            if "其他请注明" in d or "其他请注明" in label:
                cur.open_text = True
            if d and d not in ("选项固定", "选项随机", "选项固定&其他请注明",
                               "选项固定 & 其他请注明"):
                cur.notes.append(f"选项 {code} 备注：{d}")
            continue

        # 级联题：(一级, 二级) 配对
        if cur.qtype == T_DROPDOWN and c and d:
            if c == "一级选项" and d == "二级选项":
                continue
            cur.cascade.append([c, d])
            continue

        # 其他非空行：作为题干补充说明
        if c and not b and not a.startswith("【"):
            cur.text = (cur.text + " " + c).strip()

    if cur is not None:
        qs.append(cur)

    # 声明为单/多选却没有选项 → 疑似引用题 / 漏导出
    for q in qs:
        if q.qtype in (T_SINGLE, T_MULTI) and not q.options:
            q.notes.append("题干存在但导出表无选项，疑似「关联上题选中项」的引用题，选项来源需人工补录")
            warns.append(f"{q.id}：无选项（疑似引用题），选项来源需人工补录")
        if q.qtype == T_DROPDOWN and q.cascade:
            q.notes.append(f"级联题，共 {len(q.cascade)} 组 (一级, 二级) 配对")
    return qs, meta, warns


# ----------------------------------------------------------- 逻辑方程式表

def parse_equation_export(path: str, qs: List[Question]) -> Tuple[List[str], Dict[str, Any]]:
    sheet, rows = _read_rows(path)
    byid = {q.id: q for q in qs}
    warns: List[str] = []
    stats: Dict[str, Any] = {
        "rows": 0, "skip": 0, "display": 0, "option_display": 0,
        "expr_refs": 0, "dangling_refs": [], "dangling_targets": [],
        "targets": set(), "condition_qs": set(),
    }

    def cell(row: List[str], idx: int) -> str:
        return row[idx] if idx < len(row) else ""

    for i, row in enumerate(rows, 1):
        cond, action, result = (cell(row, k) for k in range(3))
        if i == 1 and cond == "条件":
            continue
        if not cond:
            continue
        stats["rows"] += 1
        try:
            expr = parse_expr(cond)
        except ValueError as e:
            warns.append(f"equation!R{i}：条件解析失败（{e}），原文={cond}")
            continue

        atoms = expr_atoms(expr)
        stats["expr_refs"] += len(atoms)
        # 核对：条件引用的题与选项是否真实存在
        for q, code in atoms:
            stats["condition_qs"].add(q)
            if q not in byid:
                msg = f"equation!R{i}：条件引用不存在的题 {q}_{code}"
                stats["dangling_refs"].append(msg)
                warns.append(msg)
            elif code not in {o.code for o in byid[q].options}:
                msg = (f"equation!R{i}：条件引用 {q}_{code}，但 {q} 的选项中没有 {code}"
                       f"（实际有 {[o.code for o in byid[q].options]}）")
                stats["dangling_refs"].append(msg)
                warns.append(msg)

        targets = [t.strip() for t in result.split(",") if t.strip()]

        # 动作 1：提前结束
        if "结束" in action or "终止" in action:
            hosts = sorted({q for q, _ in atoms} & set(byid)) or []
            for h in hosts:
                byid[h].logic.append(LogicRule(
                    kind=L_SKIP, when=None, target=END, raw=f"{cond} → {action}",
                    expr=expr, locator=f"{sheet}!R{i}"))
                stats["skip"] += 1
            if not hosts:
                warns.append(f"equation!R{i}：提前结束规则找不到可挂载的题目")
            continue

        # 动作 2：显示
        if "显示" in action or "出示" in action:
            for t in targets:
                m = re.fullmatch(r"([A-Za-z]+\d*[a-z]*)_(\d+)", t)
                qid, optcode = (m.group(1), m.group(2)) if m else (t, "")
                stats["targets"].add(qid)
                if qid not in byid:
                    msg = f"equation!R{i}：显示目标题 {t} 在题目导出表中不存在"
                    stats["dangling_targets"].append(msg)
                    warns.append(msg)
                    continue
                if m and optcode not in {o.code for o in byid[qid].options}:
                    msg = f"equation!R{i}：选项级显示 {t}，但 {qid} 没有选项 {optcode}"
                    stats["dangling_targets"].append(msg)
                    warns.append(msg)
                byid[qid].logic.append(LogicRule(
                    kind=L_DISPLAY, when=None, target=qid,
                    option_code=optcode,
                    raw=f"{cond} → 显示 {t}", expr=expr,
                    locator=f"{sheet}!R{i}"))
                stats["display"] += 1
                if optcode:
                    stats["option_display"] += 1
            continue

        warns.append(f"equation!R{i}：未识别动作「{action}」，原文={cond}")

    stats["targets"] = sorted(stats["targets"])
    stats["condition_qs"] = sorted(stats["condition_qs"])
    return warns, stats


# ----------------------------------------------------------- 引用关系补录

def apply_pipe_hints(qs: List[Question], hints: Optional[Dict[str, Any]]) -> List[str]:
    """从外部补录关联题的取值来源。

    hints 格式：
      {"source": "用户提供的平台截图", "links": [{"q":"Q4bx","source":"Q4b"}, ...]}
    这些关系不在平台导出文件里，必须显式标注来源并列入待人工确认。
    """
    if not hints:
        return []
    byid = {q.id: q for q in qs}
    warns: List[str] = []
    src_tag = str(hints.get("source", "外部补录（来源未标注）")).strip()
    # 来源说明里常自带「需人工确认」，避免与工具后缀重复
    for tail in ("，需人工确认", ",需人工确认", "需人工确认"):
        if src_tag.endswith(tail):
            src_tag = src_tag[: -len(tail)].rstrip("，, ")
            break
    for link in hints.get("links", []):
        qid, source = link.get("q", ""), link.get("source", "")
        if qid not in byid:
            warns.append(f"引用关系补录：{qid} 不在题目表中，已跳过")
            continue
        if source and source not in byid:
            warns.append(f"引用关系补录：{qid} 的来源题 {source} 不存在，已跳过")
            continue
        q = byid[qid]
        q.logic.append(LogicRule(
            kind=L_PIPE, when=None, target=qid, source=source,
            raw=f"关联 [{source}] 选中项（来源：{src_tag}，需人工确认）",
            locator=src_tag))
        q.notes.append(f"关联题，选项来源 {source}（{src_tag}，需人工确认）")
        warns.append(f"{qid} 关联 {source}：来源为 {src_tag}，需人工确认")
    return warns


# ----------------------------------------------------------- 交叉核对

def crosscheck(qs: List[Question], stats: Dict[str, Any]) -> List[str]:
    """题目表 ↔ 逻辑表交叉核对。不自动判定对错，只列事实。"""
    warns: List[str] = []
    ids = {q.id for q in qs}
    mentioned = set(stats.get("targets", [])) | set(stats.get("condition_qs", []))
    never = [q for q in qs if q.id not in mentioned]
    if never:
        warns.append(
            "题目导出表中有 %d 题在逻辑方程式中完全未出现（可能是无条件题，也可能是漏配逻辑，"
            "需人工确认）：%s" % (len(never), "、".join(q.id for q in never)))
    opt_disp = [(q.id, r.option_code) for q in qs for r in q.logic
                if r.kind == L_DISPLAY and r.option_code]
    if opt_disp:
        warns.append("存在 %d 条选项级显示逻辑（只显示某题的某个选项），"
                     "A3 逻辑审核与 A2 对齐需单独处理：%s"
                     % (len(opt_disp), "、".join(f"{a}_{b}" for a, b in opt_disp)))
    return warns


# ----------------------------------------------------------- 主入口

def build_spec(question_path: str,
               equation_path: Optional[str] = None,
               pipe_hints: Optional[Dict[str, Any]] = None) -> Tuple[Spec, Dict[str, Any]]:
    qs, meta, warns = parse_question_export(question_path)
    stats: Dict[str, Any] = {}
    if equation_path:
        w2, stats = parse_equation_export(equation_path, qs)
        warns.extend(w2)
    warns.extend(apply_pipe_hints(qs, pipe_hints))
    if stats:
        warns.extend(crosscheck(qs, stats))

    spec = Spec(
        questions=qs,
        meta={
            "source_file": os.path.basename(question_path),
            "source_format": "platform_export",
            "equation_file": os.path.basename(equation_path) if equation_path else "",
            "title": meta.get("title", ""),
            "welcome": meta.get("welcome", ""),
            "parsed_at": now_str(),
            "adapter": "platform.py",
        },
        warnings=warns,
        unparsed=[],
    )
    return spec, stats
