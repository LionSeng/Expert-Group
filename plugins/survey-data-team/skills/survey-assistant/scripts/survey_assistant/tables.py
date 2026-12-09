"""A7 出表：按公司标准交叉分析表模板产出 4 sheet 工作簿。

版式契约见 `references/crosstab_template.md`，样本见
`references/samples/公司标准交叉分析表模板.xlsx`。**任何与该规格不一致的输出都算错。**

sheet 顺序固定：目录 → 显著性 → 百分比 → 频数

硬约束（与模板逐条对应）：
  - 显著性表整表写**文本**（如 "45.9%\\nB"），百分比 / 频数写**数值 + 数字格式**。
  - 数字格式：百分比 `###0.0%`、计数 `###0`（无千分位）、均值 `###0.00`。
  - 口径标注只有 `total` / `base` / `Mean` 三个，不写「样本量 / 基数 / Total」。
  - 显著性字母写在同一单元格第二行，半角空格分隔、升序、出现在比例较高一侧、
    只在同一一级分组内部比较；每组从 (A) 重新编号。
  - 块结构：每题一块、块间空一行；A 列题目纵向合并（不含 Mean 行）、B 列选项；
    块起始行按公式推算，不写死行号；分组列数按实际配置算合并区间。
  - 样式：宋体 9pt（目录 11pt 加粗、标题字色 #808080）、表头填充 #C5D9F1、
    四边 SOLID #003399、列宽 A/B=132px C–L=106px、含字母行高 42.67px。
  - 不生成图表、条件格式、公式。超链接全部重建。

显著性字母按 SPSS 定制表规则生成（IBM SPSS Statistics 官方文档「检验统计」选项卡）：
- 指定两个显著性水平时，大写字母标识 p ≤ 较小水平，小写字母标识 p ≤ 较大水平；
  默认 upper=0.05、lower=0.10，可在配置的 letter_rule 里覆盖。
- 多重比较默认做 Bonferroni 校正：把 p 乘以同一一级分组内的比较对数后再与阈值比较
  （等价于把 alpha 除以比较对数）；设 correction="none" 可关闭。
- 字母出现在比例较高的一侧、指向比例较低的列，只在同一一级分组内部比较。
- 显式把 letter_rule 设为 null 时才关闭字母，此时只输出 z 与 p。

数值计算一律代码算，不依赖 LLM。z 检验用合并方差两比例检验，
正态分布用 math.erf 实现（不依赖 scipy）。
"""

from __future__ import annotations

import json
import math
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .dataio import Dataset, norm_code
from .missing_audit import selected_codes, should_show
from .spec import T_DROPDOWN, T_MULTI, T_NUMERIC, T_RANK, T_SCALE, Spec
from .summarize import confirmed_rejects

# ------------------------------------------------------------------ 样式常量

FONT_NAME = "宋体"
FONT_SIZE = 9
DIR_FONT_SIZE = 11
HEADER_FILL = "C5D9F1"
BORDER_COLOR = "003399"
DIR_TITLE_COLOR = "808080"

FMT_COUNT = "###0"
FMT_PCT = "###0.0%"
FMT_MEAN = "###0.00"

PX_PER_CHAR = 7.0          # 列宽 px → Excel 字符宽
PX_TO_PT = 0.75            # 行高 px → 磅

COL_W_A = 132
COL_W_B = 132
COL_W_DATA = 106
DIR_COL_W_NARROW = 32
DIR_COL_W_WIDE = 160

ROW_H_GROUP = 38.67
ROW_H_SUB = 78.67
ROW_H_LETTER = 22.67
ROW_H_BASE = 22.67
ROW_H_OPTION = 22.67
ROW_H_OPTION_SIG = 42.67
ROW_H_MEAN = 22.67
ROW_H_MEAN_SIG = 42.67
ROW_H_GAP = 18.67
ROW_H_GAP_SIG = 64
ROW_H_DIR = 18.67

TEXT_TOTAL = "total"
TEXT_BASE = "base"
TEXT_MEAN = "Mean"
TEXT_BACK = "—返回目录"
TEXT_DIR = "目录"
SHEET_DIR = "目录"
SHEET_SIG = "显著性"
SHEET_PCT = "百分比"
SHEET_CNT = "频数"

TYPE_TAG = {
    "single": "单选",
    "multi": "多选",
    "dropdown": "下拉",
    "open": "开放",
    "numeric": "数字",
    "scale": "量表",
    "matrix": "矩阵",
    "rank": "排序",
}


# ------------------------------------------------------------------ 统计

