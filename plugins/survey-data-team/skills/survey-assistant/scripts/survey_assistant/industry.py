"""行业信息检索辅助（A0）。

职责边界（重要）：
  - 代码负责：从 spec 抽取「要搜什么」→ 搜索任务清单；校验/归一化 LLM 填回的行业简报；
              把简报里的分布建议转成 simulate 可直接消费的 dist 配置。
  - LLM 负责：真正联网检索（WebSearch/WebFetch），把带来源的证据填进简报。
  - 代码不联网、不编造行业数字。任何没有 source_url 的分布建议一律拒绝采信。

为什么这么切：联网搜索是 LLM 的工具，代码层硬塞爬虫/API 既不可控又会引入密钥依赖。
把「检索」交给 LLM、「结构化与校验」交给代码，符合整条流水线「数值由代码算、语义由 LLM 判」的铁律。

industry_brief.json 契约：
{
  "meta": {"topic": "...", "spec": "...", "generated_at": "...", "search_queries": [...]},
  "findings": [
    {
      "qid": "S2",                       # 关联题号（可为空 = 全局背景）
      "claim": "18-24岁占比最高",         # 一句话结论
      "distribution": {"1": 0.28, ...},  # 可选：该题各选项的建议比例，和为1
      "source_url": "https://...",       # 必填，否则该 finding 被丢弃
      "source_title": "...",
      "captured_at": "2026-12-09",
      "evidence": "原文摘录（≤200字）"    # 必填
    }
  ],
  "rejected": [{"qid": "...", "reason": "..."}]  # 无来源被拒的条目
}
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from .spec import (T_MATRIX, T_MULTI, T_NUMERIC, T_OPEN, T_RANK,
                   T_SCALE, T_SINGLE, Spec)
from .spec import now_str

TYPE_CN = {
    T_SINGLE: "单选", T_MULTI: "多选", T_OPEN: "开放题", T_NUMERIC: "数字填空",
    T_SCALE: "量表/评分", T_MATRIX: "矩阵题", T_RANK: "排序题",
}

# 题目文本里与"行业/人口特征"相关的关键词，用于优先生成搜索词
DEMOGRAPHIC_KW = ["性别", "年龄", "城市", "收入", "职业", "学历", "地区", "省份"]
BRAND_KW = ["品牌", "购买", "使用", "满意", "认知", "偏好", "选择", "NPS", "推荐"]
MARKET_KW = ["市场", "规模", "增长", "趋势", "行业", "份额", "渗透率"]


def _research_topic(spec: Spec) -> str:
    """从题干里推断调研主题：取高频名词 + meta 里的标题。"""
    meta = spec.meta or {}
    for k in ("title", "topic", "survey_name", "name", "project"):
        if meta.get(k):
            return str(meta[k])
    # 兜底：合并前若干题的题干，截短
    texts = [q.text.strip() for q in spec.questions if q.text.strip()]
    joined = "；".join(texts[:6])
    return joined[:80] + ("…" if len(joined) > 80 else "")


def _classify_questions(spec: Spec) -> Dict[str, List[Any]]:
    """按搜索价值给题目分组：人口特征 / 品牌行为 / 其它。"""
    groups: Dict[str, List[Any]] = {"demographic": [], "brand": [], "other": []}
    for q in spec.questions:
        t = q.text or ""
        if any(k in t for k in DEMOGRAPHIC_KW):
            groups["demographic"].append(q)
        elif any(k in t for k in BRAND_KW):
            groups["brand"].append(q)
        else:
            groups["other"].append(q)
    return groups


def build_search_plan(spec: Spec, extra_topic: str = "") -> Dict[str, Any]:
    """生成搜索任务清单：告诉 LLM 该搜什么、每题要什么分布证据。"""
    topic = extra_topic.strip() or _research_topic(spec)
    groups = _classify_questions(spec)

    queries: List[Dict[str, str]] = []
    queries.append({
        "purpose": "行业总量与趋势",
        "query": f"{topic} 行业市场规模 增长趋势 最新数据",
    })
    if groups["brand"]:
        bq = groups["brand"][0]
        queries.append({
            "purpose": "品牌/行为基准",
            "query": f"{bq.text[:30]} 品牌 市场份额 消费者调研 数据",
        })
    if groups["demographic"]:
        dq = groups["demographic"][0]
        queries.append({
            "purpose": "人口结构基准",
            "query": f"{topic} 目标人群 {dq.text[:24]} 分布 调研报告",
        })

    # 为每道"有固定选项的题"生成一个分布检索任务
    targets: List[Dict[str, Any]] = []
    for q in spec.questions:
        if q.qtype not in (T_SINGLE, T_MULTI, T_SCALE, T_RANK):
            continue
        if not q.options:
            continue
        opts = [{"code": o.code, "label": o.label} for o in q.options]
        targets.append({
            "qid": q.id,
            "text": q.text,
            "qtype": TYPE_CN.get(q.qtype, q.qtype),
            "options": opts,
            "need": "各选项占比/排序基准（含出处）",
        })

    return {
        "meta": {
            "topic": topic,
            "generated_at": now_str(),
            "question_count": len(spec.questions),
            "note": "交给 LLM 联网检索；每一条分布必须有 source_url + evidence 才会被 simulate 采信。",
        },
        "search_queries": queries,
        "distribution_targets": targets,
        "brief_template": {
            "meta": {"topic": topic, "generated_at": now_str()},
            "findings": [],
        },
    }


def validate_brief(brief: Dict[str, Any], spec: Spec) -> Tuple[Dict[str, Any], List[str]]:
    """校验并归一化行业简报。返回 (normalized_brief, warnings)。

    铁律：
      1. 每条 finding 必须有 source_url 与 evidence，否则移入 rejected。
      2. distribution 的键必须是该题真实选项码；比例需为正数。
      3. qid 必须存在于 spec；否则移入 rejected。
      4. 同一 qid 多条 finding 的分布按来源可信度合并（简单平均），并记录来源数。
    """
    warns: List[str] = []
    by_id = spec.by_id()
    accepted: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []

    for f in brief.get("findings", []):
        qid = str(f.get("qid") or "").strip()
        url = str(f.get("source_url") or "").strip()
        evidence = str(f.get("evidence") or "").strip()
        if not url or not evidence:
            rejected.append({**f, "reason": "缺少 source_url 或 evidence，不予采信"})
            warns.append(f"finding(qid={qid or '全局'}) 无来源/证据 → 拒绝")
            continue
        if qid and qid not in by_id:
            rejected.append({**f, "reason": f"题号 {qid} 不在 spec 中"})
            warns.append(f"finding 题号 {qid} 不存在 → 拒绝")
            continue

        dist = f.get("distribution")
        norm_dist: Dict[str, float] = {}
        if dist is not None:
            if not isinstance(dist, dict):
                rejected.append({**f, "reason": "distribution 不是对象"})
                warns.append(f"finding(qid={qid}) distribution 格式错误 → 拒绝")
                continue
            valid_codes = {o.code for o in by_id[qid].options} if qid else None
            for code, v in dist.items():
                code = str(code)
                if valid_codes is not None and code not in valid_codes:
                    warns.append(f"finding(qid={qid}) 选项码 {code} 不在 spec → 忽略")
                    continue
                try:
                    val = float(v)
                except (TypeError, ValueError):
                    warns.append(f"finding(qid={qid}) 选项 {code} 比例非数字 → 忽略")
                    continue
                if val < 0:
                    warns.append(f"finding(qid={qid}) 选项 {code} 比例为负 → 忽略")
                    continue
                norm_dist[code] = val
            s = sum(norm_dist.values())
            if s <= 0:
                warns.append(f"finding(qid={qid}) 分布总和为 0 → 丢弃分布")
                norm_dist = {}
            elif abs(s - 1.0) > 0.02:
                # 允许小幅归一（如来源给的是百分比整数）
                norm_dist = {k: round(v / s, 6) for k, v in norm_dist.items()}
                warns.append(f"finding(qid={qid}) 分布和为 {s:.3f}，已归一到 1")

        accepted.append({
            "qid": qid,
            "claim": str(f.get("claim") or ""),
            "distribution": norm_dist,
            "source_url": url,
            "source_title": str(f.get("source_title") or ""),
            "captured_at": str(f.get("captured_at") or ""),
            "evidence": evidence[:400],
        })

    # 同题号多条 → 合并分布（平均），保留全部来源
    merged: Dict[str, Dict[str, Any]] = {}
    for f in accepted:
        qid = f["qid"]
        if not qid:
            continue
        if qid not in merged:
            merged[qid] = {
                "qid": qid,
                "sources": [],
                "claims": [],
                "_sums": Counter(),
                "_counts": Counter(),
            }
        m = merged[qid]
        m["sources"].append({"url": f["source_url"], "title": f["source_title"],
                             "captured_at": f["captured_at"]})
        if f["claim"]:
            m["claims"].append(f["claim"])
        for code, v in f["distribution"].items():
            m["_sums"][code] += v
            m["_counts"][code] += 1

    dist_out: Dict[str, Dict[str, float]] = {}
    for qid, m in merged.items():
        raw = {c: m["_sums"][c] / m["_counts"][c] for c in m["_sums"]}
        total = sum(raw.values())
        dist_out[qid] = ({c: v / total for c, v in raw.items()} if total > 0 else {})
        m.pop("_sums")
        m.pop("_counts")

    out = {
        "meta": {
            **(brief.get("meta") or {}),
            "validated_at": now_str(),
            "accepted": len(accepted),
            "rejected_count": len(rejected),
        },
        "findings": accepted,
        "rejected": list(brief.get("rejected", [])) + rejected,
        "questions": merged,
        "dist": dist_out,
    }
    return out, warns


def export_dist_config(brief_norm: Dict[str, Any], out_path: str) -> int:
    """把归一化简报里的 dist 导出成 simulate 可直接 --dist 引用的配置。"""
    cfg = {
        "meta": {
            "generated_at": now_str(),
            "source": "industry_brief",
            "note": "每题比例来自带来源的行业检索；未覆盖的题 simulate 用默认均匀/先验。",
        },
        "dist": brief_norm.get("dist", {}),
        "sources_by_qid": {
            qid: m.get("sources", []) for qid, m in brief_norm.get("questions", {}).items()
        },
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return len(cfg["dist"])


def write_json(path: str, obj: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def read_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
