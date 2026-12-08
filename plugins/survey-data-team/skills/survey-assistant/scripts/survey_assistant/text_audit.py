"""A5 文本与行为质检：spec + map + 数据 → 样本级 flag 清单。

分两类：

【文本类】需要开放文本列（本问卷的 other 列全空，会自动跳过）
  1. 文本高度重复      hard  相似度 > 阈值（默认 0.9），跨样本
  2. 文本极短          soft  有效字符 < 2
  3. 无意义文本        hard  纯符号/纯数字/单字符重复
  4. 选了其他却无文本  hard  other 选项被选中但 other 列空
  5. 未选其他却有文本  soft  other 列有值但 other 选项未选

【行为类】不依赖文本，任何问卷都能跑
  6. 答题时长过短      hard  低于「题数 × 最小秒数」下限
  7. 选项多但时长短    soft  选中项数多而时长显著低于同量级样本
  8. 直线作答          hard  多选题/量表题答案完全同一模式且时长偏短
  9. 数字版与文字版不一致 hard  同一 respondent 同一列取值对不上

所有数值（相似度、时长、分布）由代码算，LLM 不参与计算。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .dataio import Dataset, is_blank, norm_code, parse_duration_seconds
from .spec import T_MULTI, T_RANK, Spec

FLAG_HARD = "hard"
FLAG_SOFT = "soft"

SIM_THRESHOLD = 0.90
MIN_TEXT_LEN = 2
MIN_SECONDS_PER_QUESTION = 3      # 每题最少秒数，低于此视为未认真读题
STRAIGHTLINE_MIN_ITEMS = 5        # 参与直线作答判定的最少题数

# 无意义文本：纯符号、纯数字、单字符重复、常见敷衍词
MEANINGLESS_RE = re.compile(r"^[\s\W_]*$|^\d+$|^(.)\1{2,}$", re.U)
JUNK_WORDS = {"无", "没有", "不知道", "不清楚", "略", "无", "n/a", "na", "none",
              "111", "123", "aaa", "aaa", "测试", "test", "随便", "还好", "一般"}


def _flag(seq: int, level: str, qid: str, rule: str, evidence: str,
          suggestion: str, respondent: str = "", value: str = "",
          locator: str = "") -> Dict[str, str]:
    return {
        "id": f"A5-{level.upper()[:1]}{seq:04d}",
        "stage": "A5",
        "level": level,
        "qid": qid,
        "rule": rule,
        "evidence": evidence,
        "suggestion": suggestion,
        "locator": locator,
        "respondent": respondent,
        "value": value,
    }


def _similar(a: str, b: str) -> float:
    """文本相似度 0~1。优先 rapidfuzz，缺失时用 difflib。"""
    if not a or not b:
        return 0.0
    try:
        from rapidfuzz import fuzz

        return max(fuzz.ratio(a, b), fuzz.partial_ratio(a, b)) / 100.0
    except Exception:
        import difflib

        return difflib.SequenceMatcher(None, a, b).ratio()


def _clean_text(s: str) -> str:
    return re.sub(r"[\s　]+", "", str(s or ""))


def _text_columns(ds: Dataset) -> List[Tuple[str, str]]:
    """找出所有开放文本列：[(列名, 归属题号)]。"""
    out = []
    for c in ds.map.get("columns", []):
        if c.get("kind") in ("other_text", "open"):
            out.append((c["col"], c.get("q") or ""))
    return out


def audit(spec: Spec, map_data: Dict[str, Any], data_path: str,
          text_data_path: Optional[str] = None) -> Dict[str, Any]:
    ds = Dataset(data_path, map_data, spec)
    flags: List[Dict[str, str]] = []
    seq = 0

    # ================================================================ 文本类
    text_cols = _text_columns(ds)
    for col, qid in text_cols:
        vals = [ds.raw(i, col).strip() for i in range(ds.n)]

        # 4 / 5：other 选项与文本是否匹配
        q = spec.by_id().get(qid) if qid else None
        if q is not None:
            other_codes = {o.code for o in q.options if o.other or "其他" in o.label}
            is_multi = q.qtype in (T_MULTI, T_RANK)
            for i in range(ds.n):
                rid = ds.respondent_id(i)
                txt = vals[i]
                if is_multi:
                    picked = ds.multi_codes(i, qid)
                else:
                    c = ds.single_code(i, qid)
                    picked = {c} if c else set()
                has_other = bool(picked & other_codes)
                if has_other and not txt:
                    seq += 1
                    flags.append(_flag(
                        seq, FLAG_HARD, qid, "other_selected_no_text",
                        f"{qid} 选了「其他」但 {col} 为空",
                        "核实平台是否漏记开放文本，或受访者未填写", rid, ""))
                elif txt and not has_other and other_codes:
                    seq += 1
                    flags.append(_flag(
                        seq, FLAG_SOFT, qid, "text_without_other",
                        f"{col} 有文本「{txt[:30]}」但未选「其他」选项",
                        "核实列归属是否错位", rid, txt[:60]))

        # 2 / 3：极短与无意义
        for i in range(ds.n):
            txt = vals[i]
            if not txt:
                continue
            rid = ds.respondent_id(i)
            clean = _clean_text(txt)
            if MEANINGLESS_RE.match(clean) or clean.lower() in JUNK_WORDS:
                seq += 1
                flags.append(_flag(
                    seq, FLAG_HARD, qid, "meaningless_text",
                    f"{col} 内容无实质意义：「{txt[:30]}」",
                    "标记为废答候选，交人工确认", rid, txt[:60]))
            elif len(clean) < MIN_TEXT_LEN:
                seq += 1
                flags.append(_flag(
                    seq, FLAG_SOFT, qid, "text_too_short",
                    f"{col} 有效字符仅 {len(clean)} 个：「{txt[:30]}」",
                    "确认是否为有效作答", rid, txt[:60]))

        # 1：跨样本高度重复
        idx = [i for i in range(ds.n) if _clean_text(vals[i])]
        reported = set()
        for a in range(len(idx)):
            if idx[a] in reported:
                continue
            group = [idx[a]]
            for b in range(a + 1, len(idx)):
                if idx[b] in reported:
                    continue
                if _similar(_clean_text(vals[idx[a]]), _clean_text(vals[idx[b]])) > SIM_THRESHOLD:
                    group.append(idx[b])
            if len(group) > 1:
                for g in group:
                    reported.add(g)
                members = "、".join(ds.respondent_id(g)[:14] for g in group[:6])
                seq += 1
                flags.append(_flag(
                    seq, FLAG_HARD, qid, "text_duplicate",
                    f"{col} 有 {len(group)} 份高度相似文本（相似度>{SIM_THRESHOLD}）："
                    f"{members}{'…' if len(group) > 6 else ''}；内容「{vals[group[0]][:30]}」",
                    "疑似复制作答，标记为废答候选", ds.respondent_id(group[0]),
                    vals[group[0]][:60]))

    # ================================================================ 行为类
    durations: List[Optional[int]] = [
        parse_duration_seconds(ds.system_value(i, "答题时长")) for i in range(ds.n)
    ]
    valid_d = [d for d in durations if d is not None]
    # 每题作答数：只算该样本实际展示的题
    answered_counts: List[int] = []
    for i in range(ds.n):
        answered_counts.append(sum(1 for q in spec.questions if ds.is_answered(i, q.id)))
    n_questions = max(1, max(answered_counts) if answered_counts else 1)
    min_seconds = n_questions * MIN_SECONDS_PER_QUESTION

    # 6：时长过短
    for i in range(ds.n):
        d = durations[i]
        if d is None:
            continue
        if d < min_seconds:
            seq += 1
            flags.append(_flag(
                seq, FLAG_HARD, "", "duration_too_short",
                f"答题时长 {d} 秒，低于下限 {min_seconds} 秒"
                f"（{n_questions} 题 × {MIN_SECONDS_PER_QUESTION} 秒/题），"
                f"实际作答 {answered_counts[i]} 题",
                "疑似未认真读题，标记为废答候选", ds.respondent_id(i), str(d)))

    # 7：选项多但时长短——选中项数 / 时长 明显失衡
    if valid_d:
        med = sorted(valid_d)[len(valid_d) // 2]
        for i in range(ds.n):
            d = durations[i]
            if d is None or d <= 0:
                continue
            picked = sum(len(ds.multi_codes(i, q.id)) for q in spec.questions
                         if q.qtype in (T_MULTI, T_RANK))
            if picked >= 15 and d < med * 0.35:
                seq += 1
                flags.append(_flag(
                    seq, FLAG_SOFT, "", "many_choices_short_time",
                    f"多选题共选 {picked} 项，答题时长仅 {d} 秒"
                    f"（全样本中位数 {med} 秒）",
                    "确认是否存在快速乱选", ds.respondent_id(i), str(d)))

    # 8：直线作答——所有单选题答案落在同一编码，且时长偏短
    singles = [q for q in spec.questions if q.qtype == "single" and ds.q_cols.get(q.id)]
    if len(singles) >= STRAIGHTLINE_MIN_ITEMS and valid_d:
        med = sorted(valid_d)[len(valid_d) // 2]
        for i in range(ds.n):
            codes = [ds.single_code(i, q.id) for q in singles]
            codes = [c for c in codes if c]
            if len(codes) < STRAIGHTLINE_MIN_ITEMS:
                continue
            top = max(set(codes), key=codes.count)
            share = codes.count(top) / len(codes)
            d = durations[i]
            if share >= 0.85 and d is not None and d < med:
                seq += 1
                flags.append(_flag(
                    seq, FLAG_HARD, "", "straight_lining",
                    f"{len(codes)} 道单选题中 {codes.count(top)} 道都选编码 {top}"
                    f"（占 {share:.0%}），答题时长 {d} 秒低于中位数 {med} 秒",
                    "疑似直线作答，标记为废答候选", ds.respondent_id(i), str(d)))

    # ================================================================ 9：双版交叉
    if text_data_path:
        try:
            ds2 = Dataset(text_data_path, map_data, spec)
        except Exception as e:  # noqa: BLE001
            seq += 1
            flags.append(_flag(
                seq, FLAG_SOFT, "", "text_version_unreadable",
                f"文字版 {text_data_path} 读取失败：{type(e).__name__}",
                "文字版仅用于交叉验证，可跳过", "", ""))
        else:
            if ds2.n != ds.n:
                seq += 1
                flags.append(_flag(
                    seq, FLAG_HARD, "", "version_row_mismatch",
                    f"数字版 {ds.n} 行，文字版 {ds2.n} 行，行数不一致",
                    "两版不是同一批导出，不能逐行对照", "", ""))
            elif not ds.same_layout(ds2):
                seq += 1
                flags.append(_flag(
                    seq, FLAG_SOFT, "", "version_crosscheck_skipped",
                    f"数字版 {len(ds.header)} 列，文字版 {len(ds2.header)} 列，"
                    "列序无法对应，跳过逐格对照",
                    "如需交叉验证，请提供列序一致的文字版", "", ""))
            else:
                # 文字版列名是「题号_题干_题型」，与数字版不同名但同序，
                # 因此按列位置对照，而不是按列名。
                labels = map_data.get("value_labels", {})
                checked = 0
                mismatched_cols = set()
                for c in map_data.get("columns", []):
                    qid = c.get("q")
                    if not qid or c.get("kind") != "single":
                        continue
                    idx = c.get("col_index")
                    if idx is None:
                        continue
                    lab = labels.get(qid, {})
                    if not lab:
                        continue
                    for i in range(ds.n):
                        code = ds.single_code(i, qid)
                        if not code:
                            continue
                        expect = lab.get(code, "")
                        actual = ds2.raw_at(i, idx).strip()
                        if not expect or not actual:
                            continue
                        checked += 1
                        if _clean_text(expect) != _clean_text(actual):
                            mismatched_cols.add(qid)
                            seq += 1
                            flags.append(_flag(
                                seq, FLAG_HARD, qid, "version_value_mismatch",
                                f"{qid} 数字版编码 {code} 应为「{expect}」，"
                                f"文字版实际「{actual}」",
                                "两版不同步，核实哪一版为准", ds.respondent_id(i), code))
                if not checked:
                    seq += 1
                    flags.append(_flag(
                        seq, FLAG_SOFT, "", "version_crosscheck_skipped",
                        "未能找到可对照的单选列，跳过逐格交叉验证",
                        "检查 map.json 的 value_labels 是否完整", "", ""))

    hard = sum(1 for f in flags if f["level"] == FLAG_HARD)
    return {
        "meta": {
            "stage": "A5",
            "data_file": data_path,
            "text_data_file": text_data_path or "",
            "respondents": ds.n,
            "text_columns": len(text_cols),
            "duration_median": (sorted(valid_d)[len(valid_d) // 2] if valid_d else None),
            "duration_min_threshold": min_seconds,
            "sim_threshold": SIM_THRESHOLD,
            "hard": hard,
            "soft": len(flags) - hard,
            "semantic_note": "乱答/无意义文本的语义判断不在代码范围；代码只给候选，交团员复核",
        },
        "flags": flags,
    }


def render_report(result: Dict[str, Any], limit: int = 800) -> str:
    m = result["meta"]
    flags = result["flags"]
    by_rule: Dict[str, int] = {}
    for f in flags:
        by_rule[f["rule"]] = by_rule.get(f["rule"], 0) + 1
    summary = "".join(f"<tr><td>{r}</td><td>{n}</td></tr>"
                      for r, n in sorted(by_rule.items(), key=lambda x: -x[1]))
    rows = [
        "<tr><td>{id}</td><td><span class='lv {level}'>{level}</span></td>"
        "<td>{respondent}</td><td>{qid}</td><td>{rule}</td>"
        "<td>{evidence}</td><td>{suggestion}</td></tr>".format(**f)
        for f in flags[:limit]
    ]
    more = (f"<div class='meta'>仅显示前 {limit} 条，共 {len(flags)} 条；"
            "全量见 flags.json</div>") if len(flags) > limit else ""
    return f"""<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<title>A5 文本与行为质检</title><style>
