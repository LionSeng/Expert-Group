"""A6 汇总分级：把 A3/A4/A5 的 flag 合并成「样本级分层 + 剔除名单候选」。

A6 是出表前的数据准入闸门，归属主理人（齐贯之）。本模块只做**可计算的聚合**，
不做裁决：

  1. 合并多份 flag 清单，统一成一份（A3 问卷级 / A4 / A5 样本级）。
  2. 按 respondent 聚合：命中数、命中级别、命中规则种类、涉及题号。
  3. 分层：
       hard ≥ 1                → reject_candidate（建议剔除）
       soft ≥ SOFT_ESCALATE    → review_high（多条软提醒叠加，重点复核）
       soft 1..SOFT_ESCALATE-1 → review（建议复核）
       无 flag                 → clean
  4. 产出剔除名单候选 + 人工裁决区。

**铁律：代码不判定剔除。** `decision.status` 恒为 "pending"，
只有用户把它改成 "confirmed" 并填好 reject 列表，A7 才会排除样本。
软提醒叠加只升级为「重点复核」，不自动升级为剔除。

输出结构（A7 消费 decision）：
  {
    meta: {...},
    questionnaire_flags: [...],      # A3 问卷级，不影响样本去留
    respondents: [                   # 有 flag 的样本，按风险降序
      {respondent, hard, soft, rules:{}, qids:[], stages:{}, level, reasons:[]}
    ],
    reject_candidates: [respondent...],
    review_high:      [respondent...],
    review:           [respondent...],
    decision: {status: "pending", reject: [], keep: [], note: ""}
  }
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

FLAG_HARD = "hard"
FLAG_SOFT = "soft"

# 多条软提醒叠加的升级阈值。达到即标「重点复核」，但仍不自动剔除。
SOFT_ESCALATE = 3

LEVEL_REJECT = "reject_candidate"
LEVEL_REVIEW_HIGH = "review_high"
LEVEL_REVIEW = "review"
LEVEL_CLEAN = "clean"

# 同一样本同一题同一规则只计一次，避免重复 flag 虚增命中数
_DEDUPE_KEYS = ("respondent", "stage", "rule", "qid")


def load_flags(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        d = json.load(f)
    if not isinstance(d, dict) or "flags" not in d:
        raise RuntimeError(f"{path}：不是 flag 清单（缺 flags 字段）")
    return d


def _dedupe(flags: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """按 (respondent, stage, rule, qid) 去重样本级 flag。

    问卷级 flag（无 respondent）**不去重**：A3 的多条 spec_warning 规则与 qid 都相同，
    只有 evidence 不同，按上面的键去重会把不同的问题合并掉。
    """
    seen = set()
    out: List[Dict[str, Any]] = []
    dropped = 0
    for f in flags:
        if not str(f.get("respondent", "")).strip():
            out.append(f)
            continue
        key = tuple(str(f.get(k, "")) for k in _DEDUPE_KEYS)
        if key in seen:
            dropped += 1
            continue
        seen.add(key)
        out.append(f)
    return out, dropped


def summarize(flag_files: List[str],
              soft_escalate: int = SOFT_ESCALATE) -> Dict[str, Any]:
    """合并多份 flag 清单文件并分层。flag_files 顺序不限，stage 以 flag 自身为准。"""
    raw: List[Dict[str, Any]] = []
    sources: List[Dict[str, Any]] = []
    for p in flag_files:
        d = load_flags(p)
        fl = d.get("flags", [])
        raw.extend(fl)
        sources.append({
            "file": p,
            "stage": d.get("meta", {}).get("stage", ""),
            "flags": len(fl),
            "hard": sum(1 for f in fl if f.get("level") == FLAG_HARD),
            "soft": sum(1 for f in fl if f.get("level") == FLAG_SOFT),
        })
    return summarize_inline(raw, soft_escalate=soft_escalate, sources=sources)


def summarize_inline(raw: List[Dict[str, Any]],
                     soft_escalate: int = SOFT_ESCALATE,
                     sources: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """分层的唯一实现：直接吃内存里的 flag 列表。

    `summarize`（读文件）与 `check`（一次体检，不落盘中间文件）都走这里，
    避免两份分层逻辑各改各的。
    """
    sources = sources or []

    flags, dropped = _dedupe(raw)

    # A3 是问卷级：没有 respondent，不参与样本去留
    questionnaire_flags = [f for f in flags if not str(f.get("respondent", "")).strip()]
    sample_flags = [f for f in flags if str(f.get("respondent", "")).strip()]

    by_resp: Dict[str, Dict[str, Any]] = {}
    for f in sample_flags:
        rid = str(f.get("respondent")).strip()
        rec = by_resp.setdefault(rid, {
            "respondent": rid,
            "hard": 0,
            "soft": 0,
            "rules": {},
            "qids": [],
            "stages": {},
            "flag_ids": [],
            "reasons": [],
        })
        level = f.get("level", FLAG_SOFT)
        if level == FLAG_HARD:
            rec["hard"] += 1
        else:
            rec["soft"] += 1
        rule = f.get("rule", "")
        rec["rules"][rule] = rec["rules"].get(rule, 0) + 1
        stage = f.get("stage", "")
        rec["stages"][stage] = rec["stages"].get(stage, 0) + 1
        qid = f.get("qid", "")
        if qid and qid not in rec["qids"]:
            rec["qids"].append(qid)
        rec["flag_ids"].append(f.get("id", ""))
        ev = str(f.get("evidence", "")).strip()
        if ev:
            rec["reasons"].append(f"[{stage}/{level}] {qid} {rule}：{ev}")

    respondents: List[Dict[str, Any]] = []
    for rid, rec in by_resp.items():
        if rec["hard"] >= 1:
            level = LEVEL_REJECT
        elif rec["soft"] >= soft_escalate:
            level = LEVEL_REVIEW_HIGH
        else:
            level = LEVEL_REVIEW
        rec["level"] = level
        respondents.append(rec)

    # 排序：硬冲突多的在前，其次软提醒多的，其次样本号
    respondents.sort(key=lambda r: (-r["hard"], -r["soft"], r["respondent"]))

    reject_candidates = [r["respondent"] for r in respondents if r["level"] == LEVEL_REJECT]
    review_high = [r["respondent"] for r in respondents if r["level"] == LEVEL_REVIEW_HIGH]
    review = [r["respondent"] for r in respondents if r["level"] == LEVEL_REVIEW]

    rule_stats: Dict[str, Dict[str, int]] = {}
    for f in sample_flags:
        rule = f.get("rule", "")
        st = rule_stats.setdefault(rule, {"hard": 0, "soft": 0, "respondents": 0})
        if f.get("level") == FLAG_HARD:
            st["hard"] += 1
        else:
            st["soft"] += 1
    for rule, st in rule_stats.items():
        st["respondents"] = len({
            str(f.get("respondent")).strip() for f in sample_flags
            if f.get("rule") == rule
        })

    return {
        "meta": {
            "stage": "A6",
            "sources": sources,
            "flags_in": len(raw),
            "flags_deduped": len(flags),
            "duplicates_dropped": dropped,
            "questionnaire_flags": len(questionnaire_flags),
            "sample_flags": len(sample_flags),
            "respondents_flagged": len(respondents),
            "reject_candidates": len(reject_candidates),
            "review_high": len(review_high),
            "review": len(review),
            "soft_escalate": soft_escalate,
            "note": "代码不判定剔除。decision.status 须由用户改为 confirmed 并填写 reject 列表，"
                    "A7 才会排除样本。软提醒叠加只升级为重点复核，不自动剔除。",
        },
        "questionnaire_flags": questionnaire_flags,
        "rule_stats": rule_stats,
        "respondents": respondents,
        "reject_candidates": reject_candidates,
        "review_high": review_high,
        "review": review,
        "decision": {
            "status": "pending",
            "reject": [],
            "keep": [],
            "note": "",
        },
    }


def confirmed_rejects(summary: Dict[str, Any]) -> List[str]:
    """A7 用：只有用户确认过的剔除名单才生效。"""
    d = summary.get("decision", {}) or {}
    if str(d.get("status", "")).strip().lower() != "confirmed":
        return []
    return [str(x).strip() for x in (d.get("reject") or []) if str(x).strip()]


def render_report(result: Dict[str, Any], limit: int = 300) -> str:
    """自包含 HTML 报告。"""
    m = result["meta"]

    def esc(s: Any) -> str:
        return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

    src_rows = "".join(
        f"<tr><td>{esc(s['stage'])}</td><td>{esc(s['file'])}</td>"
        f"<td>{s['flags']}</td><td>{s['hard']}</td><td>{s['soft']}</td></tr>"
        for s in m["sources"]
    )
    rule_rows = "".join(
        f"<tr><td>{esc(r)}</td><td>{v['hard']}</td><td>{v['soft']}</td>"
        f"<td>{v['respondents']}</td></tr>"
        for r, v in sorted(result.get("rule_stats", {}).items(),
                           key=lambda x: -(x[1]["hard"] + x[1]["soft"]))
    )
    resp_rows = []
    for r in result["respondents"][:limit]:
        cls = {"reject_candidate": "hard", "review_high": "soft", "review": "soft"}.get(
            r["level"], "soft")
        reasons = "<br>".join(esc(x) for x in r["reasons"][:6])
        if len(r["reasons"]) > 6:
            reasons += f"<br>…共 {len(r['reasons'])} 条"
        resp_rows.append(
            f"<tr><td>{esc(r['respondent'])}</td>"
            f"<td><span class='lv {cls}'>{esc(r['level'])}</span></td>"
            f"<td>{r['hard']}</td><td>{r['soft']}</td>"
            f"<td>{esc('、'.join(r['qids']))}</td>"
            f"<td>{esc('、'.join(f'{k}×{v}' for k, v in r['rules'].items()))}</td>"
            f"<td>{reasons}</td></tr>"
        )
    more = (f"<div class='meta'>仅显示前 {limit} 个样本，共 "
            f"{len(result['respondents'])} 个；全量见 summary.json</div>"
            if len(result["respondents"]) > limit else "")

    q_rows = "".join(
        f"<tr><td>{esc(f.get('id'))}</td><td><span class='lv {f.get('level')}'>"
        f"{esc(f.get('level'))}</span></td><td>{esc(f.get('qid'))}</td>"
        f"<td>{esc(f.get('rule'))}</td><td>{esc(f.get('evidence'))}</td>"
        f"<td>{esc(f.get('suggestion'))}</td></tr>"
        for f in result["questionnaire_flags"]
    )

    return f"""<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<title>A6 汇总分级</title><style>
