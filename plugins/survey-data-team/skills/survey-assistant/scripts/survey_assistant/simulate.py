"""模拟数据生成器（A-1）。

给定 spec.json（问卷逻辑）+ industry_brief 的 dist 配置，生成"看起来像真的"的答卷数据，
输出数字版 + 文字版 xlsx，可直接喂回 A2→A7 全链路做测试或给客户演示。

设计铁律：
  1. 逻辑必须真执行：按 order 逐题走，display 决定显示、skip 决定跳转（含 END 终止）、
     option_code 选项级显示、max_choices 限选、排他项互斥、pipe 引用前序答案。
     生成完必须能过 A4（0 hard），否则模拟器不合格。
  2. 比例优先取行业简报 dist（带来源），未覆盖的题用默认先验（均匀 + 首项略高），
     所有随机来自 random.Random(seed)——固定种子完全可复现。
  3. 开放题文本按题干 + 选项组合生成，用多套句式模板 + 扰动避免重复（A5 相似度阈值 0.9）。
  4. 时长按"题数 × 3秒 + 开放题/多选额外秒数"生成，高于 A5 下限（n题×3秒），
     同时避免直线作答（单选不全同一码）。
  5. 数值一律代码算，不用 LLM，不用心算。

输出列结构完全对齐 map.json 的 columns（数字版用 col 名 + 编码值；
文字版同序，表头换成"题号_题干_题型"，值换成标签）。
"""

from __future__ import annotations

import json
import os
import random
import re
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple

from openpyxl import Workbook

from .spec import (END, L_DISPLAY, L_PIPE, L_SKIP,
                   T_MATRIX, T_MULTI, T_NUMERIC, T_OPEN, T_RANK,
                   T_SCALE, T_SINGLE, T_DROPDOWN, T_UNKNOWN, Spec)
from .spec import now_str

EXCLUSIVE_STRONG = ("以上都不", "以上条件都不能", "都没有", "都不愿意", "都不想")
EXCLUSIVE_WEAK = ("说不准", "还没想好", "不记得具体名称", "没有想用的功能")

SYSTEM_FIELDS_DEFAULT = {
    "投放类型": "模拟数据",
    "投放名称": "SIMULATION",
    "渠道名称": "模拟",
    "答题状态": "完成",
    "国家": "中国",
    "设备类型": "手机",
    "浏览器": "微信",
    "操作系统": "Android",
    "语言": "zh-CN",
}


# ---------------------------------------------------------------- 表达式求值

def eval_expr(expr: Optional[Dict[str, Any]], answers: Dict[str, Set[str]]) -> bool:
    """按 equation 语义求值：atom = 「题 q 的选中编码包含 code」。
    answers: qid -> 选中编码集合（单选为单元素集）。与 missing_audit.eval_expr 对齐。"""
    if not expr:
        return True
    if expr.get("type") == "atom":
        return expr.get("code") in answers.get(expr.get("q"), set())
    op = expr.get("op")
    args = expr.get("args", [])
    if op == "&&":
        return all(eval_expr(a, answers) for a in args)
    if op == "||":
        return any(eval_expr(a, answers) for a in args)
    return False


