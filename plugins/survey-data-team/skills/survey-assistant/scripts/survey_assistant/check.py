"""一次体检：把 A3+A4+A5+A6 串成一条命令，只产出一份用户看得懂的报告。

**为什么要有这个模块**

原来的流程是 A3 → A4 → A5 → A6 四条命令、四份报告，用户要读四份技术文档
才能知道"我的数据有什么问题"。问题在于：
  - 每份报告按「阶段」组织，但用户脑子里的问题是「我的数据哪里不对」；
  - 报告直接印内部规则码（`missing_when_shown`），用户看不懂；
  - A4 的样本级 flag 可能上千条，全列出来没人看得完。

这个模块把四步压成一步，报告改成按「问题类型」组织、用白话说话、
并且给出可以直接照做的样本清单。

**不改的东西**：A3/A4/A5/A6 各自的分析逻辑一个字没动，只是编排和呈现变了。
`decision.status` 仍恒为 `pending`——代码永不判定剔除，这条铁律不破。
"""

from __future__ import annotations

import html
import json
from collections import defaultdict
from typing import Any, Dict, List, Optional

from . import logic_audit as A3
from . import missing_audit as A4
from . import plain
from . import summarize as A6
from . import text_audit as A5

# 报告里每类问题最多列多少条明细。超出部分提示「还有 N 条，见 JSON」。
DETAIL_LIMIT = 200


def preflight(spec_path: str, map_path: str, data_path: str) -> List[Dict[str, str]]:
    """跑分析之前先确认「数据真的读对了」。

    没有这道检查时，数据文件和 map 不匹配（比如双行表头、列数对不上）
    会静默产出几百条误报，用户看到「全部样本建议剔除」却不知道为什么。
    与其让他猜，不如先说清楚。

    返回问题列表；为空表示可以继续。
    """
    from .dataio import Dataset
    from .spec import Spec

    issues: List[Dict[str, str]] = []
    try:
        spec = Spec.load(spec_path)
        with open(map_path, "r", encoding="utf-8") as f:
            map_data = json.load(f)
    except Exception as e:  # noqa: BLE001
        return [{
            "level": "fatal",
            "title": "spec 或 map 文件读不出来",
            "detail": f"{type(e).__name__}: {e}",
            "action": "确认路径正确，且 spec.json / map.json 是 A1/A2 的产物。",
        }]

    try:
        ds = Dataset(data_path, map_data, spec)
    except Exception as e:  # noqa: BLE001
        return [{
            "level": "fatal",
            "title": "数据文件读不出来",
            "detail": f"{type(e).__name__}: {e}",
            "action": "确认文件格式是 xlsx/xls/csv，且未被占用。",
        }]

    n_cols_map = len(map_data.get("columns", []))
    n_cols_data = len(ds.header)
    if n_cols_map and n_cols_data and abs(n_cols_map - n_cols_data) > max(
            3, n_cols_map * 0.2):
        issues.append({
            "level": "fatal",
            "title": "数据文件的列数和 map 对不上",
            "detail": (f"map 记录了 {n_cols_map} 列，数据文件实际 {n_cols_data} 列。"
                       "这不是同一份数据，强行分析只会得到满屏误报。"),
            "action": ("确认这份数据就是 A2 对齐时用的那份；"
                       "若换了数据文件，需要重跑 A2（align）生成新的 map.json。"),
        })

    # 样本编号列如果出现「序号」「ID」这类表头词，说明表头行被当成了样本
    header_words = {"序号", "id", "编号", "答题id", "样本编号", "提交答卷时间"}
    for i in range(min(3, ds.n)):
        rid = str(ds.respondent_id(i)).strip().lower()
        if rid in header_words:
            issues.append({
                "level": "fatal",
                "title": "数据文件的表头不止一行",
                "detail": (f"第 {i + 1} 行的样本编号是「{rid}」，这是表头文字，"
                           "说明数据被当成样本读进来了。"),
                "action": ("常见于平台导出的双行表头（第 1 行题号、第 2 行题干）。"
                           "请删掉多余的表头行，或让 A2 重新对齐这份文件。"),
            })
            break

    return issues


