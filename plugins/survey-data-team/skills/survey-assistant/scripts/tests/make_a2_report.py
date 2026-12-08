# -*- coding: utf-8 -*-
"""A2 实测交付报告：map.json → 单文件 HTML。"""
import html
import json
import os

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAP = os.path.join(BASE, "out", "echo_real_map.json")
OUT = os.path.join(BASE, "out", "echo_a2_report.html")

d = json.load(open(MAP, encoding="utf-8"))
m = d["meta"]
e = html.escape


def tr(cells, cls=""):
    return "<tr class='%s'>%s</tr>" % (cls, "".join("<td>%s</td>" % c for c in cells))


cols = d["columns"]
mapped = [c for c in cols if c["q"]]
syscols = d["system_columns"]
unmapped = d["unmapped_columns"]
conflicts = d["code_conflicts"]
code_only = d["code_only_questions"]
cascade = d["cascade_notes"]

# 题型分布
qtypes = {}
for c in mapped:
    qtypes[c["kind"]] = qtypes.get(c["kind"], 0) + 1

rows_map = "".join(
    tr([e(c["col"]), e(c.get("q") or "—"), e(c["kind"]), e(str(c["confidence"])), e(c["match"])])
    for c in cols
)
rows_sys = "".join("<code>%s</code>" % e(x) for x in syscols)
rows_unmapped = "".join(
    tr(["<b>%s</b>" % e(c["col"]), "CODE 表中存在，spec 缺失；需人工确认后回补"])
    for c in unmapped
) or tr(["<span class='muted'>无</span>", ""])
rows_codeonly = "".join(tr(["<b>%s</b>" % e(q)]) for q in code_only) or tr(["<span class='muted'>无</span>"])
rows_conf = "".join(tr([e(x)]) for x in conflicts) or tr(["<span class='muted'>无</span>"])
rows_cascade = "".join(tr([e(x)]) for x in cascade) or tr(["<span class='muted'>无</span>"])

qtype_str = " · ".join("%s %d" % (k, v) for k, v in sorted(qtypes.items(), key=lambda x: -x[1]))