def rule_cond(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """logic 规则的条件：优先 expr，兼容 when（老式 Condition）。"""
    if r.get("expr"):
        return r["expr"]
    w = r.get("when")
    if isinstance(w, dict) and w.get("q"):
        vals = [str(x) for x in (w.get("values") or [])]
        atoms = [{"type": "atom", "q": w["q"], "code": c} for c in vals]
        if not atoms:
            return {"type": "atom", "q": w["q"], "code": ""}
        if len(atoms) == 1:
            return atoms[0]
        return {"type": "||", "args": atoms}
    return None


# ---------------------------------------------------------------- 分布先验

def default_dist(q: Dict[str, Any]) -> Dict[str, float]:
    """无行业来源时的默认先验：均匀，但首项与末项略微调高/调低制造自然偏态。"""
    codes = [o["code"] for o in q.get("options", [])]
    n = len(codes)
    if n == 0:
        return {}
    weights: List[float] = []
    for i in range(n):
        w = 1.0
        if i == 0:
            w = 1.35          # 首项（常为"是/使用过/满意"）略高
        elif i == n - 1:
            w = 0.7           # 末项略低
        weights.append(w)
    s = sum(weights)
    return {c: w / s for c, w in zip(codes, weights)}


def pick_weighted(rng: random.Random, dist: Dict[str, float]) -> Optional[str]:
    if not dist:
        return None
    items = [(c, v) for c, v in dist.items() if v > 0]
    if not items:
        return None
    codes = [c for c, _ in items]
    ws = [v for _, v in items]
    return rng.choices(codes, weights=ws, k=1)[0]


# ---------------------------------------------------------------- 开放题文本

OPEN_TEMPLATES = [
    "{lead}，{reason}，{tail}。",
    "主要是{reason}；{tail}。",
    "{lead}：{reason}。",
    "我觉得{reason}，{tail}。",
    "{reason}，这点对我挺重要的。",
]
LEADS = ["整体还行", "比较满意", "基本符合预期", "可以接受", "体验不错", "中规中矩"]
REASONS_TEMPLATE = [
    "价格合适", "用着顺手", "品质稳定", "朋友推荐", "活动力度大", "服务响应快",
    "功能够用", "包装方便", "口感不错", "性价比高", "品牌信得过", "选择余地多",
    "{brand}这个牌子我一直在用", "习惯了{b}这个味道", "身边人都在用{a}",
]
TAILS = ["以后还会继续用", "希望多出点新口味", "推荐给朋友了", "看活动再决定", "暂时没有特别不满"]


def gen_open_text(rng: random.Random, q: Dict[str, Any], answers: Dict[str, Set[str]],
                  q_labels: Dict[str, Dict[str, str]]) -> str:
    """按题干+选中选项拼真实感文本，多模板+扰动避免重复。"""
    text = q.get("text", "")
    # 收集该题自身及依赖题的选中标签做素材
    tokens: List[str] = []
    for dep, codes in answers.items():
        if not codes:
            continue
        labs = q_labels.get(dep, {})
        for c in sorted(codes)[:2]:
            if c in labs:
                tokens.append(labs[c])
    brand = rng.choice(tokens) if tokens else "这个牌子"
    b = rng.choice(tokens) if tokens else "原来的"
    a = rng.choice(tokens) if tokens else "大家"

    tpl = rng.choice(OPEN_TEMPLATES)
    reason = rng.choice(REASONS_TEMPLATE).format(brand=brand, b=b, a=a)
    # 少量样本给出更短/更长的答案，制造自然分布
    lead = rng.choice(LEADS)
    tail = rng.choice(TAILS)
    out = tpl.format(lead=lead, reason=reason, tail=tail)
    if rng.random() < 0.12:
        out = out.replace("。", "！", 1)
    if "为什么" in text or "原因" in text:
        out = f"因为{reason}，{tail}。"
    return out[:200]


# ---------------------------------------------------------------- 单样本生成

def gen_respondent(rng: random.Random, qs: List[Dict[str, Any]],
                   dist_cfg: Dict[str, Dict[str, float]],
                   q_labels: Dict[str, Dict[str, str]],
                   q_by_id: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """生成一个样本：返回 {qid: {'codes':set, 'text':str, 'open':str}}。"""
    answers: Dict[str, Set[str]] = {}
    detail: Dict[str, Dict[str, Any]] = {}
    terminated = False

    for q in sorted(qs, key=lambda x: x.get("order", 0)):
        qid = q["id"]
        rules = q.get("logic", [])

        # 1) 显示判定（题目级 display）。无 display 规则 = 默认显示。
        disp_rules = [r for r in rules if r.get("kind") == L_DISPLAY and not r.get("option_code")]
        shown = True
        if disp_rules:
            shown = any(eval_expr(rule_cond(r), answers) for r in disp_rules)
        # 2) 终止后续题不再作答
        if terminated or not shown:
            detail[qid] = {"codes": set(), "text": "", "open": "", "shown": False}
            continue

        qtype = q.get("type", T_UNKNOWN)
        opts = q.get("options", [])
        valid_codes = {o["code"] for o in opts}

        # pipe 题（选项从来源题带出）：答案必须落在来源题的选中项里。
        # 例如 Q4bx 的选项 = Q4b 的多选选中项，直接继承一个，避免写出来源没选的码。
        pipe_src = ""
        for r in rules:
            if r.get("kind") == L_PIPE and r.get("source"):
                pipe_src = r["source"]
                break

        # 选项级显示：隐藏选项不参与抽取
        opt_rules = [r for r in rules if r.get("kind") == L_DISPLAY and r.get("option_code")]
        allowed = set(valid_codes)
        if pipe_src and not allowed:
            # pipe 题自身无选项表，合法码 = 来源题的全部选项码
            src_q = q_by_id.get(pipe_src)
            if src_q:
                allowed = {o["code"] for o in src_q.get("options", [])}
        for r in opt_rules:
            code = r.get("option_code")
            if code and not eval_expr(rule_cond(r), answers):
                allowed.discard(code)

        dist = dist_cfg.get(qid) or default_dist(q)
        if pipe_src:
            src_codes = answers.get(pipe_src, set())
            if not dist and src_codes:
                dist = {c: 1.0 / len(src_codes) for c in sorted(src_codes)}

        dist = {c: v for c, v in dist.items() if c in allowed}

        codes: Set[str] = set()
        open_text = ""

        if pipe_src:
            # pipe 题独立分支：答案直接来自来源题的选中项，不走默认分布
            src_codes = answers.get(pipe_src, set()) & allowed
            if src_codes:
                # 必须排序：Python set 迭代顺序受 hash 随机化影响，跨进程不一致会破坏可复现性
                pool = {c: dist.get(c, 1.0) for c in sorted(src_codes)}
                c = pick_weighted(rng, pool)
                codes = {c} if c else set()
        elif qtype in (T_SINGLE, T_DROPDOWN, T_SCALE, T_RANK, T_UNKNOWN):
            c = pick_weighted(rng, dist)
            if c:
                codes = {c}
        elif qtype in (T_MULTI, T_MATRIX):
            # 排除强排他项后抽取；若抽到排他项则清空其它
            strong = {o["code"] for o in opts
                      if any(k in o.get("label", "") for k in EXCLUSIVE_STRONG)}
            pool = {c: v for c, v in dist.items() if c not in strong}
            k = rng.randint(1, min(3, len(pool) or 1))
            picked = []
            for _ in range(k):
                c = pick_weighted(rng, pool)
                if c and c not in picked:
                    picked.append(c)
            # max_choices 约束
            mc = q.get("max_choices")
            if mc:
                picked = picked[:mc]
            # 小概率选排他项（且独占）
            if strong and rng.random() < 0.12:
                codes = {rng.choice(sorted(strong))}
            else:
                codes = set(picked)
        elif qtype == T_NUMERIC:
            sc = q.get("scale") or {}
            lo, hi = int(sc.get("min", 18)), int(sc.get("max", 60))
            val = rng.randint(lo, hi)
            open_text = str(val)
        elif qtype == T_OPEN:
            open_text = gen_open_text(rng, q, answers, q_labels)
        else:
            c = pick_weighted(rng, dist)
            if c:
                codes = {c}

        # 4) "其他（请注明）"文本
        other_codes = {o["code"] for o in opts
                       if o.get("other") or "其他" in o.get("label", "")}
        if codes & other_codes and qtype in (T_SINGLE, T_MULTI):
            open_text = gen_open_text(rng, q, answers, q_labels)

        answers[qid] = codes
        detail[qid] = {"codes": codes, "text": "", "open": open_text,
                       "shown": True, "other": bool(codes & other_codes)}

        # 5) 终止判断必须在写入本题答案之后：S1 的终止条件依赖 S1 自身答案。
        #    命中 END 后清空本题（终止题本身不计入结果），后续题全部留空。
        term_rules = [r for r in rules if r.get("kind") == L_SKIP and r.get("target") == END]
        if any(eval_expr(rule_cond(r), answers) for r in term_rules):
            terminated = True
            answers.pop(qid, None)
            detail[qid] = {"codes": set(), "text": "", "open": "", "shown": False}

    return detail


# ---------------------------------------------------------------- 写盘

def _header_for(col: Dict[str, Any], q_by_id: Dict[str, Dict[str, Any]]) -> str:
    """文字版表头：题号_题干_题型（数字版直接用 col['col']）。"""
    qid = col.get("q")
    kind = col.get("kind")
    base = col.get("col", "")
    if not qid:
        return base
    q = q_by_id.get(qid)
    if not q:
        return base
    text = re.sub(r"[_\r\n\t]+", " ", q.get("text", "")).strip()[:40]
    qtype = q.get("type", "")
    typecn = {T_SINGLE: "单选", T_MULTI: "多选", T_OPEN: "开放题", T_NUMERIC: "数字",
              T_SCALE: "量表", T_MATRIX: "矩阵", T_RANK: "排序",
              T_DROPDOWN: "下拉"}.get(qtype, qtype)
    if kind in ("sub_item", "multi_item"):
        code = col.get("option_code", "")
        lab = ""
        for o in q.get("options", []):
            if o["code"] == code:
                lab = o.get("label", "")
                break
        return f"{qid}_{text}_{typecn}_{code}_{lab}"
    if kind == "other_text":
        return f"{qid}_{text}_其他文本"
    return f"{qid}_{text}_{typecn}"


def _cell_value(col: Dict[str, Any], detail: Dict[str, Dict[str, Any]]) -> Any:
    """按列类型取单元格值：数字版=编码，文字版=标签。"""
    qid = col.get("q")
    kind = col.get("kind")
    d = detail.get(qid)
    if not d or not d.get("shown"):
        return ""
    codes = d.get("codes", set())
    if kind == "multi_item":
        return 1 if col.get("option_code") in codes else 0
    if kind == "other_text":
        return d.get("open", "")
    if kind == "sub_item":
        return 1 if col.get("option_code") in codes else 0
    if kind == "open":
        return d.get("open", "")
    # single / exact / 默认：写编码（数字版）；文字版由调用方转换
    if kind == "single" or col.get("match") == "exact":
        return next(iter(codes), "")
    if codes:
        return next(iter(codes), "")
    return d.get("open", "")


def _sys_value(name: str, i: int, rng: random.Random, base_time: datetime,
               idx: int, n_questions: int) -> Any:
    if name == "序号":
        return i + 1
    if name == "答题ID":
        return f"SIM{100000 + i:06d}"
    if name in ("提交答卷时间", "答题开始时间", "答题结束时间"):
        return (base_time + timedelta(minutes=i * 7)).strftime("%Y-%m-%d %H:%M:%S")
    if name in ("所用时间", "答题时长"):
        sec = max(45, n_questions * 4 + rng.randint(0, 180))
        if "分" in name or name == "答题时长":
            return f"{sec // 60}分{sec % 60:02d}秒"
        return sec
    return SYSTEM_FIELDS_DEFAULT.get(name, "")


def write_xlsx(path: str, map_data: Dict[str, Any], rows: List[Dict[str, Dict[str, Any]]],
               q_by_id: Dict[str, Dict[str, Any]], q_labels: Dict[str, Dict[str, str]],
               text_mode: bool, rng: random.Random, n_questions: int) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "data"
    cols = map_data.get("columns", [])
    sys_cols = set(map_data.get("system_columns", []))
    # A5 的 version_value_mismatch 用 map.value_labels 做期望值，
    # 文字版必须用同一份标签（spec 与 map 可能存在康熙部首等字符差异）。
    map_labels: Dict[str, Dict[str, str]] = {
        k: v for k, v in (map_data.get("value_labels") or {}).items() if isinstance(v, dict)
    }

    header = []
    for c in cols:
        if text_mode and not c.get("q"):
            header.append(c.get("col", ""))
        elif text_mode:
            header.append(_header_for(c, q_by_id))
        else:
            header.append(c.get("col", ""))
    ws.append(header)

    base_time = datetime(2026, 12, 1, 9, 0, 0)
    for i, detail in enumerate(rows):
        out_row: List[Any] = []
        for c in cols:
            name = c.get("col", "")
            if c.get("q") is None:
                out_row.append(_sys_value(name, i, rng, base_time, i, n_questions))
                continue
            v = _cell_value(c, detail)
            if text_mode and v not in ("", None):
                qid = c.get("q")
                kind = c.get("kind")
                if kind in ("multi_item", "sub_item"):
                    out_row.append(1 if v == 1 else 0)   # 0/1 保持数值
                elif isinstance(v, str):
                    lab = map_labels.get(qid) or q_labels.get(qid, {})
                    out_row.append(lab.get(v, v))        # 编码 → 标签（与 A5 同口径）
                else:
                    out_row.append(v)
            else:
                out_row.append(v)
        ws.append(out_row)

    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    wb.save(path)


# ---------------------------------------------------------------- 主入口

def generate(spec_path: str, map_path: str, n: int, seed: int,
             dist_path: Optional[str], out_num: str, out_text: str) -> Dict[str, Any]:
    spec = Spec.load(spec_path)
    with open(map_path, "r", encoding="utf-8") as f:
        map_data = json.load(f)

    qs = [q.to_dict() for q in spec.questions]
    q_by_id = {q["id"]: q for q in qs}
    q_labels = {q["id"]: {o["code"]: o["label"] for o in q.get("options", [])} for q in qs}

    dist_cfg: Dict[str, Dict[str, float]] = {}
    dist_sources: Dict[str, List[str]] = {}
    if dist_path and os.path.exists(dist_path):
        with open(dist_path, "r", encoding="utf-8") as f:
            d = json.load(f)
        dist_cfg = d.get("dist", {})
        sources = d.get("sources_by_qid", {})
        for qid, srcs in sources.items():
            dist_sources[qid] = [s.get("url", "") for s in srcs if s.get("url")]

    rng = random.Random(seed)
    # 终止样本（命中 END，如 S1=2 未满18岁）在真实项目中"不计入结果"，
    # 因此生成器只保留走完整份问卷的有效样本；被筛掉的样本重抽直到凑够 n 个。
    rows: List[Dict[str, Dict[str, Any]]] = []
    screened = 0
    max_attempts = n * 20
    for _ in range(max_attempts):
        if len(rows) >= n:
            break
        detail = gen_respondent(rng, qs, dist_cfg, q_labels, q_by_id)
        first = min(qs, key=lambda x: x.get("order", 0))
        if not detail.get(first["id"], {}).get("shown", False):
            screened += 1
            continue
        rows.append(detail)

    write_xlsx(out_num, map_data, rows, q_by_id, q_labels, False,
               random.Random(seed + 1), len(qs))
    write_xlsx(out_text, map_data, rows, q_by_id, q_labels, True,
               random.Random(seed + 1), len(qs))

    covered = sorted(set(dist_cfg) & set(q_by_id))
    uncovered = sorted(set(q_by_id) - set(dist_cfg))
    meta = {
        "generated_at": now_str(),
        "seed": seed,
        "n": n,
        "screened_out": screened,
        "question_count": len(qs),
        "spec": spec_path,
        "map": map_path,
        "dist_source": dist_path or "",
        "dist_covered_questions": covered,
        "dist_default_questions": uncovered,
        "dist_sources_by_qid": dist_sources,
        "out_numeric": out_num,
        "out_text": out_text,
    }
    return meta
