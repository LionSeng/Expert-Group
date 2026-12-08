"""A2 数据对齐：spec + 数据表 + CODE 表 → map.json

回答三个问题：
  1. 每一列数据对应问卷的哪道题、哪个选项/矩阵行？
  2. 哪些列没有归属（可能是系统变量，也可能问卷漏了）？
  3. 哪些题在数据里找不到列？
CODE 表若提供，会与 spec 里的选项做交叉核对——这是最容易漏、也最影响后面所有统计的一步。
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from .readers import read_any
from .spec import (T_MATRIX, T_MULTI, T_OPEN, T_RANK, Spec, now_str)

SYSTEM_PAT = re.compile(
    r"^(序号|编号|样本编号|样本id|sysid|id|提交答卷时间|提交时间|所用时间|答题时长|时长|"
    r"开始时间|结束时间|来源|渠道|城市|省份|地区|设备|浏览器|操作系统|ip|状态|status|"
    r"配额|quota|weight|权重|openid|uid|userid|备注|"
    r"答题id|答题状态|答题开始时间|答题结束时间|投放类型|投放名称|层级id|用户id|"
    r"用户姓名|手机号|邮箱|微信答题用户openid|微信答题用户昵称|微信答题用户头像|"
    r"ip地址|国家|区县|经度|纬度|设备类型|语言|data100id|渠道名称|渠道用户id)$", re.I
)

SUB_SEP = re.compile(r"^([A-Za-z]{1,4}\d{1,4}[a-zA-Z]?)\s*[_\-\.\[\s]\s*(.+)$")
OTHER_PAT = re.compile(r"其他|其它|other", re.I)


def _norm(name: str) -> str:
    return re.sub(r"[\s　]+", "", str(name or "")).upper()


def _load_table(path: str) -> Tuple[List[List[str]], str]:
    doc = read_any(path)
    if not doc.tables:
        raise RuntimeError(f"{path}：没有读到任何表格结构")
    t = max(doc.tables, key=lambda x: len(x.rows))
    return t.rows, t.locator


def detect_header_rows(rows: List[List[str]]) -> int:
    """数据文件常见两行表头：第一行变量名，第二行题干。

    判据不能只看长度——开放题答案列也会很长。所以要求：
    第二行像题干（含问号或「请/您/的」），且第一行像变量名（多为 ASCII 标识符）。
    """
    if len(rows) < 3:
        return 1
    r1, r2 = rows[0], rows[1]
    c1 = [c for c in r1 if c]
    c2 = [c for c in r2 if c]
    if not c1 or not c2:
        return 1
    a = sum(len(c) for c in c1) / len(c1)
    b = sum(len(c) for c in c2) / len(c2)
    if b <= a * 1.5:
        return 1
    id_like = sum(1 for c in c1 if re.match(r"^[A-Za-z0-9_.\-\[\]]+$", c)) / len(c1)
    stem_like = sum(1 for c in c2 if re.search(r"[？?]|请|您|的|多少|哪些", c)) / len(c2)
    if id_like >= 0.5 and stem_like >= 0.3:
        return 2
    return 1


def _norm_label(s: str) -> str:
    """比较选项标签时忽略下划线、空白、括号差异与康熙部首兼容字符。"""
    import unicodedata

    t = unicodedata.normalize("NFKC", str(s or ""))
    t = re.sub(r"[_\s　]+", "", t)
    t = t.replace("（", "(").replace("）", ")")
    return t.strip()


def _fuzzy(a: str, b: str) -> float:
    try:
        from rapidfuzz import fuzz

        return max(fuzz.ratio(a, b), fuzz.partial_ratio(a, b))
    except Exception:
        import difflib

        return difflib.SequenceMatcher(None, a, b).ratio() * 100


def match_column(col: str, spec: Spec) -> Optional[Dict[str, Any]]:
    n = _norm(col)
    qs = spec.questions
    byid = {q.id.upper(): q for q in qs}

    if n in byid:
        q = byid[n]
        return {"q": q.id, "kind": _base_kind(q), "match": "exact", "confidence": 1.0}

    m = SUB_SEP.match(n)
    if m and m.group(1) in byid:
        q = byid[m.group(1)]
        tail = m.group(2).strip()
        digits = re.findall(r"\d+", tail)
        option_code = re.sub(r"[^0-9A-Za-z]", "", tail)
        row_index = None
        if OTHER_PAT.search(tail):
            kind = "other_text"
        elif q.qtype == T_MULTI:
            kind = "multi_item"
        elif q.qtype == T_RANK:
            kind = "rank_item"
        elif q.qtype == T_MATRIX:
            kind = "matrix_item"
            row_index = int(digits[0]) if digits else None
        elif q.qtype == T_OPEN:
            kind = "open"
        else:
            kind = "sub_item"
        return {"q": q.id, "kind": kind, "option_code": option_code,
                "row_index": row_index, "match": "prefix", "confidence": 0.95}

    # 题干模糊匹配
    best, score = None, 0.0
    for q in qs:
        s = _fuzzy(n, _norm(q.text[:40]))
        if s > score:
            best, score = q, s
    if best and score >= 88:
        return {"q": best.id, "kind": _base_kind(best), "match": "text_fuzzy",
                "confidence": round(score / 100, 2)}
    if best and score >= 72:
        return {"q": best.id, "kind": _base_kind(best), "match": "text_fuzzy_low",
                "confidence": round(score / 100, 2)}
    return None


def _base_kind(q) -> str:
    return {
        "single": "single", "multi": "multi", "open": "open", "numeric": "numeric",
        "scale": "scale", "matrix": "matrix", "rank": "rank", "dropdown": "single",
        "unknown": "unknown",
    }.get(q.qtype, "unknown")


# ---------------------------------------------------------------- CODE 表

def _norm_code(s: str) -> str:
    """编码归一化：'1.0' → '1'，'01' → '1'。Excel 数值单元格会带 .0。"""
    s = str(s or "").strip()
    m = re.fullmatch(r"(\d+)\.0+", s)
    if m:
        s = m.group(1)
    if s.isdigit() and len(s) > 1 and s[0] == "0":
        s = str(int(s))
    return s


# CODE 表题目标识行：(必答)S1 / Q4b / (必答)S2c 等；忽略「必答」前缀
CODE_QID_RE = re.compile(r"^(?:\(必答\))?\s*([A-Za-z]{1,4}\d{1,4}[a-zA-Z]{0,2})\b")


def read_code_table(path: str) -> Tuple[Dict[str, Dict[str, str]], List[str]]:
    """读 CODE 表，兼容两种格式：

    1) 平台导出（本例）：A 列题目标识 `(必答)S1`，B 列题干/题型，C 列题型；
       紧随其后是「选项编码 / 选项内容」子表，编码如 1.0。同一题号可能出现
       两次（多选版+单选版），编码标签相同，合并即可。
    2) 经典三列：变量名 / 编码 / 标签（带表头行）。

    返回 ({题号: {编码: 标签}}, 警告列表)
    """
    rows, _ = _load_table(path)
    warns: List[str] = []
    out: Dict[str, Dict[str, str]] = {}

    # --- 探测格式：平台导出 = 题目标识行(A列) + 独立的「选项编码」子表(B列) ---
    # 经典三列第一行是「变量名/编码/标签」，不能因含"编码"就误判成平台格式
    qid_rows: Dict[int, str] = {}
    sub_headers = 0
    for ri, r in enumerate(rows):
        a = str(r[0] if len(r) > 0 else "").strip()
        m = CODE_QID_RE.match(a)
        if m:
            qid_rows[ri] = m.group(1)  # 保留原大小写，与 spec 题号一致（Q4b ≠ Q4B）
        if len(r) > 1 and str(r[1]).strip() == "选项编码":
            sub_headers += 1
    platform = bool(qid_rows) and sub_headers >= 1

    if platform:
        cur = ""
        for ri, r in enumerate(rows):
            a = str(r[0] if len(r) > 0 else "").strip()
            b = str(r[1] if len(r) > 1 else "").strip()
            c = str(r[2] if len(r) > 2 else "").strip()
            if ri in qid_rows:
                cur = qid_rows[ri]
                continue
            if not cur or not b:
                continue
            code = _norm_code(b)
            if not code or not re.fullmatch(r"\d+", code):
                continue  # 跳过「选项编码」表头、题干续行
            label = c.strip()
            if not label:
                continue
            bucket = out.setdefault(cur, {})
            if code in bucket and bucket[code] != label:
                warns.append(f"CODE {cur} 编码 {code} 出现两种标签：「{bucket[code]}」/「{label}」，取前者")
            else:
                bucket[code] = label
        if not out:
            raise RuntimeError(f"{path}：识别为平台 CODE 格式但未读到任何编码，请检查文件")
        return out, warns

    # --- 经典三列 ---
    head = None
    for ri, r in enumerate(rows[:5]):
        norm = [re.sub(r"\s+", "", c).lower() for c in r]
        if any("变量" in c or "题号" in c or "variable" in c for c in norm):
            head = (ri, norm)
            break
    if head is None:
        raise RuntimeError(f"{path}：未识别 CODE 格式（既非平台导出，也缺「变量名/题号」表头）")
    ri, norm = head

    def col(*keys: str) -> Optional[int]:
        for i, cn in enumerate(norm):
            for k in keys:
                if k in cn:
                    return i
        return None

    ci = col("变量", "题号", "variable", "qid")
    cc = col("编码", "代码", "code", "值", "value")
    cl = col("标签", "含义", "内容", "label", "选项")
    if ci is None or cc is None or cl is None:
        raise RuntimeError(f"{path}：需要「变量名 / 编码 / 标签」三列，实际表头 {norm}")
    for r in rows[ri + 1:]:
        if len(r) <= max(ci, cc, cl):
            continue
        qid, code, label = _norm(r[ci]), _norm_code(r[cc]), str(r[cl]).strip()
        if not qid or not code:
            continue
        out.setdefault(qid, {})[code] = label
    return out, warns


# ---------------------------------------------------------------- 主流程

def align(spec: Spec, data_path: str, code_path: Optional[str] = None) -> Dict[str, Any]:
    rows, locator = _load_table(data_path)
    hdr = detect_header_rows(rows)
    names = [c for c in rows[0]]
    sub = rows[1] if hdr == 2 else [""] * len(names)
    n_data = len(rows) - hdr

    columns: List[Dict[str, Any]] = []
    system_columns: List[str] = []
    unmapped: List[Dict[str, str]] = []
    needs_review: List[str] = []
    used_q: Dict[str, int] = {}

    for i, name in enumerate(names):
        nm = (name or "").strip()
        if not nm:
            continue
        header_text = (sub[i] if i < len(sub) else "").strip()
        if SYSTEM_PAT.match(nm) or SYSTEM_PAT.match(_norm(nm)):
            system_columns.append(nm)
            columns.append({"col": nm, "col_index": i, "q": None, "kind": "system",
                            "header_text": header_text, "match": "system", "confidence": 1.0})
            continue
        r = match_column(nm, spec)
        if r is None:
            unmapped.append({"col": nm, "header_text": header_text})
            columns.append({"col": nm, "col_index": i, "q": None, "kind": "unmapped",
                            "header_text": header_text, "match": "none", "confidence": 0.0})
            continue
        r.update({"col": nm, "col_index": i, "header_text": header_text})
        columns.append(r)
        used_q[r["q"]] = used_q.get(r["q"], 0) + 1
        if r["confidence"] < 0.9:
            needs_review.append(f"列「{nm}」→ {r['q']}（{r['match']}，置信度 {r['confidence']}），请确认")

    missing = [q.id for q in spec.questions if q.id not in used_q]

    # 多选题应有多个子列
    for q in spec.questions:
        if q.qtype in (T_MULTI, T_RANK):
            cnt = used_q.get(q.id, 0)
            if cnt and q.options and cnt < len(q.options) - 1:
                needs_review.append(
                    f"{q.id} 是{q.qtype}，问卷有 {len(q.options)} 个选项，数据只有 {cnt} 列，可能漏列或编码方式不同"
                )
        if q.qtype == T_MATRIX and q.rows:
            cnt = used_q.get(q.id, 0)
            if cnt and cnt < len(q.rows):
                needs_review.append(
                    f"{q.id} 是矩阵题，问卷 {len(q.rows)} 行，数据只有 {cnt} 列"
                )

    # CODE 表交叉核对
    value_labels: Dict[str, Dict[str, str]] = {}
    code_conflicts: List[str] = []
    code_only_questions: List[str] = []   # CODE 有、spec 无 → A1 漏题/引用题的证据
    cascade_notes: List[str] = []         # 级联题选项集与 spec 不同属结构差异，不算冲突
    if code_path:
        codes, code_warns = read_code_table(code_path)
        needs_review.extend(code_warns)
        spec_by_upper = {q.id.upper(): q for q in spec.questions}
        for qid, mapping in codes.items():
            value_labels[qid] = mapping
            q = spec.by_id().get(qid) or spec_by_upper.get(qid.upper())
            if q is None:
                code_only_questions.append(qid)
                continue
            # 级联题：CODE 列全部省市，spec 只有「省/市下拉」占位，不做编码级比对
            if q.qtype == "dropdown" and len(mapping) > 20:
                cascade_notes.append(
                    f"{qid}：级联题，CODE {len(mapping)} 个省市编码，spec 仅 {len(q.options)} 个占位项；"
                    "编码明细见 value_labels，不做逐码核对"
                )
                continue
            spec_opts = {o.code: o.label for o in q.options}
            if not spec_opts:
                continue
            # spec 若由 PDF 生成，只作历史对照；冲突裁决以编程语法 + CODE 为准。
            for code, label in mapping.items():
                if code not in spec_opts:
                    code_conflicts.append(f"{qid}：CODE 有编码 {code}={label}，spec 里没有")
                elif _norm_label(spec_opts[code]) != _norm_label(label):
                    code_conflicts.append(
                        f"{qid} 编码 {code}：spec「{spec_opts[code]}」≠ CODE「{label}」"
                    )
            for code, label in spec_opts.items():
                if code not in mapping:
                    code_conflicts.append(f"{qid}：spec 有编码 {code}={label}，CODE 表里没有")
    else:
        for q in spec.questions:
            if q.options:
                value_labels[q.id] = {o.code: o.label for o in q.options}

    return {
        "meta": {
            "data_file": data_path,
            "data_locator": locator,
            "code_file": code_path,
            "header_rows": hdr,
            "data_rows": n_data,
            "aligned_at": now_str(),
        },
        "columns": columns,
        "system_columns": system_columns,
        "unmapped_columns": unmapped,
        "questions_without_data": missing,
        "value_labels": value_labels,
        "code_conflicts": code_conflicts,
        "code_only_questions": code_only_questions,
        "cascade_notes": cascade_notes,
        "needs_review": needs_review,
    }
