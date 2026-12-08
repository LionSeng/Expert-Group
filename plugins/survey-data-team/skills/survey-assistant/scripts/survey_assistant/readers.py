"""多格式读取层：把各种问卷源文件统一成「行块」+「表格」两种原料。

支持：docx / doc / xlsx / xls / csv / pdf / txt
输出：Document(lines=[Line], tables=[Table])
  - lines  : 自由文本行（段落、单元格文本、PDF 文本行），带来源定位
  - tables : 二维数组（Excel sheet、Word 表格、PDF 表格），带来源定位

解析层（parse.py）自行决定用哪种原料：结构化问卷走 tables，其余走 lines。
"""

from __future__ import annotations

import csv
import io
import os
import zipfile
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

TEXT_EXT = {".txt", ".md"}
CSV_EXT = {".csv", ".tsv"}
XLSX_EXT = {".xlsx", ".xlsm"}
XLS_EXT = {".xls", ".et"}
DOCX_EXT = {".docx"}
DOC_EXT = {".doc", ".wps"}
PDF_EXT = {".pdf"}


@dataclass
class Line:
    text: str
    locator: str          # 例如 docx:p12 / xlsx:Sheet1!R5 / pdf:p3
    kind: str = "para"    # para | cell


@dataclass
class Table:
    rows: List[List[str]]
    locator: str          # 例如 xlsx:Sheet1 / docx:tbl2
    header: Optional[List[str]] = None


@dataclass
class Document:
    path: str
    fmt: str
    lines: List[Line] = field(default_factory=list)
    tables: List[Table] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def all_text(self) -> str:
        return "\n".join(l.text for l in self.lines)


# ---------------------------------------------------------------- 编码探测

def detect_text(path: str) -> str:
    raw = open(path, "rb").read()
    try:
        import chardet

        guess = chardet.detect(raw[:200000]).get("encoding") or ""
    except Exception:
        guess = ""
    for enc in [guess, "utf-8-sig", "utf-8", "gb18030", "gbk", "big5", "latin-1"]:
        if not enc:
            continue
        try:
            raw.decode(enc)
            return enc
        except Exception:
            continue
    return "utf-8"


def _clean(s: Any) -> str:
    if s is None:
        return ""
    t = str(s).replace("\u3000", " ").replace("\xa0", " ")
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    return t.strip()


# ---------------------------------------------------------------- 各格式读取

def read_txt(path: str) -> Document:
    enc = detect_text(path)
    doc = Document(path=path, fmt="txt")
    with open(path, "r", encoding=enc, errors="replace") as f:
        for i, line in enumerate(f, 1):
            t = _clean(line)
            if t:
                doc.lines.append(Line(t, f"txt:L{i}"))
    return doc


def read_csv(path: str) -> Document:
    enc = detect_text(path)
    doc = Document(path=path, fmt="csv")
    with open(path, "r", encoding=enc, errors="replace", newline="") as f:
        sample = f.read(8192)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except Exception:
            dialect = csv.excel
        rows = [[_clean(c) for c in r] for r in csv.reader(f, dialect)]
    _table_to_doc(doc, rows, "csv")
    return doc


def read_xlsx(path: str) -> Document:
    from openpyxl import load_workbook

    doc = Document(path=path, fmt="xlsx")
    # 不能用 read_only=True：平台导出/转档 xlsx 常缺 dimension 元素，
    # 只读模式会误判成 1 列（实测 CODE 表 730 行 3 列被读成 35 行 1 列）。
    wb = load_workbook(path, data_only=True)
    for ws in wb.worksheets:
        rows = []
        for r in ws.iter_rows(values_only=True):
            cells = [_clean(c) for c in r]
            if any(cells):
                rows.append(cells)
        if rows:
            _table_to_doc(doc, rows, f"xlsx:{ws.title}")
    wb.close()
    return doc


def read_xls(path: str) -> Document:
    import xlrd

    doc = Document(path=path, fmt="xls")
    wb = xlrd.open_workbook(path)
    for sh in wb.sheets():
        rows = []
        for ri in range(sh.nrows):
            cells = [_clean(sh.cell_value(ri, ci)) for ci in range(sh.ncols)]
            if any(cells):
                rows.append(cells)
        if rows:
            _table_to_doc(doc, rows, f"xls:{sh.name}")
    return doc