body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;margin:32px;color:#1c1c1e;background:#fff}}
h1{{font-size:22px;font-weight:600}}h2{{font-size:16px;margin-top:28px}}
.meta{{color:#6e6e73;font-size:13px;margin-bottom:16px}}
table{{border-collapse:collapse;width:100%;font-size:13px;margin-bottom:16px}}
th,td{{border-bottom:1px solid #e5e5ea;padding:8px 10px;text-align:left;vertical-align:top}}
th{{background:#f2f2f7;font-weight:600}}
.lv{{padding:2px 7px;border-radius:10px;font-size:11px}}
.hard{{background:#ffe5e5;color:#b00020}}.soft{{background:#fff4d6;color:#8a6100}}
</style></head><body>
<h1>A5 文本与行为质检报告</h1>
<div class="meta">样本 {m['respondents']} ｜ 开放文本列 {m['text_columns']} ｜
时长中位数 {m['duration_median']} 秒 ｜ 时长下限 {m['duration_min_threshold']} 秒 ｜
相似度阈值 {m['sim_threshold']}<br>
硬冲突 {m['hard']} ｜ 软提醒 {m['soft']}<br>{m['semantic_note']}</div>
<h2>按规则汇总</h2>
<table><thead><tr><th>规则</th><th>条数</th></tr></thead><tbody>{summary or "<tr><td colspan='2'>无</td></tr>"}</tbody></table>
<h2>明细</h2>{more}
<table><thead><tr><th>ID</th><th>级别</th><th>样本</th><th>题号</th><th>规则</th><th>证据</th><th>建议</th></tr></thead>
<tbody>{''.join(rows) or "<tr><td colspan='7'>无冲突</td></tr>"}</tbody></table>
</body></html>"""
