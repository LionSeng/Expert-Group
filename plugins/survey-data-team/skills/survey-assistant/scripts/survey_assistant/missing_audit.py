"""A4 缺失与逻辑一致性审核：spec + map + 数据 → 样本级 flag 清单。

代码只做可判定的硬规则，语义判断留给团员：

  1. 应展示却未作答          hard
  2. 不应展示却有作答        hard
  3. 多选题应展示却零选      hard
  4. 多选题超过 max_choices  hard
  5. 选项级显示违规          hard（隐藏选项被选中）
  6. 引用题取值越界          hard（pipe 题答案不在来源题选中项内）
  7. 排他项与其它项共存      hard（明确排他）/ soft（语义疑似排他）
  8. 终止规则命中却继续作答  hard
  9. 答题状态非「完成」      hard
  10. 答题ID 重复            hard

输出统一 flag 结构（比 A3 多 respondent / value 字段），供 A6 汇总：
  {id, stage, level, qid, rule, evidence, suggestion, locator, respondent, value}
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from .dataio import Dataset, is_blank, norm_code
from .spec import (
    END, L_DISPLAY, L_PIPE, L_SKIP,
    T_MULTI, T_RANK, Spec,
)

FLAG_HARD = "hard"
FLAG_SOFT = "soft"

# 明确排他：与任何其它选项都不该共存
EXCLUSIVE_STRONG = ("以上都不", "以上条件都不能", "都没有", "都不愿意", "都不想")
# 语义疑似排他：需人工确认是否允许共存。
# 必须用完整短语，不能用「目前没有」这类片段——实测会把
# 「目前没有明确需要，觉得以后再做也来得及」误判成排他项。
EXCLUSIVE_WEAK = ("说不准", "还没想好", "不记得具体名称", "没有想用的功能")


def _flag(seq: int, level: str, qid: str, rule: str, evidence: str,
          suggestion: str, respondent: str = "", value: str = "",
          locator: str = "") -> Dict[str, str]:
    return {
        "id": f"A4-{level.upper()[:1]}{seq:04d}",
        "stage": "A4",
        "level": level,
        "qid": qid,
        "rule": rule,
        "evidence": evidence,
        "suggestion": suggestion,
        "locator": locator,
        "respondent": respondent,
        "value": value,
    }


# ---------------------------------------------------------------- 表达式求值

def selected_codes(ds: Dataset, row: int, qid: str) -> Set[str]:
    """该题在某一行的选中编码集合。单选/下拉返回 {code}，多选返回选中集合。"""
    if not ds.q_cols.get(qid):
        return set()
    qtype = ds.qtype(qid)
    if qtype in (T_MULTI, T_RANK):
        return ds.multi_codes(row, qid)
    c = ds.single_code(row, qid)
    return {c} if c else set()


def eval_expr(ds: Dataset, row: int, e: Optional[Dict[str, Any]]) -> bool:
    """按 equation 语义求值：atom = 「题 q 的答案包含编码 code」。"""
    if not e:
        return True
    if e.get("type") == "atom":
        return e["code"] in selected_codes(ds, row, e["q"])
    op = e.get("op")
    args = e.get("args", [])
    if op == "&&":
        return all(eval_expr(ds, row, a) for a in args)
    if op == "||":
        return any(eval_expr(ds, row, a) for a in args)
    return False


def display_rules(q) -> List[Any]:
    """题目级显示规则（不含选项级），去重。"""
    seen = set()
    out = []
    for r in q.logic:
        if r.kind != L_DISPLAY or r.option_code:
            continue
        key = repr(r.expr)
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def option_display_rules(q) -> Dict[str, List[Any]]:
    """选项码 → 该选项的显示规则列表。"""
    out: Dict[str, List[Any]] = {}
    for r in q.logic:
        if r.kind == L_DISPLAY and r.option_code:
            out.setdefault(r.option_code, []).append(r)
    return out


def should_show(ds: Dataset, row: int, q) -> bool:
    rules = display_rules(q)
    if not rules:
        return True
    return any(eval_expr(ds, row, r.expr) for r in rules)


# ---------------------------------------------------------------- 主流程

def audit(spec: Spec, map_data: Dict[str, Any], data_path: str) -> Dict[str, Any]:
    ds = Dataset(data_path, map_data, spec)
    flags: List[Dict[str, str]] = []
    seq = 0
    qs = spec.questions

    # --- 9/10：样本级前置检查 ---
    status_col = "答题状态"
    id_col = "答题ID"
    seen_ids: Dict[str, int] = {}
    for i in range(ds.n):
        rid = ds.respondent_id(i)
        st = ds.system_value(i, status_col).strip()
        if ds.has_col(status_col) and st and st != "完成":
            seq += 1
            flags.append(_flag(
                seq, FLAG_HARD, "", "status_not_complete",
                f"答题状态为「{st}」，不是「完成」", "确认是否纳入分析样本",
                rid, st))
        if ds.has_col(id_col):
            v = ds.system_value(i, id_col).strip()
            if v:
                if v in seen_ids:
                    seq += 1
                    flags.append(_flag(
                        seq, FLAG_HARD, "", "duplicate_respondent_id",
                        f"答题ID {v} 与第 {seen_ids[v] + 1} 条记录重复",
                        "核实是否重复提交或导出重复", rid, v))
                else:
                    seen_ids[v] = i

    # --- 8：终止规则命中却继续作答 ---
    for q in qs:
        for r in q.logic:
            if r.kind != L_SKIP or r.target != END:
                continue
            for i in range(ds.n):
                if not eval_expr(ds, i, r.expr):
                    continue
                later = [x.id for x in qs if x.order > q.order
                         and ds.is_answered(i, x.id)]
                if later:
                    seq += 1
                    flags.append(_flag(
                        seq, FLAG_HARD, q.id, "continued_after_terminate",
                        f"{q.id} 命中终止条件（{r.raw or ''}），但后面仍有 "
                        f"{len(later)} 题有作答：{'、'.join(later[:8])}",
                        "核对终止逻辑是否未生效，或数据来自不同版本",
                        ds.respondent_id(i), ""))

    # --- 1~7：逐题逐样本 ---
    for q in qs:
        if not ds.q_cols.get(q.id):
            continue
        od = option_display_rules(q)
        is_multi = q.qtype in (T_MULTI, T_RANK)
        excl_strong = {o.code for o in q.options
                       if any(k in o.label for k in EXCLUSIVE_STRONG)}
        excl_weak = {o.code for o in q.options
                     if any(k in o.label for k in EXCLUSIVE_WEAK)} - excl_strong

        for i in range(ds.n):
            rid = ds.respondent_id(i)
            show = should_show(ds, i, q)
            answered = ds.is_answered(i, q.id)

            # 1 / 2
            if show and not answered:
                seq += 1
                flags.append(_flag(
                    seq, FLAG_HARD, q.id, "missing_when_shown",
                    f"{q.id} 满足显示条件但无任何作答（必答={q.required}）",
                    "核实是拒答、平台漏记还是导出缺失", rid, ""))
                continue
            if not show and answered:
                seq += 1
                flags.append(_flag(
                    seq, FLAG_HARD, q.id, "answered_when_hidden",
                    f"{q.id} 不满足显示条件却有作答",
                    "核实显示逻辑是否未生效，或数据与逻辑版本不匹配", rid, ""))
                continue
            if not show:
                continue

            codes = selected_codes(ds, i, q.id)

            # 3
            if is_multi and not codes:
                seq += 1
                flags.append(_flag(
                    seq, FLAG_HARD, q.id, "multi_zero_selected",
                    f"{q.id} 是多选题，应展示但一题未选",
                    "核实是拒答还是导出丢失", rid, ""))
                continue

            # 4
            if is_multi and q.max_choices and len(codes) > q.max_choices:
                seq += 1
                flags.append(_flag(
                    seq, FLAG_HARD, q.id, "exceed_max_choices",
                    f"{q.id} 选了 {len(codes)} 项，超过上限 {q.max_choices} 项："
                    + "、".join(sorted(codes)),
                    "核实平台限选是否生效", rid, ",".join(sorted(codes))))

            # 5：选项级显示
            for code in sorted(codes):
                rules = od.get(code)
                if not rules:
                    continue
                if not any(eval_expr(ds, i, r.expr) for r in rules):
                    seq += 1
                    flags.append(_flag(
                        seq, FLAG_HARD, q.id, "hidden_option_selected",
                        f"{q.id} 的选项 {code} 不满足显示条件却被选中",
                        "核实选项级显示逻辑是否生效", rid, code))

            # 7：排他项共存
            if is_multi and len(codes) > 1:
                hit = codes & excl_strong
                if hit:
                    others = sorted(codes - excl_strong)
                    seq += 1
                    flags.append(_flag(
                        seq, FLAG_HARD, q.id, "exclusive_conflict",
                        f"{q.id} 同时选了排他项 {'、'.join(sorted(hit))} 与其它项 "
                        + "、".join(others),
                        "排他项与其它项不应共存，核实平台是否做了互斥控制",
                        rid, ",".join(sorted(codes))))
                hit_w = codes & excl_weak
                if hit_w and not hit:
                    others = sorted(codes - excl_weak)
                    seq += 1
                    flags.append(_flag(
                        seq, FLAG_SOFT, q.id, "exclusive_suspect",
                        f"{q.id} 同时选了疑似排他项 {'、'.join(sorted(hit_w))} 与其它项 "
                        + "、".join(others),
                        "确认该选项是否允许与其它项共存；不允许则为硬冲突",
                        rid, ",".join(sorted(codes))))

    # --- 6：引用题取值越界 ---
    for q in qs:
        for r in q.logic:
            if r.kind != L_PIPE or not r.source:
                continue
            src = spec.by_id().get(r.source)
            if src is None or not ds.q_cols.get(q.id) or not ds.q_cols.get(r.source):
                continue
            src_multi = src.qtype in (T_MULTI, T_RANK)
            for i in range(ds.n):
                if not should_show(ds, i, q):
                    continue
                val = ds.single_code(i, q.id)
                if not val:
                    continue
                pool = selected_codes(ds, i, r.source)
                if val in pool:
                    continue
                seq += 1
                flags.append(_flag(
                    seq, FLAG_HARD, q.id, "pipe_value_out_of_source",
                    f"{q.id} 取值 {val}，但来源题 {r.source} "
                    + ("选中项为 " + "、".join(sorted(pool)) if pool else "无选中项"),
                    "引用题答案必须来自来源题选中项；核实平台引用配置",
                    ds.respondent_id(i), val))

    hard = sum(1 for f in flags if f["level"] == FLAG_HARD)
    return {
        "meta": {
            "stage": "A4",
            "data_file": data_path,
            "respondents": ds.n,
            "spec_questions": len(qs),
            "questions_with_data": sum(1 for q in qs if ds.q_cols.get(q.id)),
            "hard": hard,
            "soft": len(flags) - hard,
            "semantic_note": "语义判断（缺失是否合理、排他项是否真排他）不在代码范围，交团员复核",
        },
        "flags": flags,
    }


def render_report(result: Dict[str, Any], limit: int = 800) -> str:
    """自包含 HTML 报告。样本级 flag 可能上千条，报告只列前 limit 条，全量见 JSON。"""
    m = result["meta"]
    flags = result["flags"]
    by_rule: Dict[str, int] = {}
    for f in flags:
        by_rule[f["rule"]] = by_rule.get(f["rule"], 0) + 1
    summary = "".join(
        f"<tr><td>{r}</td><td>{n}</td></tr>"
        for r, n in sorted(by_rule.items(), key=lambda x: -x[1])
    )
    rows = []
    for f in flags[:limit]:
        rows.append(
            "<tr><td>{id}</td><td><span class='lv {level}'>{level}</span></td>"
            "<td>{respondent}</td><td>{qid}</td><td>{rule}</td>"
            "<td>{evidence}</td><td>{suggestion}</td></tr>".format(**f)
        )
    more = (f"<div class='meta'>仅显示前 {limit} 条，共 {len(flags)} 条；"
            "全量见 flags.json</div>") if len(flags) > limit else ""
    return f"""<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<title>A4 缺失与逻辑一致性</title><style>