def run_check(spec_path: str, map_path: str, data_path: str,
              text_data_path: str = "",
              soft_escalate: int = A6.SOFT_ESCALATE) -> Dict[str, Any]:
    """跑完 A3+A4+A5，合并成一份结果。不落盘中间 flag 文件。"""
    from .spec import Spec
    from .dataio import Dataset  # noqa: F401  （A4/A5 内部会用到）

    blockers = preflight(spec_path, map_path, data_path)
    if blockers:
        return {
            "meta": {
                "blocked": True,
                "blockers": blockers,
                "spec": spec_path,
                "map": map_path,
                "data": data_path,
                "respondents": 0,
                "spec_questions": 0,
                "questions_with_data": 0,
                "logic_rules": 0,
                "flags_total": 0,
                "hard": 0,
                "soft": 0,
                "stages": {},
                "note": "数据未能正确读取，已中止分析。",
            },
            "flags": [],
            "summary": {
                "reject_candidates": [], "review_high": [], "review": [],
                "respondents": [], "rule_stats": {},
                "decision": {"status": "pending", "reject": [], "keep": [], "note": ""},
            },
        }

    spec = Spec.load(spec_path)
    with open(map_path, "r", encoding="utf-8") as f:
        map_data = json.load(f)

    a3 = A3.audit(spec)
    a4 = A4.audit(spec, map_data, data_path)
    a5 = A5.audit(spec, map_data, data_path, text_data_path or None)

    flags: List[Dict[str, Any]] = []
    flags.extend(a3.get("flags", []))
    flags.extend(a4.get("flags", []))
    flags.extend(a5.get("flags", []))

    summary = A6.summarize_inline(flags, soft_escalate=soft_escalate)

    return {
        "meta": {
            "spec": spec_path,
            "map": map_path,
            "data": data_path,
            "text_data": text_data_path or None,
            "respondents": a4.get("meta", {}).get("respondents", 0),
            "spec_questions": a3.get("meta", {}).get("spec_questions", 0),
            "questions_with_data": a4.get("meta", {}).get("questions_with_data", 0),
            "logic_rules": a3.get("meta", {}).get("rules", 0),
            "flags_total": len(flags),
            "hard": sum(1 for f in flags if f.get("level") == "hard"),
            "soft": sum(1 for f in flags if f.get("level") == "soft"),
            "stages": {
                "A3": len(a3.get("flags", [])),
                "A4": len(a4.get("flags", [])),
                "A5": len(a5.get("flags", [])),
            },
            "soft_escalate": soft_escalate,
            "note": "代码不判定剔除。decision.status 恒为 pending，"
                    "须由用户改成 confirmed 并填写 reject 列表，A7 才会排除样本。",
        },
        "flags": flags,
        "summary": summary,
    }


# --------------------------------------------------------------------------
# 报告
# --------------------------------------------------------------------------

def _esc(s: Any) -> str:
    return html.escape(str(s), quote=True)