body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;margin:32px;color:#1c1c1e;background:#fff}}
h1{{font-size:22px;font-weight:600}}h2{{font-size:16px;margin-top:28px}}
.meta{{color:#6e6e73;font-size:13px;margin-bottom:16px}}
.gate{{background:#fff4d6;border:1px solid #ffd60a;border-radius:10px;padding:12px 14px;margin:16px 0;font-size:13px}}
table{{border-collapse:collapse;width:100%;font-size:13px;margin-bottom:16px}}
th,td{{border-bottom:1px solid #e5e5ea;padding:8px 10px;text-align:left;vertical-align:top}}
th{{background:#f2f2f7;font-weight:600}}
.lv{{padding:2px 7px;border-radius:10px;font-size:11px}}
.hard{{background:#ffe5e5;color:#b00020}}.soft{{background:#fff4d6;color:#8a6100}}
</style></head><body>
<h1>A6 汇总分级</h1>
<div class="meta">输入 flag {m['flags_in']} 条 → 去重后 {m['flags_deduped']} 条
（重复 {m['duplicates_dropped']} 条）｜ 问卷级 {m['questionnaire_flags']} 条 ｜
样本级 {m['sample_flags']} 条 ｜ 涉及样本 {m['respondents_flagged']} 个</div>
<div class="gate"><b>人工闸门：剔除名单未确认。</b>
建议剔除候选 {m['reject_candidates']} 个、重点复核 {m['review_high']} 个、
一般复核 {m['review']} 个。代码不判定剔除——需把 summary.json 里
<code>decision.status</code> 改为 <code>confirmed</code> 并填写 <code>reject</code> 列表，
A7 才会排除这些样本。软提醒叠加（≥{m['soft_escalate']} 条）只升级为重点复核，不自动剔除。</div>
<h2>输入来源</h2>
<table><thead><tr><th>阶段</th><th>文件</th><th>flag</th><th>硬</th><th>软</th></tr></thead>
<tbody>{src_rows}</tbody></table>
<h2>按规则汇总（样本级）</h2>
<table><thead><tr><th>规则</th><th>硬</th><th>软</th><th>涉及样本</th></tr></thead>
<tbody>{rule_rows or "<tr><td colspan='4'>无</td></tr>"}</tbody></table>
<h2>问卷级问题（A3，不影响样本去留）</h2>
<table><thead><tr><th>ID</th><th>级别</th><th>题号</th><th>规则</th><th>证据</th><th>建议</th></tr></thead>
<tbody>{q_rows or "<tr><td colspan='6'>无</td></tr>"}</tbody></table>
<h2>样本明细</h2>
{more}
<table><thead><tr><th>样本</th><th>分层</th><th>硬</th><th>软</th><th>涉及题</th>
<th>命中规则</th><th>证据</th></tr></thead>
<tbody>{''.join(resp_rows) or "<tr><td colspan='7'>无</td></tr>"}</tbody></table>
</body></html>"""