def read_docx(path: str) -> Document:
    from docx import Document as DocxDocument
    from docx.oxml.ns import qn
    from docx.table import Table as DocxTable
    from docx.text.paragraph import Paragraph

    doc = Document(path=path, fmt="docx")
    d = DocxDocument(path)
    pno = 0
    tno = 0
    for child in d.element.body.iterchildren():
        if child.tag == qn("w:p"):
            pno += 1
            text = _clean(Paragraph(child, d).text)
            if text:
                doc.lines.append(Line(text, f"docx:p{pno}"))
        elif child.tag == qn("w:tbl"):
            tno += 1
            tbl = DocxTable(child, d)
            rows = [[_clean(c.text) for c in row.cells] for row in tbl.rows]
            rows = [r for r in rows if any(r)]
            if rows:
                _table_to_doc(doc, rows, f"docx:tbl{tno}")
    return doc


def read_pdf(path: str) -> Document:
    import pdfplumber

    doc = Document(path=path, fmt="pdf")
    with pdfplumber.open(path) as pdf:
        for pi, page in enumerate(pdf.pages, 1):
            try:
                tables = page.extract_tables() or []
            except Exception:
                tables = []
            for ti, t in enumerate(tables, 1):
                rows = [[_clean(c) for c in r] for r in t]
                rows = [r for r in rows if any(r)]
                if rows:
                    _table_to_doc(doc, rows, f"pdf:p{pi}t{ti}")
            text = page.extract_text() or ""
            for li, line in enumerate(text.split("\n"), 1):
                t = _clean(line)
                if t:
                    doc.lines.append(Line(t, f"pdf:p{pi}L{li}"))
    return doc


def read_doc(path: str) -> Document:
    """老式 .doc。依次尝试：伪装成 docx 的 zip → Word COM → LibreOffice → 兜底报错。"""
    # 1) 很多 .doc 其实是 docx 改了后缀
    if zipfile.is_zipfile(path):
        try:
            doc = read_docx(path)
            doc.fmt = "doc(实际为docx)"
            return doc
        except Exception:
            pass
    # 2) 本机装了 Office，用 COM 转成文本
    try:
        import win32com.client as win32

        word = win32.Dispatch("Word.Application")
        word.Visible = False
        d = word.Documents.Open(os.path.abspath(path), ReadOnly=True)
        try:
            tmp = os.path.splitext(path)[0] + ".__tmp__.docx"
            d.SaveAs2(tmp, FileFormat=16)  # wdFormatXMLDocument
        finally:
            d.Close(False)
            word.Quit()
        doc = read_docx(tmp)
        doc.fmt = "doc(经Word转换)"
        doc.path = path
        try:
            os.remove(tmp)
        except Exception:
            pass
        return doc
    except Exception as e:
        doc_warn = f"Word COM 转换失败：{type(e).__name__}"
    # 3) LibreOffice
    for exe in ("soffice", "libreoffice"):
        try:
            import subprocess

            outdir = os.path.dirname(os.path.abspath(path))
            subprocess.run(
                [exe, "--headless", "--convert-to", "docx", "--outdir", outdir, path],
                check=True, capture_output=True, timeout=180,
            )
            tmp = os.path.splitext(path)[0] + ".docx"
            if os.path.exists(tmp):
                doc = read_docx(tmp)
                doc.fmt = "doc(经LibreOffice转换)"
                doc.path = path
                return doc
        except Exception:
            continue
    raise RuntimeError(
        f"无法读取 .doc 文件：{doc_warn}。请用 Word 另存为 .docx 后重试。"
    )


# ---------------------------------------------------------------- 表格落地

def _table_to_doc(doc: Document, rows: List[List[str]], locator: str) -> None:
    """表格同时进 tables（供结构化解析）和 lines（供自由文本解析兜底）。"""
    doc.tables.append(Table(rows=rows, locator=locator))
    for ri, row in enumerate(rows, 1):
        joined = "  ".join(c for c in row if c)
        if joined.strip():
            doc.lines.append(Line(joined, f"{locator}!R{ri}", kind="cell"))


def read_any(path: str) -> Document:
    ext = os.path.splitext(path)[1].lower()
    if ext in TEXT_EXT:
        return read_txt(path)
    if ext in CSV_EXT:
        return read_csv(path)
    if ext in XLSX_EXT:
        return read_xlsx(path)
    if ext in XLS_EXT:
        return read_xls(path)
    if ext in DOCX_EXT:
        return read_docx(path)
    if ext in DOC_EXT:
        return read_doc(path)
    if ext in PDF_EXT:
        return read_pdf(path)
    # 后缀不可信时按内容猜
    if zipfile.is_zipfile(path):
        return read_docx(path)
    return read_txt(path)
