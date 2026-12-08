"""数据加载层：把「数据表 + map.json」变成可按题号取值的结构。

A4/A5/A7 共用。设计约束：
  - 必须走 readers.read_any（不能用 openpyxl read_only，平台导出会缺 dimension）
  - 编码统一归一化：'1.0' → '1'，'01' → '1'
  - 多选题在数据里是「每选项一列」的 0/1 结构，需要还原成选中编码集合
  - 空值判定统一：空串、None、空白都算缺失
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set, Tuple

from .readers import read_any
from .spec import T_MATRIX, T_MULTI, T_RANK, Spec

FLOAT_RE = re.compile(r"^(\d+)\.0+$")
DURATION_RE = re.compile(r"(\d+)\s*分\s*(\d+)?\s*秒?")
DURATION_SEC_RE = re.compile(r"^(\d+)\s*秒$")


def norm_code(v: Any) -> str:
    """编码归一化：Excel 数值单元格常带 .0。"""
    s = "" if v is None else str(v).strip()
    if not s:
        return ""
    m = FLOAT_RE.fullmatch(s)
    if m:
        return m.group(1)
    if s.isdigit() and len(s) > 1 and s[0] == "0":
        return str(int(s))
    return s


def is_blank(v: Any) -> bool:
    return v is None or str(v).strip() == ""


def parse_duration_seconds(v: Any) -> Optional[int]:
    """平台时长常见格式：'10分36秒' / '1分34秒' / '45秒' / 纯数字秒。"""
    s = "" if v is None else str(v).strip()
    if not s:
        return None
    m = DURATION_RE.search(s)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2) or 0)
    m = DURATION_SEC_RE.match(s)
    if m:
        return int(m.group(1))
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return int(float(s))
    return None


class Dataset:
    """数据表 + 列归属。行索引从 0 开始，对应数据第 1 条记录。"""

    def __init__(self, data_path: str, map_data: Dict[str, Any], spec: Optional[Spec] = None):
        doc = read_any(data_path)
        if not doc.tables:
            raise RuntimeError(f"{data_path}：没有读到任何表格结构")
        t = max(doc.tables, key=lambda x: len(x.rows))
        rows = t.rows
        hdr_n = int(map_data.get("meta", {}).get("header_rows", 1) or 1)
        self.locator = t.locator
        self.header = [str(c).strip() for c in rows[0]]
        self.sub_header = [str(c).strip() for c in rows[hdr_n - 1]] if hdr_n > 1 else [""] * len(self.header)
        self.rows: List[List[str]] = [
            [("" if c is None else str(c)) for c in r] for r in rows[hdr_n:]
        ]
        self.map = map_data
        self.spec = spec
        self.n = len(self.rows)

        self.col_index: Dict[str, int] = {n: i for i, n in enumerate(self.header) if n}
        # 题号 → 该题的全部列（含子列）
        self.q_cols: Dict[str, List[Dict[str, Any]]] = {}
        for c in map_data.get("columns", []):
            if c.get("q"):
                self.q_cols.setdefault(c["q"], []).append(c)

    # ---------------------------------------------------------- 基础取数

    def raw(self, row: int, col: str) -> str:
        i = self.col_index.get(col)
        if i is None or row >= len(self.rows):
            return ""
        r = self.rows[row]
        return r[i] if i < len(r) else ""

    def col_values(self, col: str) -> List[str]:
        return [self.raw(i, col) for i in range(self.n)]

    def has_col(self, col: str) -> bool:
        return col in self.col_index

    def raw_at(self, row: int, index: int) -> str:
        """按列位置取数。文字版列名带题干，与数字版不同名但同序，用位置对照。"""
        if index < 0 or row >= len(self.rows):
            return ""
        r = self.rows[row]
        return r[index] if index < len(r) else ""

    def same_layout(self, other: "Dataset") -> bool:
        """两版列数一致且列序可对应（文字版列名 = 数字版列名 + 题干后缀）。"""
        return len(self.header) == len(other.header)

    def system_value(self, row: int, name: str) -> str:
        """取系统列（答题时长、答题状态、答题ID 等）。"""
        return self.raw(row, name)

    def respondent_id(self, row: int) -> str:
        for name in ("答题ID", "序号", "Data100ID"):
            v = self.system_value(row, name)
            if v.strip():
                return v.strip()
        return f"row{row + 1}"

    # ---------------------------------------------------------- 按题取值

    def single_code(self, row: int, qid: str) -> str:
        """单选题/下拉题取值（归一化编码）。取第一个归属列。"""
        cols = self.q_cols.get(qid) or []
        for c in cols:
            if c.get("kind") in ("single", "unknown") or c.get("match") == "exact":
                return norm_code(self.raw(row, c["col"]))
        return norm_code(self.raw(row, cols[0]["col"])) if cols else ""

    def multi_codes(self, row: int, qid: str) -> Set[str]:
        """多选题选中编码集合。数据为每选项一列，值为 1/0。"""
        out: Set[str] = set()
        for c in self.q_cols.get(qid) or []:
            if c.get("kind") != "multi_item":
                continue
            code = c.get("option_code") or ""
            v = norm_code(self.raw(row, c["col"]))
            if v in ("1", "true", "True", "是"):
                out.add(code)
        return out

    def multi_cols(self, qid: str) -> List[Tuple[str, str]]:
        """[(选项码, 列名)]，按选项码数字序。"""
        items = []
        for c in self.q_cols.get(qid) or []:
            if c.get("kind") == "multi_item":
                items.append((c.get("option_code") or "", c["col"]))
        return sorted(items, key=lambda x: (int(x[0]) if x[0].isdigit() else 999, x[0]))

    def other_text(self, row: int, qid: str) -> str:
        """取该题的「其他」开放文本列。"""
        for c in self.q_cols.get(qid) or []:
            if c.get("kind") == "other_text":
                return self.raw(row, c["col"]).strip()
        # 兜底：列名形如 Q4a_10_other
        for name in self.col_index:
            if name.startswith(qid + "_") and name.endswith("_other"):
                return self.raw(row, name).strip()
        return ""

    def is_answered(self, row: int, qid: str) -> bool:
        """该题是否有任何作答痕迹。"""
        cols = self.q_cols.get(qid) or []
        if not cols:
            return False
        for c in cols:
            v = self.raw(row, c["col"]).strip()
            if not v:
                continue
            if c.get("kind") == "multi_item":
                if norm_code(v) in ("1", "true", "True", "是"):
                    return True
            else:
                return True
        return False

    def qtype(self, qid: str) -> str:
        if not self.spec:
            return ""
        q = self.spec.by_id().get(qid)
        return q.qtype if q else ""