body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;margin:32px;color:#1c1c1e;background:#fff}}
h1{{font-size:22px;font-weight:600}}h2{{font-size:16px;margin-top:28px}}
.meta{{color:#6e6e73;font-size:13px;margin-bottom:16px}}
table{{border-collapse:collapse;width:100%;font-size:13px;margin-bottom:16px}}
th,td{{border-bottom:1px solid #e5e5ea;padding:8px 10px;text-align:left;vertical-align:top}}
th{{background:#f2f2f7;font-weight:600}}
.lv{{padding:2px 7px;border-radius:10px;font-size:11px}}
.hard{{background:#ffe5e5;color:#b00020}}.soft{{background:#fff4d6;color:#8a6100}}
</style></head><body>
<h1>A4 缺失与逻辑一致性审核</h1>
<div class="meta">样本 {m['respondents']} ｜ 题目 {m['spec_questions']}（有数据 {m['questions_with_data']}）
｜ 硬冲突 {m['hard']} ｜ 软提醒 {m['soft']}<br>{m['semantic_note']}</div>
<h2>按规则汇总</h2>
<table><thead><tr><th>规则</th><th>条数</th></tr></thead><tbody>{summary or "<tr><td colspan='2'>无</td></tr>"}</tbody></table>
<h2>明细</h2>
{more}
<table><thead><tr><th>ID</th><th>级别</th><th>样本</th><th>题号</th><th>规则</th><th>证据</th><th>建议</th></tr></thead>
<tbody>{''.join(rows) or "<tr><td colspan='7'>无冲突</td></tr>"}</tbody></table>
</body></html>"""