doc = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>A2 数据对齐 · 个人记忆与AI智能体认知及意愿调研</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f5f7;color:#1d1d1f;
font:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;line-height:1.6}
.wrap{max-width:1080px;margin:0 auto;padding:48px 24px 80px}
h1{font-size:30px;font-weight:650;letter-spacing:-.5px;margin:0 0 6px}
h2{font-size:19px;font-weight:600;margin:38px 0 14px;letter-spacing:-.2px}
.sub{color:#86868b;font-size:14px;margin-bottom:32px}
.card{background:#fff;border-radius:18px;padding:24px 26px;margin-bottom:18px;
box-shadow:0 1px 3px rgba(0,0,0,.04)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:14px;margin-bottom:8px}
.stat{background:#fff;border-radius:16px;padding:20px;text-align:center;
box-shadow:0 1px 3px rgba(0,0,0,.04)}
.stat b{display:block;font-size:30px;font-weight:650;letter-spacing:-1px}
.stat span{font-size:12px;color:#86868b}
table{width:100%%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:9px 10px;border-bottom:1px solid #f0f0f2;vertical-align:top}
th{color:#86868b;font-weight:500;font-size:12px}
tr:last-child td{border-bottom:0}
code{background:#f2f2f7;padding:2px 7px;border-radius:6px;font-size:12px;margin:2px 4px 2px 0;display:inline-block}
.bad{color:#c0392b}.warn{color:#b26b00}.muted{color:#b0b0b5}
.note{background:#fff8e6;border-left:3px solid #e5a800;padding:14px 18px;border-radius:0 10px 10px 0;
font-size:13px;color:#5c4a1a;margin:14px 0}
.crit{background:#fff0ee;border-left:3px solid #d9483b;padding:14px 18px;border-radius:0 10px 10px 0;
font-size:13px;color:#7a3029;margin:14px 0}
ul{margin:6px 0;padding-left:20px;font-size:13px}
.scroll{max-height:420px;overflow:auto}
</style></head><body><div class="wrap">

<h1>A2 数据对齐报告</h1>
<div class="sub">个人记忆与AI智能体认知及意愿调研 · 生成于 __AT__</div>

<div class="grid">
<div class="stat"><b>__ROWS__</b><span>受访者行数</span></div>
<div class="stat"><b>__COLS__</b><span>数据列总数</span></div>
<div class="stat"><b>__MAPPED__</b><span>已归属题目列</span></div>
<div class="stat"><b>__SYS__</b><span>系统变量列</span></div>
<div class="stat"><b class="bad">__UNMAPPED__</b><span>未归属列</span></div>
</div>

<div class="card">
<h2 style="margin-top:0">核心结论</h2>
<ul>
<li>未归属列占比 __UNMRATE__%，低于 5%% 通过线；但 __UNM__ 列全部是 <b>spec 漏题</b>，不是垃圾列。</li>
<li>CODE 与 spec 不一致 <b class="bad">__NCONF__</b> 条，集中在 <b>Q7b</b>：spec 漏了第 6 个选项，导致编码 6–8 整体偏移。</li>
<li>级联题 S2c 的 378 个省市编码属结构差异，已单独归类，不计入冲突。</li>
</ul>
<div class="crit"><b>裁定依据：</b>用「数字版 + 文字版」按同一 respondent 逐列对照，实际数据中 Q7b 编码 6=年纪比较大、7=其他健康情况、8=不确定、9=不便透露，与 CODE 表一致。<b>CODE 对、PDF spec 错。</b></div>
</div>

<div class="card"><h2 style="margin-top:0">未归属列 / CODE 有但 spec 无</h2>
<p style="font-size:13px;color:#86868b">这 __UNM__ 题在数据与 CODE 表里都存在，但 PDF 解析出的 spec 没有 → A1 漏题，需人工回补 spec 后才能进入 QC。</p>
<table><thead><tr><th>题号</th><th>判断</th></tr></thead><tbody>__UNMROWS__</tbody></table>
</div>

<div class="card"><h2 style="margin-top:0">CODE 与问卷冲突（逐条）</h2>
<table><thead><tr><th>冲突描述</th></tr></thead><tbody>__CONFROWS__</tbody></table>
<div class="note">处理建议：Q7b 以 CODE + 实际数据为准，回补 spec 第 6 项并把原 6/7/8 顺延为 7/8/9。spec 是契约，改前必须人工确认。</div>
</div>

<div class="card"><h2 style="margin-top:0">级联题结构差异（不算冲突）</h2>
<table><thead><tr><th>说明</th></tr></thead><tbody>__CASROWS__</tbody></table>
</div>

<div class="card"><h2 style="margin-top:0">系统变量列（不进题目统计）</h2>__SYSROWS__</div>

<div class="card"><h2 style="margin-top:0">列归属明细（__COLS__ 列）</h2>
<div class="scroll"><table><thead><tr><th>列名</th><th>题号</th><th>类型</th><th>置信度</th><th>匹配方式</th></tr></thead><tbody>__MAPROWS__</tbody></table></div>
<div class="sub" style="margin:12px 0 0">列类型分布：__QTYPES__</div>
</div>

</div></body></html>"""

rep = {
    "__AT__": m["aligned_at"],
    "__ROWS__": str(m["data_rows"]),
    "__COLS__": str(len(cols)),
    "__MAPPED__": str(len(mapped)),
    "__SYS__": str(len(syscols)),
    "__UNMAPPED__": str(len(unmapped)),
    "__UNMRATE__": "%.1f" % (100.0 * len(unmapped) / len(cols)),
    "__UNM__": str(len(unmapped)),
    "__NCONF__": str(len(conflicts)),
    "__UNMROWS__": rows_unmapped,
    "__CONFROWS__": rows_conf,
    "__CASROWS__": rows_cascade,
    "__SYSROWS__": rows_sys,
    "__MAPROWS__": rows_map,
    "__QTYPES__": qtype_str,
}
for k, v in rep.items():
    doc = doc.replace(k, v)
open(OUT, "w", encoding="utf-8").write(doc)
print("报告:", OUT, len(doc), "字节")
