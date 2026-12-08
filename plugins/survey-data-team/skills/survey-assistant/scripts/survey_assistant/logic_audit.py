"""A3 逻辑审核：spec.json → 逻辑冲突 flag 清单（数值/结构由代码算，语义留 LLM）。

按 A3 的定义，只读 spec，不读原始数据：
  1. 悬空引用：expr / when / pipe.source 引用的题号在 spec 里不存在。
  2. 悬空目标：skip.target 既不是 END，也不在 spec 里。
  3. 自引用：题目要求自己先答完才显示自己。
  4. 编码越界：expr 引用的选项码不在被引用题的选项里。
  5. 前向依赖：显示/跳转条件引用了排序在本题之后的题（正常问卷不应如此）。
  6. 终止后仍有题：S1 这类终止规则之后，全员展示题仍存在——只提示，不判冲突。
  7. 选项级显示：option_code 不在本题选项里。
  8. 反向显示：display 规则满足时隐藏（原文含「不展示/隐藏」）——只提示。

输出统一 flag 结构，供 A6 汇总：
  {id, stage, level, qid, rule, evidence, suggestion, locator}
  无 respondent（A3 是问卷级，不是样本级）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .spec import END, L_DISPLAY, L_PIPE, L_SKIP, Spec
from .platform import describe_rule_cond, expr_atoms


FLAG_HARD = "hard"
FLAG_SOFT = "soft"


def _flag(seq: int, level: str, qid: str, rule: str,
          evidence: str, suggestion: str, locator: str = "") -> Dict[str, str]:
    return {
        "id": f"A3-{level.upper()[:1]}{seq:03d}",
        "stage": "A3",
        "level": level,
        "qid": qid,
        "rule": rule,
        "evidence": evidence,
        "suggestion": suggestion,
        "locator": locator,
    }


def _atoms(r) -> List[tuple]:
    """收集规则里的 (题号, 编码) 引用。expr 与 when 常描述同一条件，必须去重。"""
    out: List[tuple] = []
    if r.expr:
        out.extend(expr_atoms(r.expr))
    if r.when:
        for v in r.when.values or []:
            out.append((r.when.q, v))
        if not r.when.values:
            out.append((r.when.q, ""))
    seen = set()
    uniq = []
    for a in out:
        if a not in seen:
            seen.add(a)
            uniq.append(a)
    return uniq


def audit(spec: Spec) -> Dict[str, Any]:
    """返回 A3 审核结果。"""
    flags: List[Dict[str, str]] = []
    seq = 0

    qs = spec.questions
    by_id = {q.id: q for q in qs}
    by_upper = {q.id.upper(): q for q in qs}
    order = {q.id: q.order for q in qs}
    order_upper = {q.id.upper(): q.order for q in qs}

    def resolve(qid: str):
        return by_id.get(qid) or by_upper.get(qid.upper())

    # --- 1~5：逐规则检查 ---
    for q in qs:
        for r in q.logic:
            loc = r.locator or q.locator
            atoms = _atoms(r)

            for ref_qid, code in atoms:
                target = resolve(ref_qid)
                if target is None:
                    seq += 1
                    flags.append(_flag(
                        seq, FLAG_HARD, q.id, "dangling_reference",
                        f"{describe_rule_cond(r)} 引用了不存在的题号 {ref_qid}",
                        "补题或修改条件；不得自动忽略", loc))
                    continue

                # 自引用：筛选题「本题选X→END」是合法的终止模式，不判冲突
                is_screener_terminal = (
                    r.kind == L_SKIP and r.target == END
                    and target.id == q.id
                )
                if target.id == q.id and not is_screener_terminal:
                    seq += 1
                    flags.append(_flag(
                        seq, FLAG_HARD, q.id, "self_reference",
                        f"{q.id} 的{r.kind}规则条件引用了自己：{describe_rule_cond(r)}",
                        "改为引用前序题；否则问卷无法进入", loc))

                # 编码越界（只对单选/多选/下拉这类有封闭选项的题判）
                if code and target.options and target.qtype in (
                        "single", "multi", "dropdown"):
                    codes = {o.code for o in target.options}
                    if code not in codes:
                        seq += 1
                        flags.append(_flag(
                            seq, FLAG_HARD, q.id, "code_out_of_range",
                            f"条件 {ref_qid}={code}，但 {ref_qid} 只有编码 "
                            + "、".join(sorted(codes)),
                            "核对编程语法与 CODE 表；不按 spec 自动改", loc))

                # 前向依赖
                ref_order = order.get(target.id, order_upper.get(target.id.upper()))
                cur_order = order.get(q.id)
                if ref_order is not None and cur_order is not None and ref_order > cur_order:
                    seq += 1
                    flags.append(_flag(
                        seq, FLAG_SOFT, q.id, "forward_dependency",
                        f"{q.id}(序{cur_order}) 的条件引用了后面的 {target.id}(序{ref_order})",
                        "确认是否为顺序误配；平台逻辑可能允许，需人工看", loc))

            # 悬空目标
            if r.kind == L_SKIP and r.target != END and resolve(r.target) is None:
                seq += 1
                flags.append(_flag(
                    seq, FLAG_HARD, q.id, "dangling_target",
                    f"跳转目标 {r.target} 不存在（原文：{r.raw or describe_rule_cond(r)}）",
                    "补目标题或改为 END", loc))

            # pipe 来源
            if r.kind == L_PIPE and r.source and resolve(r.source) is None:
                seq += 1
                flags.append(_flag(
                    seq, FLAG_HARD, q.id, "dangling_pipe_source",
                    f"{q.id} 引用了不存在的来源题 {r.source}",
                    "补来源题或删除引用", loc))

            # 选项级显示
            if r.option_code and q.options:
                codes = {o.code for o in q.options}
                if r.option_code not in codes:
                    seq += 1
                    flags.append(_flag(
                        seq, FLAG_HARD, q.id, "option_display_out_of_range",
                        f"选项级显示 {q.id}_{r.option_code}，本题编码只有 "
                        + "、".join(sorted(codes)),
                        "核对编程语法与 CODE 表", loc))

            # 反向显示
            if r.kind == L_DISPLAY and any(
                    k in (r.raw or "") for k in ("不展示", "隐藏", "不显示")):
                seq += 1
                flags.append(_flag(
                    seq, FLAG_SOFT, q.id, "negative_display",
                    f"显示规则含否定词：{r.raw}",
                    "确认平台配置的是显示还是隐藏，避免反向", loc))

    # --- 6：终止规则后的全员展示题（结构提示，不判冲突）---
    terminal_qids = [
        q.id for q in qs
        for r in q.logic
        if r.kind == L_SKIP and r.target == END
    ]
    unconditional = [
        q.id for q in qs
        if not any(r.kind == L_DISPLAY for r in q.logic)
        and q.id not in terminal_qids
    ]
    if terminal_qids and unconditional:
        seq += 1
        flags.append(_flag(
            seq, FLAG_SOFT, "、".join(terminal_qids[:5]), "post_terminal_unconditional",
            f"终止题 {terminal_qids} 之外仍有 {len(unconditional)} 题无显示条件："
            + "、".join(unconditional[:15])
            + ("…" if len(unconditional) > 15 else ""),
            "确认这些题是否真的全员展示；若是，需在平台逐条打勾", ""))

    # --- 7：spec 自报 warnings 原样带入（不重复判，只留痕）---
    for w in spec.warnings:
        seq += 1
        flags.append(_flag(
            seq, FLAG_SOFT, "", "spec_warning",
            w, "A1 已标注，人工确认即可", ""))

    hard = sum(1 for f in flags if f["level"] == FLAG_HARD)
    soft = len(flags) - hard
    return {
        "meta": {
            "stage": "A3",
            "spec_questions": len(qs),
            "rules": sum(len(q.logic) for q in qs),
            "hard": hard,
            "soft": soft,
            "semantic_note": "语义自洽（条件是否讲得通）不在代码判断范围，交团员复核",
        },
        "flags": flags,
    }


def render_report(result: Dict[str, Any]) -> str:
    """生成自包含 HTML 报告（无外部资源）。"""
    m = result["meta"]
    rows = []
    for f in result["flags"]:
        rows.append(
            "<tr><td>{id}</td><td><span class='lv {level}'>{level}</span></td>"
            "<td>{qid}</td><td>{rule}</td><td>{evidence}</td>"
            "<td>{suggestion}</td><td>{locator}</td></tr>".format(**f)
        )
    return f"""<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<title>A3 逻辑审核</title><style>
body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;margin:32px;color:#1c1c1e;background:#fff}}
h1{{font-size:22px;font-weight:600}}.meta{{color:#6e6e73;font-size:13px;margin-bottom:20px}}
table{{border-collapse:collapse;width:100%;font-size:13px}}
th,td{{border-bottom:1px solid #e5e5ea;padding:9px 10px;text-align:left;vertical-align:top}}
th{{background:#f2f2f7;font-weight:600}}
.lv{{padding:2px 7px;border-radius:10px;font-size:11px}}
.hard{{background:#ffe5e5;color:#b00020}}.soft{{background:#fff4d6;color:#8a6100}}
</style></head><body>
<h1>A3 逻辑审核报告</h1>
<div class="meta">题目 {m['spec_questions']} ｜ 规则 {m['rules']} ｜ 硬冲突 {m['hard']} ｜ 软提醒 {m['soft']}<br>
{m['semantic_note']}</div>
<table><thead><tr><th>ID</th><th>级别</th><th>题号</th><th>规则</th><th>证据</th><th>建议</th><th>位置</th></tr></thead>
<tbody>{''.join(rows) or "<tr><td colspan='7'>无冲突</td></tr>"}</tbody></table>
</body></html>"""