def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def two_prop_z(x1: int, n1: int, x2: int, n2: int) -> Optional[Tuple[float, float]]:
    """合并方差两比例 z 检验。返回 (z, 双尾 p)。样本不足返回 None。"""
    if n1 <= 0 or n2 <= 0:
        return None
    p1, p2 = x1 / n1, x2 / n2
    pp = (x1 + x2) / (n1 + n2)
    if pp <= 0.0 or pp >= 1.0:
        return None
    se = math.sqrt(pp * (1.0 - pp) * (1.0 / n1 + 1.0 / n2))
    if se == 0.0:
        return None
    z = (p1 - p2) / se
    p = 2.0 * (1.0 - _norm_cdf(abs(z)))
    return z, p


def letter_for(p: float, rule: Optional[Dict[str, Any]],
               n_comparisons: int = 1) -> Optional[str]:
    """按 SPSS 规则决定字母大小写。

    rule 为 None → 不产出字母。rule 为 dict 时：
      - upper / lower：双显著性水平，默认 0.05 / 0.10。
        p ≤ upper 用大写，否则 p ≤ lower 用小写。
      - correction："bonferroni"（默认）把 p 乘以 n_comparisons 后比较；
        "none" 直接用原始 p。

    SPSS 官方定义：指定两个显著性水平时，大写标识 p ≤ 较小水平，
    小写标识 p ≤ 较大水平；Bonferroni 校正按族系误差率调整。
    """
    if rule is None:
        return None
    upper = rule.get("upper", 0.05)
    lower = rule.get("lower", 0.10)
    corr = rule.get("correction", "bonferroni")
    if corr == "bonferroni" and n_comparisons > 1:
        p = min(p * n_comparisons, 1.0)
    if p <= upper:
        return "upper"
    if p <= lower:
        return "lower"
    return None


def pct_text(count: int, base: int) -> str:
    """显著性表的百分比文本。

    必须与「百分比」表里 Excel 的显示完全一致。Python 的 f"{x:.1f}" 用银行家舍入，
    Excel 显示用四舍五入，遇到 .x5 边界两者会差 0.1pp（实测 12 处）。
    这里用 Decimal 精确除法 + ROUND_HALF_UP。
    """
    if not base:
        return "0.0%"
    d = (Decimal(count) * Decimal(100)) / Decimal(base)
    return str(d.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)) + "%"


