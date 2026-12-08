"""一次性脚本：生成 PDF 与 PDF转Excel 的历史对照报告（均非最终权威源）。"""
import html
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from survey_assistant.platform import describe_expr  # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(BASE, "out")
A = json.load(open(os.path.join(OUT, "echo_pdf_spec.json"), encoding="utf-8"))
B = json.load(open(os.path.join(OUT, "echo_xlsx_spec.json"), encoding="utf-8"))
a = {q["id"]: q for q in A["questions"]}
b = {q["id"]: q for q in B["questions"]}


def has_cond(q):
    return any(r.get("expr") or r.get("when") for r in q["logic"])


def cond_text(r):
    if r.get("expr"):
        return describe_expr(r["expr"])
    if r.get("when"):
        return r["when"].get("raw", "")
    return "无条件"


def refs(q):
    s = set()

    def walk(e):
        if not e:
            return
        if e.get("type") == "atom":
            s.add(e["q"])
        else:
            for x in e.get("args", []):
                walk(x)
    for r in q["logic"]:
        walk(r.get("expr"))
        if r.get("when"):
            s.add(r["when"]["q"])
    return s


only_pdf = sorted(set(a) - set(b))
only_xlsx = sorted(set(b) - set(a))
opt_diff = [(k, len(a[k]["options"]), len(b[k]["options"]))
            for k in a if k in b and len(a[k]["options"]) != len(b[k]["options"])]
lost_conds = []
for k, q in a.items():
    for r in q["logic"]:
        if not (r.get("expr") or r.get("when")):
            continue
        bq = b.get(k)
        if not bq or not any(br.get("expr") or br.get("when") for br in bq["logic"]):
            lost_conds.append((k, cond_text(r)))

def atoms_of(q):
    s = set()

    def walk(e):
        if not e:
            return
        if e.get("type") == "atom":
            s.add((e["q"], str(e["code"])))
        else:
            for x in e.get("args", []):
                walk(x)
    for r in q["logic"]:
        walk(r.get("expr"))
    return s


ALIAS = {"Q2A": "Q2a"}
partial = []
for k, q in a.items():
    bk = k if k in b else next((x for x, y in ALIAS.items() if y == k), None)
    if not bk or bk not in b:
        continue
    pa, ba = atoms_of(q), atoms_of(b[bk])
    if pa and ba and ba < pa:
        partial.append((k, sorted(pa - ba)))

all_refs_pdf = set().union(*[refs(q) for q in A["questions"]]) if A["questions"] else set()
all_refs_xlsx = set().union(*[refs(q) for q in B["questions"]]) if B["questions"] else set()
dangling_xlsx = sorted(all_refs_xlsx - set(b))

CSS = """
:root{--bg:#F2F2F7;--card:#FFF;--ink:#1D1D1F;--mut:#6E6E73;--line:#E5E5EA;--blue:#0071E3;--red:#D70015}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
 font:-apple-system,BlinkMacSystemFont,"SF Pro SC","PingFang SC","Microsoft YaHei",sans-serif;
 line-height:1.6;padding:32px 20px 64px}.wrap{max-width:980px;margin:0 auto}
h1{font-size:28px;font-weight:600;letter-spacing:-.5px;margin:0 0 6px}
h2{font-size:18px;font-weight:600;margin:34px 0 12px}
.meta{color:var(--mut);font-size:13px;margin-bottom:26px}
.card{background:var(--card);border-radius:18px;padding:22px 24px;margin-bottom:16px}
.kv{display:flex;gap:34px;flex-wrap:wrap}.kv div{display:flex;flex-direction:column}
.kv b{font-size:30px;font-weight:600;letter-spacing:-1px}.kv span{font-size:12px;color:var(--mut)}
table{width:100%;border-collapse:collapse;font-size:13px;background:var(--card);
 border-radius:14px;overflow:hidden}th,td{text-align:left;padding:10px 14px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--mut);font-weight:500;background:#FAFAFC}tr:last-child td{border-bottom:0}
.bad{color:var(--red);font-weight:600}.ok{color:#248A3D;font-weight:600}
.warn{background:#FFF8E6;border-left:3px solid #FF9F0A;padding:10px 14px;border-radius:0 10px 10px 0;
 margin:8px 0;font-size:13px}.muted{color:var(--mut)}
code{background:#F2F2F7;padding:2px 6px;border-radius:5px;font-size:12px}
ul{margin:8px 0;padding-left:20px}li{margin:6px 0;font-size:14px}
.tag{display:inline-block;padding:2px 9px;border-radius:20px;background:#EAF3FF;color:var(--blue);font-size:12px}
"""

rows_diff = []
for k in only_pdf:
    rows_diff.append(f"<tr><td><b>{html.escape(k)}</b></td><td class='bad'>Excel 缺失</td>"
                     f"<td>{html.escape(a[k]['text'][:60])}</td></tr>")
for k in only_xlsx:
    rows_diff.append(f"<tr><td><b>{html.escape(k)}</b></td><td class='bad'>仅 Excel 有（命名被改）</td>"
                     f"<td>{html.escape(b[k]['text'][:60])}</td></tr>")
for k, na, nb in opt_diff:
    rows_diff.append(f"<tr><td><b>{html.escape(k)}</b></td><td class='bad'>选项 {na} → {nb}（串题）</td>"
                     f"<td>{html.escape(a[k]['text'][:60])}</td></tr>")