def _group_by_category(flags: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for f in flags:
        out[plain.category_of(f.get("rule", ""))].append(f)
    return out


def _group_by_rule(flags: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for f in flags:
        out[f.get("rule", "")].append(f)
    return out


def _humanize_evidence(ev: str, labels: Dict[str, str]) -> str:
    """把证据里的内部列名换成用户能懂的表述。

    A5 的证据写的是「S2c_other 内容无实质意义」，用户不知道 S2c_other 是什么。
    这里只做展示层替换，不改 A5 的原始 flag（JSON 里保留原样，便于追溯）。
    """
    import re
    out = ev
    for col, human in labels.items():
        if col and col in out:
            out = out.replace(col, human)
    # 兜底：形如 XXX_other 的列名统一说成「该题的开放题」
    out = re.sub(r"\b([A-Za-z]+\d+[a-z]*_other)\b", "该题的开放题", out)
    return out


def _build_col_labels(map_data: Dict[str, Any], spec_questions: Dict[str, str]) -> Dict[str, str]:
    """列名 → 白话。优先用题干，题干太长就截断。"""
    labels: Dict[str, str] = {}
    for c in map_data.get("columns", []):
        col = str(c.get("col", "")).strip()
        qid = str(c.get("q", "")).strip()
        if not col or not qid:
            continue
        text = spec_questions.get(qid, "")
        if c.get("kind") in ("other_text", "open"):
            labels[col] = f"{qid} 的开放题"
        elif text:
            short = text if len(text) <= 18 else text[:18] + "…"
            labels[col] = f"{qid}「{short}」"
        else:
            labels[col] = qid
    return labels


def _build_option_labels(spec) -> Dict[str, Dict[str, str]]:
    """题号 → {选项编码: 选项文字}。用于把「选了 10 和 6」变成「选了 A 和 B」。"""
    out: Dict[str, Dict[str, str]] = {}
    for q in spec.questions:
        m: Dict[str, str] = {}
        for o in q.options:
            lab = str(o.label).strip()
            m[str(o.code)] = lab if len(lab) <= 24 else lab[:24] + "…"
        if m:
            out[q.id] = m
    return out


def _decode_options(ev: str, qid: str, opt_labels: Dict[str, Dict[str, str]]) -> str:
    """把证据里的选项编码换成选项文字。

    「同时选了疑似排他项 10 与其它项 6」→ 「同时选了「都不记得」与其它项「偶尔」」
    编码只是数据库里的数字，用户看报告是想知道「他到底选了什么」。
    """
    import re
    m = opt_labels.get(qid)
    if not m:
        return ev

    def sub(match: "re.Match") -> str:
        code = match.group(1)
        lab = m.get(code)
        return f"「{lab}」" if lab else match.group(0)

    # 只替换紧跟在「排他项 / 其它项 / 选项 / 选了」后面的裸编码
    return re.sub(
        r"(?:排他项|其它项|选项|选了|选了选项)\s*([0-9]{1,3})",
        lambda mo: mo.group(0)[:mo.start(1) - mo.start(0)] + sub(mo),
        ev,
    )


def render_report(result: Dict[str, Any], detail_limit: int = DETAIL_LIMIT,
                  col_labels: Optional[Dict[str, str]] = None,
                  opt_labels: Optional[Dict[str, Dict[str, str]]] = None) -> str:
    """一份自包含 HTML 报告。设计目标是「不懂技术的人也能照着处理」。"""
    m = result["meta"]
    summary = result["summary"]
    flags = result["flags"]

    # ---- 数据没读对：直接说清楚，不给任何统计数字 ----
    if m.get("blocked"):
        rows = "".join(
            f"""<div class="rule">
  <div class="rtitle">{_esc(b['title'])}</div>
  <div class="rrow"><span class="k">具体情况</span><span>{_esc(b['detail'])}</span></div>
  <div class="rrow"><span class="k">怎么解决</span><span>{_esc(b['action'])}</span></div>
</div>""" for b in m.get("blockers", []))
        return f"""<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>数据体检报告 - 未能开始</title><style>
body{{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
margin:0;padding:40px 24px;background:#f2f2f7;color:#1c1c1e;line-height:1.6}}
.wrap{{max-width:920px;margin:0 auto}}
h1{{font-size:26px;font-weight:600;margin:0 0 6px}}
.verdict{{padding:16px 20px;border-radius:14px;font-size:16px;margin:20px 0;
background:#fdecea;color:#a31515}}
section.cat{{background:#fff;border-radius:18px;padding:24px;margin-bottom:18px}}
.rtitle{{font-size:16px;font-weight:600;margin-bottom:8px}}
.rule{{border-top:1px solid #f2f2f7;padding:16px 0}}
.rule:first-of-type{{border-top:none;padding-top:4px}}
.rrow{{display:flex;gap:12px;font-size:14px;margin:6px 0}}
.rrow .k{{flex:0 0 84px;color:#6e6e73}}
</style></head><body><div class="wrap">
<h1>数据体检没能开始</h1>
<div class="verdict">数据文件没有正确读取，所以没有做任何分析。
下面是可以直接照做的解决办法。</div>
<section class="cat">{rows}</section>
</div></body></html>"""

    hard = m["hard"]
    soft = m["soft"]
    n_resp = m["respondents"]
    reject = summary.get("reject_candidates", [])
    review_high = summary.get("review_high", [])
    review = summary.get("review", [])
    clean = n_resp - len(reject) - len(review_high) - len(review)

    by_cat = _group_by_category(flags)

    # ---- 顶部结论 ----
    if hard == 0 and soft == 0:
        verdict_cls, verdict = "ok", "没发现任何问题，这批数据可以正常使用。"
    elif hard == 0:
        verdict_cls = "warn"
        verdict = (f"没有硬性问题。有 {soft} 处可疑之处，"
                   f"涉及 {len(review_high) + len(review)} 个样本，建议你看一眼再决定。")
    else:
        verdict_cls = "bad"
        verdict = (f"发现 {hard} 处必须处理的问题，"
                   f"涉及 {len(reject)} 个样本。这些样本的作答自相矛盾，建议剔除。")

    cards = f"""
<div class="cards">
  <div class="card"><div class="num">{n_resp}</div><div class="lab">总样本数</div></div>
  <div class="card bad"><div class="num">{len(reject)}</div><div class="lab">建议剔除</div></div>
  <div class="card warn"><div class="num">{len(review_high) + len(review)}</div><div class="lab">建议复核</div></div>
  <div class="card ok"><div class="num">{clean}</div><div class="lab">没问题</div></div>
</div>"""

    # ---- 问题分类区块 ----
    blocks: List[str] = []
    for cat in plain.CATEGORIES:
        cat_flags = by_cat.get(cat["key"], [])
        if not cat_flags:
            continue
        by_rule = _group_by_rule(cat_flags)
        cat_hard = sum(1 for f in cat_flags if f.get("level") == "hard")

        rule_blocks: List[str] = []
        for rule, items in sorted(by_rule.items(),
                                  key=lambda kv: (-sum(1 for x in kv[1]
                                                       if x.get("level") == "hard"),
                                                  -len(kv[1]))):
            p = plain.plain_of(rule)
            lv = plain.level_plain(items[0].get("level", "soft"))
            n_hard = sum(1 for x in items if x.get("level") == "hard")
            n_soft = len(items) - n_hard
            resps = {str(x.get("respondent", "")).strip() for x in items
                     if str(x.get("respondent", "")).strip()}
            scope = (f"{len(resps)} 个样本" if resps else "整份问卷")

            tags = []
            if n_hard:
                tags.append(f"<span class='tag bad'>必须处理 {n_hard}</span>")
            if n_soft:
                tags.append(f"<span class='tag warn'>建议看一眼 {n_soft}</span>")

            # 明细：样本级才列，样本号可复制
            detail_rows = []
            for x in items[:detail_limit]:
                rid = str(x.get("respondent", "")).strip()
                qid = str(x.get("qid", "")).strip()
                ev = str(x.get("evidence", "")).strip()
                if col_labels:
                    ev = _humanize_evidence(ev, col_labels)
                if opt_labels:
                    ev = _decode_options(ev, str(x.get("qid", "")).strip(), opt_labels)
                detail_rows.append(
                    f"<tr><td class='mono'>{_esc(rid or '—')}</td>"
                    f"<td class='mono'>{_esc(qid or '—')}</td>"
                    f"<td>{_esc(ev)}</td></tr>")
            more = ""
            if len(items) > detail_limit:
                more = (f"<div class='more'>这类问题共 {len(items)} 条，"
                        f"上面只列了前 {detail_limit} 条；"
                        f"完整清单见同目录的 .json 文件。</div>")
            detail = ""
            if detail_rows:
                detail = f"""
<details><summary>展开看具体是哪 {len(items)} 条</summary>
<table><thead><tr><th style="width:150px">样本编号</th>
<th style="width:90px">题号</th><th>具体情况</th></tr></thead>
<tbody>{''.join(detail_rows)}</tbody></table>{more}</details>"""

            rule_blocks.append(f"""
<div class="rule">
  <div class="rhead">
    <div class="rtitle">{_esc(p['title'])}</div>
    <div class="rtags">{''.join(tags)}</div>
  </div>
  <div class="rmeta">影响范围：{_esc(scope)}</div>
  <div class="rrow"><span class="k">这是什么</span><span>{_esc(p['what'])}</span></div>
  <div class="rrow"><span class="k">你该做什么</span><span>{_esc(p['action'])}</span></div>
  {detail}
</div>""")

        blocks.append(f"""
<section class="cat">
  <h2>{_esc(cat['title'])}</h2>
  <div class="cdesc">{_esc(cat['desc'])}</div>
  {''.join(rule_blocks)}
</section>""")

    if not blocks:
        blocks.append("<section class='cat'><div class='cdesc'>"
                      "所有检查项都通过了，没有需要你处理的问题。</div></section>")

    # ---- 剔除名单（可直接照做） ----
    reject_html = ""
    if reject:
        items = "".join(f"<span class='rid'>{_esc(r)}</span>" for r in reject[:300])
        more = (f"<div class='more'>共 {len(reject)} 个，上面列了前 300 个；"
                f"完整名单见 .json 文件的 reject_candidates 字段。</div>"
                if len(reject) > 300 else "")
        reject_html = f"""
<section class="cat">
  <h2>建议剔除的样本（{len(reject)} 个）</h2>
  <div class="cdesc">这些样本至少有一处「必须处理」的问题，作答自相矛盾。
  下面是样本编号，你可以直接拿去过滤数据。</div>
  <div class="rids">{items}</div>{more}
  <div class="note">⚠️ 工具不会替你剔除。是否剔除由你决定——
  确认后把 .json 里 decision.status 改成 confirmed，并把你认可的编号填进 decision.reject。</div>
</section>"""

    review_html = ""
    rv = review_high + review
    if rv:
        items = "".join(f"<span class='rid soft'>{_esc(r)}</span>" for r in rv[:300])
        more = (f"<div class='more'>共 {len(rv)} 个，上面列了前 300 个。</div>"
                if len(rv) > 300 else "")
        review_html = f"""
<section class="cat">
  <h2>建议复核的样本（{len(rv)} 个）</h2>
  <div class="cdesc">这些样本有可疑之处但没有硬性问题，需要你判断是真问题还是正常情况。</div>
  <div class="rids">{items}</div>{more}
</section>"""

    return f"""<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>数据体检报告</title><style>
*{{box-sizing:border-box}}
body{{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
margin:0;padding:40px 24px;background:#f2f2f7;color:#1c1c1e;line-height:1.6}}
.wrap{{max-width:920px;margin:0 auto}}
h1{{font-size:26px;font-weight:600;margin:0 0 6px}}
.sub{{color:#6e6e73;font-size:14px;margin-bottom:24px}}
.verdict{{padding:16px 20px;border-radius:14px;font-size:16px;margin-bottom:20px}}
.verdict.ok{{background:#e8f5e9;color:#1b5e20}}
.verdict.warn{{background:#fff8e1;color:#7a5c00}}
.verdict.bad{{background:#fdecea;color:#a31515}}
.cards{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:32px}}
.card{{background:#fff;border-radius:16px;padding:18px;text-align:center}}
.card .num{{font-size:30px;font-weight:600}}
.card .lab{{font-size:13px;color:#6e6e73;margin-top:2px}}
.card.bad .num{{color:#d93025}}.card.warn .num{{color:#e37400}}.card.ok .num{{color:#1e8e3e}}
section.cat{{background:#fff;border-radius:18px;padding:24px;margin-bottom:18px}}
section.cat h2{{font-size:19px;margin:0 0 6px}}
.cdesc{{color:#6e6e73;font-size:14px;margin-bottom:16px}}
.rule{{border-top:1px solid #f2f2f7;padding:16px 0}}
.rule:first-of-type{{border-top:none;padding-top:4px}}
.rhead{{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:6px}}
.rtitle{{font-size:16px;font-weight:600}}
.rtags{{display:flex;gap:6px;flex-shrink:0}}
.tag{{font-size:12px;padding:3px 10px;border-radius:20px;white-space:nowrap}}
.tag.bad{{background:#fdecea;color:#a31515}}.tag.warn{{background:#fff8e1;color:#7a5c00}}
.rmeta{{font-size:13px;color:#6e6e73;margin-bottom:10px}}
.rrow{{display:flex;gap:12px;font-size:14px;margin:6px 0}}
.rrow .k{{flex:0 0 84px;color:#6e6e73}}
details{{margin-top:12px}}
summary{{cursor:pointer;font-size:13px;color:#0b57d0;user-select:none}}
table{{width:100%;border-collapse:collapse;margin-top:10px;font-size:13px}}
th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid #f2f2f7;vertical-align:top}}
th{{background:#f2f2f7;font-weight:600}}
.mono{{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px}}
.more{{font-size:13px;color:#6e6e73;margin-top:8px}}
.rids{{display:flex;flex-wrap:wrap;gap:6px;margin:12px 0}}
.rid{{font-family:ui-monospace,Menlo,monospace;font-size:12px;background:#fdecea;
color:#a31515;padding:4px 10px;border-radius:8px}}
.rid.soft{{background:#fff8e1;color:#7a5c00}}
.note{{font-size:13px;color:#6e6e73;background:#f2f2f7;padding:12px 14px;border-radius:10px;margin-top:12px}}
footer{{color:#8e8e93;font-size:12px;text-align:center;margin:28px 0 8px}}
</style></head><body><div class="wrap">
<h1>数据体检报告</h1>
<div class="sub">样本 {n_resp} 份 ｜ 题目 {m['spec_questions']} 道（其中 {m['questions_with_data']} 道有数据）
｜ 逻辑规则 {m['logic_rules']} 条 ｜ 共检查 {m['flags_total']} 处</div>
<div class="verdict {verdict_cls}">{_esc(verdict)}</div>
{cards}
{reject_html}
{review_html}
{''.join(blocks)}
<footer>问题按类型组织，同一个问题在多处出现只算一次 ·
「必须处理」= 逻辑上自相矛盾，建议剔除；「建议看一眼」= 可疑但需你判断</footer>
</div></body></html>"""