def mean_text(v: Optional[float]) -> str:
    if v is None:
        return ""
    return str(Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


# ------------------------------------------------------------------ 配置

class Column:
    """一个数据列：一级分组名 + 列标题 + 样本筛选条件。"""

    def __init__(self, group: str, label: str, flt: List[Dict[str, Any]]):
        self.group = group
        self.label = label
        self.filter = flt or []

    def matches(self, ds: Dataset, row: int) -> bool:
        for cond in self.filter:
            if "all" in cond:
                continue
            if "col" in cond:
                v = ds.raw(row, cond["col"]).strip()
                if v not in [str(x) for x in cond.get("values", [])]:
                    return False
                continue
            qid = cond.get("q", "")
            codes = {norm_code(c) for c in cond.get("codes", [])}
            sel = {norm_code(c) for c in selected_codes(ds, row, qid)}
            if not (sel & codes):
                return False
        return True


def load_config(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    if not cfg.get("column_groups"):
        raise RuntimeError(f"{path}：缺 column_groups，无法确定列分组")
    return cfg


def build_columns(cfg: Dict[str, Any]) -> List[Column]:
    cols: List[Column] = []
    for g in cfg["column_groups"]:
        name = g.get("name", "")
        for c in g.get("columns", []):
            cols.append(Column(name, c.get("label", ""), c.get("filter", [])))
    if not cols:
        raise RuntimeError("column_groups 里没有任何列")
    return cols


# ------------------------------------------------------------------ 计算

class RowSpec:
    """一道题的出表行定义。"""

    def __init__(self, qid: str, title: str, options: List[Tuple[str, str]],
                 want_mean: bool, qtype: str):
        self.qid = qid
        self.title = title
        self.options = options          # [(code, label)]
        self.want_mean = want_mean
        self.qtype = qtype


def question_title(q, cfg: Dict[str, Any], override: Optional[str] = None) -> str:
    if override:
        return override
    text = (q.text or "").strip().replace("\n", " ")
    title = f"{q.id} {text}".strip()
    if cfg.get("title_tag", True):
        tag = TYPE_TAG.get(q.qtype, "")
        if tag and f"【{tag}】" not in title:
            title += f"【{tag}】"
    return title


def build_rows(spec: Spec, ds: Dataset, map_data: Dict[str, Any],
               cfg: Dict[str, Any]) -> List[RowSpec]:
    labels = map_data.get("value_labels", {}) or {}
    by_id = spec.by_id()
    want = cfg.get("rows")
    rows: List[RowSpec] = []
    targets = [by_id[q] for q in want if q in by_id] if want else list(spec.questions)
    if want:
        missing = [q for q in want if q not in by_id]
        if missing:
            raise RuntimeError(f"配置里的 rows 有 spec 中不存在的题号：{'、'.join(missing)}")

    for q in targets:
        if not ds.q_cols.get(q.id):
            continue
        if q.qtype not in (T_MULTI, T_RANK) and q.qtype not in ("single", T_DROPDOWN,
                                                                T_SCALE, T_NUMERIC):
            continue
        opts: List[Tuple[str, str]] = []
        vl = labels.get(q.id, {}) or {}
        if q.options:
            # 顺序按 spec（问卷顺序），标签以 CODE 表为准（权威源优先级：CODE > spec）
            for o in q.options:
                opts.append((o.code, vl.get(o.code) or o.label))
        else:
            # spec 无选项（如级联下拉）→ 用 CODE 的 value_labels，但级联题编码重复不可用
            if not vl:
                continue
            dup = len(vl) != len(set(vl.values()))
            if dup and not cfg.get("allow_duplicate_labels"):
                continue
            opts = sorted(vl.items(), key=lambda kv: (int(kv[0]) if kv[0].isdigit() else 999, kv[0]))
        want_mean = bool(q.qtype in (T_SCALE, T_NUMERIC))
        rows.append(RowSpec(q.id, question_title(q, cfg), opts, want_mean, q.qtype))
    return rows


class TableData:
    """一整张交叉表的计算结果。"""

    def __init__(self, rows: List[RowSpec], col_defs: List[Column],
                 n_cols: int):
        self.rows = rows
        self.col_defs = col_defs
        # base[row_idx][col_idx]
        self.base: List[List[int]] = []
        # counts[row_idx][opt_idx][col_idx]
        self.counts: List[List[List[int]]] = []
        # means[row_idx][col_idx]  (None 表示无)
        self.means: List[List[Optional[float]]] = []
        # letters[row_idx][opt_idx][col_idx] -> [字母]
        self.letters: List[List[List[List[str]]]] = []
        # tests[row_idx][opt_idx] -> [{i,j,z,p,letter_case}]
        self.tests: List[List[List[Dict[str, Any]]]] = []
        self.n_cols = n_cols


def compute(ds: Dataset, spec: Spec, rows: List[RowSpec], col_defs: List[Column],
            col_members: List[List[int]], letter_rule: Optional[Dict[str, float]],
            base_mode: str = "shown") -> TableData:
    """col_members[0] 是 total 列的样本行号列表，其余与 col_defs 一一对应。"""
    n_cols = 1 + len(col_defs)
    td = TableData(rows, col_defs, n_cols)
    by_id = spec.by_id()

    for rs in rows:
        q = by_id[rs.qid]
        is_multi = rs.qtype in (T_MULTI, T_RANK)
        base_row: List[int] = []
        cnt: List[List[int]] = []
        mean_row: List[Optional[float]] = []
        letters_row: List[List[List[str]]] = []
        tests_row: List[List[Dict[str, Any]]] = []

        # 每列的 base 与各选项计数
        per_col_sel: List[List[Set[str]]] = []
        for ci in range(n_cols):
            members = col_members[ci]
            sel_list: List[Set[str]] = []
            b = 0
            for i in members:
                if base_mode == "shown":
                    in_base = should_show(ds, i, q)
                else:
                    in_base = ds.is_answered(i, rs.qid)
                if not in_base:
                    continue
                b += 1
                sel_list.append(selected_codes(ds, i, rs.qid))
            base_row.append(b)
            per_col_sel.append(sel_list)

        for code, _label in rs.options:
            counts_for_opt: List[int] = []
            for ci in range(n_cols):
                c = sum(1 for s in per_col_sel[ci] if code in s)
                counts_for_opt.append(c)
            cnt.append(counts_for_opt)

        # 均值：把编码当数值
        if rs.want_mean:
            for ci in range(n_cols):
                vals = []
                for s in per_col_sel[ci]:
                    for code in s:
                        try:
                            vals.append(float(code))
                        except ValueError:
                            pass
                mean_row.append(sum(vals) / len(vals) if vals else None)
        else:
            mean_row = [None] * n_cols

        # 显著性：只在同一一级分组内部比较；total 列单独成组
        groups: Dict[str, List[int]] = {}
        for k, c in enumerate(col_defs):
            groups.setdefault(c.group, []).append(k + 1)   # +1：0 号是 total

        for oi, (code, _label) in enumerate(rs.options):
            letters_for_opt: List[List[str]] = [[] for _ in range(n_cols)]
            tests_for_opt: List[Dict[str, Any]] = []
            for gname, idxs in groups.items():
                # Bonferroni：族系 = 同一一级分组内所有列两两比较
                n_comp = len(idxs) * (len(idxs) - 1) // 2
                for a in idxs:
                    for b2 in idxs:
                        if a == b2:
                            continue
                        xa, na = cnt[oi][a], base_row[a]
                        xb, nb = cnt[oi][b2], base_row[b2]
                        if na <= 0 or nb <= 0:
                            continue
                        if xa / na <= xb / nb:
                            continue      # 字母只出现在比例较高的一侧
                        res = two_prop_z(xa, na, xb, nb)
                        if res is None:
                            continue
                        z, p = res
                        case = letter_for(p, letter_rule, n_comp)
                        corr = (letter_rule or {}).get("correction", "bonferroni") \
                            if letter_rule is not None else "none"
                        p_adj = min(p * n_comp, 1.0) \
                            if corr == "bonferroni" and n_comp > 1 else p
                        tests_for_opt.append({
                            "option": code, "group": gname,
                            "higher_col": a, "lower_col": b2,
                            "z": round(z, 4), "p": round(p, 6),
                            "p_adjusted": round(p_adj, 6),
                            "n_comparisons": n_comp,
                            "letter_case": case or "",
                        })
                        if case:
                            letters_for_opt[a].append(
                                (chr(65 + idxs.index(b2)), case))
            # 组内字母升序、去重
            for ci in range(n_cols):
                seen = set()
                uniq = []
                for ch, case in sorted(letters_for_opt[ci], key=lambda x: x[0]):
                    if ch in seen:
                        continue
                    seen.add(ch)
                    uniq.append(ch.upper() if case == "upper" else ch.lower())
                letters_for_opt[ci] = uniq
            letters_row.append(letters_for_opt)
            tests_row.append(tests_for_opt)

        td.base.append(base_row)
        td.counts.append(cnt)
        td.means.append(mean_row)
        td.letters.append(letters_row)
        td.tests.append(tests_row)
    return td


# ------------------------------------------------------------------ 写表

def _side() -> Side:
    return Side(style="thin", color=BORDER_COLOR)


def _border() -> Border:
    s = _side()
    return Border(left=s, right=s, top=s, bottom=s)


def _outer_border() -> Border:
    s = _side()
    return Border(left=s, right=s, top=s, bottom=s)


def _frame_border(r: int, c: int, r1: int, c1: int, r2: int, c2: int) -> Border:
    """合并块的外框边框：只画区域外沿，内部不画线（与模板一致）。"""
    s = _side()
    return Border(
        left=s if c == c1 else None,
        right=s if c == c2 else None,
        top=s if r == r1 else None,
        bottom=s if r == r2 else None,
    )


def _font(bold: bool = False, size: int = FONT_SIZE, color: str = "000000") -> Font:
    return Font(name=FONT_NAME, size=size, bold=bold, color=color)


LINK_BLUE = "0000FF"
DIR_TITLE_FILL = "808080"      # 模板为 theme0 tint -0.5，等效 #808080
DIR_TITLE_FONT_COLOR = "FFFFFF"  # 模板为 indexed 9（白）


def _fill() -> PatternFill:
    return PatternFill(fill_type="solid", start_color=HEADER_FILL, end_color=HEADER_FILL)


ALIGN_HEADER = Alignment(horizontal="center", vertical="center", wrap_text=True)
ALIGN_DATA = Alignment(horizontal="center", vertical="center")
ALIGN_LABEL = Alignment(horizontal="left", vertical="top", wrap_text=True)


def _set_col_widths(ws, n_data_cols: int) -> None:
    ws.column_dimensions["A"].width = COL_W_A / PX_PER_CHAR
    ws.column_dimensions["B"].width = COL_W_B / PX_PER_CHAR
    for k in range(n_data_cols):
        ws.column_dimensions[get_column_letter(3 + k)].width = COL_W_DATA / PX_PER_CHAR


def _link(ws, cell: str, target_sheet: str, target_cell: str = "A1") -> None:
    ws[cell].hyperlink = f"'{target_sheet}'!{target_cell}"
    ws[cell].style = "Hyperlink"
    ws[cell].font = _font()


def _write_block_header(ws, h: int, n_data_cols: int, col_defs: List[Column],
                        with_letters: bool, sheet_name: str) -> None:
    """写块表头。with_letters=True 时为显著性表（3 行表头）。"""
    hdr_rows = 3 if with_letters else 2
    # 返回目录（合并块：外框边框 + 宋体 11pt 链接蓝，与模板一致）
    r1, c1, r2, c2 = h, 1, h + hdr_rows - 1, 2
    ws.merge_cells(start_row=r1, start_column=c1, end_row=r2, end_column=c2)
    c = ws.cell(row=h, column=1, value=TEXT_BACK)
    _link(ws, f"A{h}", SHEET_DIR)
    # 链接样式会覆盖字体/边框，必须在 _link 之后再写
    for r in range(r1, r2 + 1):
        for cc in range(c1, c2 + 1):
            x = ws.cell(row=r, column=cc)
            x.border = _frame_border(r, cc, r1, c1, r2, c2)
            x.font = _font(size=DIR_FONT_SIZE, color=LINK_BLUE)
            x.alignment = ALIGN_HEADER

    # total 列头
    if with_letters:
        ws.cell(row=h, column=3, value=TEXT_TOTAL)
        ws.merge_cells(start_row=h + 1, start_column=3, end_row=h + 2, end_column=3)
        ws.cell(row=h + 1, column=3, value="(A)")
    else:
        ws.merge_cells(start_row=h, start_column=3, end_row=h + 1, end_column=3)
        ws.cell(row=h, column=3, value=TEXT_TOTAL)
    for r in range(h, h + hdr_rows):
        cc = ws.cell(row=r, column=3)
        cc.font = _font(bold=True)
        cc.alignment = ALIGN_HEADER
        cc.border = _border()
        cc.fill = _fill()

    # 一级分组头：把连续同组的列合并
    groups: List[Tuple[str, int, int]] = []
    k = 0
    while k < len(col_defs):
        j = k
        while j + 1 < len(col_defs) and col_defs[j + 1].group == col_defs[k].group:
            j += 1
        groups.append((col_defs[k].group, 4 + k, 4 + j))
        k = j + 1

    for gname, c1, c2 in groups:
        if c2 > c1:
            ws.merge_cells(start_row=h, start_column=c1, end_row=h, end_column=c2)
        cell = ws.cell(row=h, column=c1, value=gname)
        cell.font = _font(bold=True)
        cell.alignment = ALIGN_HEADER
        for cc in range(c1, c2 + 1):
            x = ws.cell(row=h, column=cc)
            x.border = _border()
            x.fill = _fill()

    # 二级列标题
    for k, cd in enumerate(col_defs):
        cell = ws.cell(row=h + 1, column=4 + k, value=cd.label)
        cell.font = _font(bold=True)
        cell.alignment = ALIGN_HEADER
        cell.border = _border()
        cell.fill = _fill()

    # 三级字母码（仅显著性表），每组从 (A) 重新编号
    if with_letters:
        for gname, c1, c2 in groups:
            for idx, cc in enumerate(range(c1, c2 + 1)):
                cell = ws.cell(row=h + 2, column=cc, value=f"({chr(65 + idx)})")
                cell.font = _font(bold=True)
                cell.alignment = ALIGN_HEADER
                cell.border = _border()
                cell.fill = _fill()

    ws.row_dimensions[h].height = ROW_H_GROUP * PX_TO_PT
    ws.row_dimensions[h + 1].height = ROW_H_SUB * PX_TO_PT
    if with_letters:
        ws.row_dimensions[h + 2].height = ROW_H_LETTER * PX_TO_PT


def _write_data_sheet(ws, td: TableData, as_text: bool) -> List[int]:
    """写一张数据表。as_text=True → 显著性表（整表文本）；否则写数值 + 数字格式。
    返回每块起始行，供目录页建链接。"""
    n_data_cols = 1 + len(td.col_defs)
    _set_col_widths(ws, n_data_cols)
    block_starts: List[int] = []
    h = 1

    for ri, rs in enumerate(td.rows):
        block_starts.append(h)
        _write_block_header(ws, h, n_data_cols, td.col_defs, as_text, ws.title)
        hdr_rows = 3 if as_text else 2
        b = h + hdr_rows
        n_opt = len(rs.options)
        e = b + n_opt            # 末选项行
        mean_row = e + 1 if rs.want_mean else None

        # 题目纵向合并（不含 Mean 行）
        ws.merge_cells(start_row=b, start_column=1, end_row=e, end_column=1)
        tcell = ws.cell(row=b, column=1, value=rs.title)
        tcell.font = _font()
        tcell.alignment = ALIGN_LABEL
        for r in range(b, e + 1):
            ws.cell(row=r, column=1).border = _border()

        # base 行
        ws.cell(row=b, column=2, value=TEXT_BASE)
        ws.cell(row=b, column=2).font = _font()
        ws.cell(row=b, column=2).alignment = ALIGN_LABEL
        ws.cell(row=b, column=2).border = _border()
        for ci in range(n_data_cols):
            v = td.base[ri][ci]
            cell = ws.cell(row=b, column=3 + ci)
            if as_text:
                cell.value = str(v)
            else:
                cell.value = v
            cell.number_format = FMT_COUNT
            cell.font = _font()
            cell.alignment = ALIGN_DATA
            cell.border = _border()
        ws.row_dimensions[b].height = ROW_H_BASE * PX_TO_PT

        # 选项行
        for oi, (code, label) in enumerate(rs.options):
            r = b + 1 + oi
            lc = ws.cell(row=r, column=2, value=label)
            lc.font = _font()
            lc.alignment = ALIGN_LABEL
            lc.border = _border()
            has_letter = False
            for ci in range(n_data_cols):
                cnt = td.counts[ri][oi][ci]
                base = td.base[ri][ci]
                pct = (cnt / base) if base else 0.0
                letters = td.letters[ri][oi][ci]
                cell = ws.cell(row=r, column=3 + ci)
                if as_text:
                    txt = pct_text(cnt, base)
                    if letters:
                        txt += "\n" + " ".join(letters)
                        has_letter = True
                    cell.value = txt
                    # 模板里文本格仍挂数字格式串（不生效但保持一致）
                    cell.number_format = FMT_PCT
                else:
                    cell.value = pct
                    cell.number_format = FMT_PCT
                cell.font = _font()
                cell.alignment = (Alignment(horizontal="center", vertical="center",
                                            wrap_text=True) if letters else ALIGN_DATA)
                cell.border = _border()
            # 显著性表选项行统一 42.67px（模板为容纳第二行字母而设）
            ws.row_dimensions[r].height = (
                ROW_H_OPTION_SIG if as_text else ROW_H_OPTION
            ) * PX_TO_PT

        # Mean 行
        if mean_row:
            ws.merge_cells(start_row=mean_row, start_column=1, end_row=mean_row, end_column=2)
            mc = ws.cell(row=mean_row, column=1, value=TEXT_MEAN)
            mc.font = _font()
            mc.alignment = ALIGN_LABEL
            ws.cell(row=mean_row, column=1).border = _border()
            ws.cell(row=mean_row, column=2).border = _border()
            for ci in range(n_data_cols):
                v = td.means[ri][ci]
                cell = ws.cell(row=mean_row, column=3 + ci)
                if v is None:
                    cell.value = ""
                elif as_text:
                    cell.value = mean_text(v)
                else:
                    cell.value = v
                cell.number_format = FMT_MEAN
                cell.font = _font()
                cell.alignment = ALIGN_DATA
                cell.border = _border()
            ws.row_dimensions[mean_row].height = (
                ROW_H_MEAN_SIG if as_text else ROW_H_MEAN) * PX_TO_PT

        last = mean_row if mean_row else e
        if as_text:
            ws.row_dimensions[last + 1].height = ROW_H_GAP_SIG * PX_TO_PT
        # 百分比/频数表的块间空行模板未设行高（走默认），此处不设
        h = last + 2

    return block_starts


def _write_dir_sheet(ws, rows: List[RowSpec],
                     sig_starts: List[int], pct_starts: List[int],
                     cnt_starts: List[int]) -> None:
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=6)
    t = ws.cell(row=1, column=1, value=TEXT_DIR)
    # 模板：灰底 + 白字 + 宋体 11pt 加粗 + 居中不换行
    t.font = _font(bold=True, size=DIR_FONT_SIZE, color=DIR_TITLE_FONT_COLOR)
    t.fill = PatternFill(fill_type="solid", start_color=DIR_TITLE_FILL,
                         end_color=DIR_TITLE_FILL)
    t.alignment = Alignment(horizontal="center", vertical="center")

    for col, name in ((1, SHEET_SIG), (3, SHEET_PCT), (5, SHEET_CNT)):
        ws.merge_cells(start_row=2, start_column=col, end_row=2, end_column=col + 1)
        c = ws.cell(row=2, column=col, value=name)
        c.font = _font(bold=True, size=DIR_FONT_SIZE)
        c.alignment = ALIGN_HEADER

    for k, rs in enumerate(rows):
        r = 3 + k
        for col, sheet, starts in ((1, SHEET_SIG, sig_starts),
                                   (3, SHEET_PCT, pct_starts),
                                   (5, SHEET_CNT, cnt_starts)):
            seq = ws.cell(row=r, column=col, value=k + 1)
            _link(ws, f"{get_column_letter(col)}{r}", sheet, f"A{starts[k]}")
            # 模板：序号为链接蓝、题目为黑色，均宋体 11pt
            seq.font = _font(size=DIR_FONT_SIZE, color=LINK_BLUE)
            seq.alignment = ALIGN_DATA
            tc = ws.cell(row=r, column=col + 1, value=rs.title)
            tc.font = _font(size=DIR_FONT_SIZE)
            tc.alignment = ALIGN_LABEL

    # 模板未设目录页行高（走默认），此处不设
    for col, w in ((1, DIR_COL_W_NARROW), (2, DIR_COL_W_WIDE),
                   (3, DIR_COL_W_NARROW), (4, DIR_COL_W_WIDE),
                   (5, DIR_COL_W_NARROW), (6, DIR_COL_W_WIDE)):
        ws.column_dimensions[get_column_letter(col)].width = w / PX_PER_CHAR


# ------------------------------------------------------------------ 主流程

def build(spec_path: str, map_path: str, data_path: str, config_path: str,
          out_path: str, summary_path: Optional[str] = None,
          stats_path: Optional[str] = None) -> Dict[str, Any]:
    spec = Spec.load(spec_path)
    with open(map_path, "r", encoding="utf-8") as f:
        map_data = json.load(f)
    cfg = load_config(config_path)
    ds = Dataset(data_path, map_data, spec)

    # 剔除名单：只有用户确认过才生效
    excluded: Set[str] = set()
    excl_note = "未提供 A6 summary，全部样本纳入"
    if summary_path:
        with open(summary_path, "r", encoding="utf-8") as f:
            summ = json.load(f)
        rejected = confirmed_rejects(summ)
        excluded = set(rejected)
        status = (summ.get("decision", {}) or {}).get("status", "pending")
        if rejected:
            excl_note = f"A6 已确认剔除 {len(rejected)} 个样本"
        else:
            excl_note = (f"A6 decision.status={status}，未确认剔除名单，"
                         f"本次未排除任何样本（候选 {len(summ.get('reject_candidates', []))} 个）")

    members = [i for i in range(ds.n) if ds.respondent_id(i) not in excluded]

    col_defs = build_columns(cfg)
    col_members: List[List[int]] = [members]
    for cd in col_defs:
        col_members.append([i for i in members if cd.matches(ds, i)])

    rows = build_rows(spec, ds, map_data, cfg)
    if not rows:
        raise RuntimeError("没有任何可出表的题目（检查 rows 配置与 spec 选项）")

    # SPSS 规则默认启用；只有配置里显式写 null 才关闭字母
    raw_rule = cfg.get("letter_rule", "__DEFAULT__")
    letter_rule: Optional[Dict[str, Any]] = (
        {} if raw_rule == "__DEFAULT__" else raw_rule)
    effective_rule: Dict[str, Any] = (
        {} if letter_rule is None else
        {"upper": 0.05, "lower": 0.10, "correction": "bonferroni", **letter_rule})
    td = compute(ds, spec, rows, col_defs, col_members, letter_rule,
                 base_mode=cfg.get("base_mode", "shown"))

    wb = Workbook()
    ws_dir = wb.active
    ws_dir.title = SHEET_DIR
    ws_sig = wb.create_sheet(SHEET_SIG)
    ws_pct = wb.create_sheet(SHEET_PCT)
    ws_cnt = wb.create_sheet(SHEET_CNT)

    sig_starts = _write_data_sheet(ws_sig, td, as_text=True)
    pct_starts = _write_data_sheet(ws_pct, td, as_text=False)
    cnt_starts = _write_data_sheet_counts(ws_cnt, td)
    _write_dir_sheet(ws_dir, rows, sig_starts, pct_starts, cnt_starts)
    wb.save(out_path)

    stats = {
        "meta": {
            "stage": "A7",
            "data_file": data_path,
            "config": config_path,
            "respondents_total": ds.n,
            "respondents_used": len(members),
            "excluded": len(excluded),
            "exclusion_note": excl_note,
            "rows": len(rows),
            "data_columns": len(col_defs),
            "letter_rule": letter_rule,
            "letter_effective_rule": effective_rule if letter_rule is not None else None,
            "letters_emitted": letter_rule is not None,
            "letter_note": (
                "letter_rule 显式为 null：不生成字母，只输出 z 与 p"
                if letter_rule is None else
                f"SPSS 规则：大写 p≤{effective_rule['upper']}、"
                f"小写 p≤{effective_rule['lower']}、"
                f"校正={effective_rule['correction']}"),
            "base_mode": cfg.get("base_mode", "shown"),
        },
        "columns": [{"group": c.group, "label": c.label,
                     "base": len(col_members[k + 1])} for k, c in enumerate(col_defs)],
        "total_base": len(members),
        "tables": [
            {
                "qid": rs.qid,
                "title": rs.title,
                "base": td.base[ri],
                "options": [
                    {"code": code, "label": label,
                     "counts": td.counts[ri][oi],
                     "letters": td.letters[ri][oi],
                     "tests": td.tests[ri][oi]}
                    for oi, (code, label) in enumerate(rs.options)
                ],
                "means": td.means[ri],
            }
            for ri, rs in enumerate(rows)
        ],
    }
    if stats_path:
        with open(stats_path, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
    return stats


def _write_data_sheet_counts(ws, td: TableData) -> List[int]:
    """频数表：与百分比表同版式，但选项行写计数（###0）。"""
    n_data_cols = 1 + len(td.col_defs)
    _set_col_widths(ws, n_data_cols)
    block_starts: List[int] = []
    h = 1
    for ri, rs in enumerate(td.rows):
        block_starts.append(h)
        _write_block_header(ws, h, n_data_cols, td.col_defs, False, ws.title)
        b = h + 2
        n_opt = len(rs.options)
        e = b + n_opt
        mean_row = e + 1 if rs.want_mean else None

        ws.merge_cells(start_row=b, start_column=1, end_row=e, end_column=1)
        tcell = ws.cell(row=b, column=1, value=rs.title)
        tcell.font = _font()
        tcell.alignment = ALIGN_LABEL
        for r in range(b, e + 1):
            ws.cell(row=r, column=1).border = _border()

        ws.cell(row=b, column=2, value=TEXT_BASE).font = _font()
        ws.cell(row=b, column=2).alignment = ALIGN_LABEL
        ws.cell(row=b, column=2).border = _border()
        for ci in range(n_data_cols):
            cell = ws.cell(row=b, column=3 + ci, value=td.base[ri][ci])
            cell.number_format = FMT_COUNT
            cell.font = _font()
            cell.alignment = ALIGN_DATA
            cell.border = _border()
        ws.row_dimensions[b].height = ROW_H_BASE * PX_TO_PT

        for oi, (code, label) in enumerate(rs.options):
            r = b + 1 + oi
            lc = ws.cell(row=r, column=2, value=label)
            lc.font = _font()
            lc.alignment = ALIGN_LABEL
            lc.border = _border()
            for ci in range(n_data_cols):
                cell = ws.cell(row=r, column=3 + ci, value=td.counts[ri][oi][ci])
                cell.number_format = FMT_COUNT
                cell.font = _font()
                cell.alignment = ALIGN_DATA
                cell.border = _border()
            ws.row_dimensions[r].height = ROW_H_OPTION * PX_TO_PT

        if mean_row:
            ws.merge_cells(start_row=mean_row, start_column=1, end_row=mean_row, end_column=2)
            mc = ws.cell(row=mean_row, column=1, value=TEXT_MEAN)
            mc.font = _font()
            mc.alignment = ALIGN_LABEL
            ws.cell(row=mean_row, column=1).border = _border()
            ws.cell(row=mean_row, column=2).border = _border()
            for ci in range(n_data_cols):
                v = td.means[ri][ci]
                cell = ws.cell(row=mean_row, column=3 + ci)
                if v is None:
                    cell.value = ""
                else:
                    cell.value = v
                    cell.number_format = FMT_MEAN
                cell.font = _font()
                cell.alignment = ALIGN_DATA
                cell.border = _border()
            ws.row_dimensions[mean_row].height = ROW_H_MEAN * PX_TO_PT

        last = mean_row if mean_row else e
        # 频数表块间空行模板未设行高（走默认）
        h = last + 2
    return block_starts