rows_lost = "".join(
    f"<tr><td><b>{html.escape(k)}</b></td><td>{html.escape(c[:110])}</td></tr>"
    for k, c in lost_conds) or "<tr><td colspan=2 class='muted'>无</td></tr>"

rows_partial = "".join(
    f"<tr><td><b>{html.escape(k)}</b></td>"
    f"<td class='bad'>丢失 {html.escape(', '.join(f'{q}={c}' for q, c in miss))}</td></tr>"
    for k, miss in partial) or "<tr><td colspan=2 class='muted'>无</td></tr>"

rows_logic = "".join(
    f"<tr><td><b>{html.escape(q['id'])}</b></td>"
    f"<td><span class='tag'>{html.escape(r['kind'])}</span></td>"
    f"<td>{html.escape(('第'+r['option_code']+'项 ') if r.get('option_code') else '')}</td>"
    f"<td>{html.escape(cond_text(r)[:120])}</td></tr>"
    for q in A["questions"] for r in q["logic"])

warn_html = "".join(f"<div class='warn'>{html.escape(w)}</div>" for w in A["warnings"])

doc = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>源对照报告 · 回声象问卷</title><style>{CSS}</style></head><body><div class="wrap">
<h1>源对照报告</h1>
<div class="meta">历史对照 A：原始 PDF（坐标还原） ｜ 历史对照 B：PDF 转出的 Excel ｜ 最终权威源：编程语法 + CODE ｜ 适配器：pdfxlsx.py</div>

<div class="card"><div class="kv">
<div><b>{len(a)}</b><span>PDF 题数</span></div>
<div><b>{len(b)}</b><span>Excel 题数</span></div>
<div><b class="bad">{len(only_pdf)}</b><span>Excel 丢题</span></div>
<div><b class="bad">{len(lost_conds)}</b><span>Excel 静默丢条件</span></div>
<div><b class="bad">{len(partial)}</b><span>条件被截断</span></div>
<div><b>{sum(1 for q in A['questions'] for r in q['logic'])}</b><span>PDF 逻辑条数</span></div>
<div><b>{len(A['warnings'])}</b><span>待人工确认</span></div>
</div></div>

<div class="card">
<h2 style="margin-top:0">结论</h2>
<ul>
<li><b>PDF 是唯一可靠输入。</b>Excel 转换产物有 3 类静默损坏，且不报错，直接拿它做 A1 会污染后续所有 QC 与出表。</li>
<li><b>最严重：核心题 Q6 整题丢失</b>（与在世亲人共同创建的意愿）。它是 Q7a/Q7b/Q7c/Q8b/Q13/Q14b 的条件源题；
Excel 里这些显示逻辑因找不到 Q6 而退化成「无条件」，共 {len(lost_conds)} 条，无任何告警。</li>
<li>Q6 的 5 个选项被并进 Q5，导致 Q5 选项数 12 → 17。</li>
<li><b>更隐蔽：条件被截断但仍「有条件」</b>，例如 Q13 原文是「Q3 或 Q6 选择很愿意/比较愿意」，
Excel 版只剩 <code>(Q3=1 或 Q3=2)</code>，整个 Q6 分支消失，且不触发任何告警。共 {len(partial)} 处。</li>
<li>题号 <code>Q2a</code> 被转成 <code>Q2A</code>（与 Q2b/Q2c 大小写不一致），会影响 A2 变量名对齐。</li>
<li>PDF 版条件引用 {html.escape(', '.join(sorted(all_refs_pdf)))}，悬空 {len(all_refs_pdf - set(a))} 个；
Excel 版条件引用 {html.escape(', '.join(sorted(all_refs_xlsx)))}，悬空 {len(dangling_xlsx)} 个。</li>
</ul>
</div>

<h2>题目/选项差异</h2>
<table><thead><tr><th>题号</th><th>差异</th><th>PDF 题干</th></tr></thead>
<tbody>{''.join(rows_diff) or "<tr><td colspan=3 class='muted'>无</td></tr>"}</tbody></table>

<h2>Excel 里静默丢失的显示条件</h2>
<table><thead><tr><th>归属题</th><th>PDF 中的条件（Excel 中退化为无条件）</th></tr></thead>
<tbody>{rows_lost}</tbody></table>

<h2>条件被截断（{len(partial)} 处，最隐蔽）</h2>
<table><thead><tr><th>题号</th><th>Excel 版悄悄丢掉的原子条件</th></tr></thead>
<tbody>{rows_partial}</tbody></table>

<h2>PDF 版完整逻辑（{sum(1 for q in A['questions'] for r in q['logic'])} 条）</h2>
<table><thead><tr><th>题号</th><th>类型</th><th>范围</th><th>条件</th></tr></thead>
<tbody>{rows_logic}</tbody></table>

<h2>待人工确认（{len(A['warnings'])} 条）</h2>
{warn_html or '<p class="muted">无。</p>'}

<h2>重跑命令</h2>
<div class="card" style="font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px;line-height:2">
python -m survey_assistant pdf 原始问卷.pdf -o out --stem 项目名<br>
python -m survey_assistant pdfxlsx 转换问卷.xlsx -o out --stem 对照名
</div>
</div></body></html>"""

path = os.path.join(OUT, "echo_diff.html")
open(path, "w", encoding="utf-8").write(doc)
print("已生成", path, len(doc), "字节")
print("Excel 静默丢失条件", len(lost_conds), "条：", [k for k, _ in lost_conds])
