"""逻辑流程图输出。

产出两种形式：
  - mermaid 源码（.mmd）：便于导入其他工具、贴进文档
  - 自包含 HTML（.html）：单文件、无外部资源，双击即可打开核对
HTML 里除了流程图，还带逻辑规则表、警告清单、未归属行清单——这三块是人工核对时最常用的。
"""

from __future__ import annotations

import html
import os
import re
from typing import Dict, List, Tuple

from .logic import describe_rule
from .platform import describe_rule_cond
from .spec import (END, L_DISPLAY, L_PIPE, L_SKIP, Spec)

TYPE_CN = {
    "single": "单选", "multi": "多选", "open": "开放", "numeric": "数字",
    "scale": "量表", "matrix": "矩阵", "rank": "排序", "dropdown": "下拉",
    "unknown": "未定",
}

# ---------------------------------------------------------------- Mermaid

def to_mermaid(spec: Spec) -> str:
    def nid(qid: str) -> str:
        return "N" + re.sub(r"[^A-Za-z0-9]", "_", qid)

    lines = ["flowchart TD"]
    ids = {q.id for q in spec.questions}
    for q in spec.questions:
        label = f"{q.id} {q.short}".replace('"', "'")
        if q.qtype in ("single", "multi") and q.options:
            lines.append(f'  {nid(q.id)}{{"{label}"}}')
        else:
            lines.append(f'  {nid(q.id)}["{label}"]')
        for r in q.logic:
            if r.kind == L_DISPLAY:
                cond = describe_rule_cond(r)
                lines.append(f"  %% {q.id} 出示条件：{cond}")
    for i, q in enumerate(spec.questions[:-1]):
        lines.append(f"  {nid(q.id)} --> {nid(spec.questions[i + 1].id)}")
    has_end = False
    for q in spec.questions:
        for r in q.logic:
            if r.kind != L_SKIP:
                continue
            cond = describe_rule_cond(r)
            if r.target == END:
                if not has_end:
                    lines.append('  END(["结束访问"])')
                    has_end = True
                lines.append(f'  {nid(q.id)} -->|{cond}| END')
            elif r.target in ids:
                lines.append(f"  {nid(q.id)} -->|{cond}| {nid(r.target)}")
    return "\n".join(lines)


# ---------------------------------------------------------------- SVG 布局

BOX_X, BOX_W, BOX_H = 150, 330, 52
PITCH = 72
TOP = 40
LANE_X0 = 510
LANE_W = 44

INK = "#1D1D1F"
SUB = "#6E6E73"
LINE = "#D2D2D7"
BLUE = "#0071E3"
BG = "#FFFFFF"
CARD = "#F2F2F7"


def _assign_lanes(edges: List[Tuple[int, int]]) -> List[int]:
    """贪心分配右侧泳道，避免竖线重叠。输入需已按 (起点, -终点) 排序。"""
    lanes: List[List[Tuple[int, int]]] = []
    out: List[int] = []
    for a, b in edges:
        lo, hi = min(a, b), max(a, b)
        placed = -1
        for li, used in enumerate(lanes):
            if all(hi < u_lo or lo > u_hi for u_lo, u_hi in used):
                placed = li
                break
        if placed < 0:
            lanes.append([])
            placed = len(lanes) - 1
        lanes[placed].append((lo, hi))
        out.append(placed)
    return out


def _esc(s: str) -> str:
    return html.escape(s, quote=True)


def build_svg(spec: Spec) -> str:
    qs = spec.questions
    if not qs:
        return '<svg width="100%" viewBox="0 0 680 80"><text x="40" y="50" fill="#6E6E73" font-size="14">未解析出题目</text></svg>'

    idx = {q.id: i for i, q in enumerate(qs)}
    skip_edges: List[Tuple[int, int, str]] = []
    for i, q in enumerate(qs):
        for r in q.logic:
            if r.kind != L_SKIP:
                continue
            cond = describe_rule_cond(r)
            if r.target == END:
                skip_edges.append((i, len(qs), cond))
            elif r.target in idx:
                skip_edges.append((i, idx[r.target], cond))

    order = sorted(range(len(skip_edges)), key=lambda k: (skip_edges[k][0], -skip_edges[k][1]))
    spans = [(min(skip_edges[k][0], skip_edges[k][1]), max(skip_edges[k][0], skip_edges[k][1]))
             for k in order]
    lanes_sorted = _assign_lanes(spans)
    lane_of = {order[i]: lanes_sorted[i] for i in range(len(order))}

    height = TOP + len(qs) * PITCH + 60
    width = 680
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="100%" font-family="-apple-system,BlinkMacSystemFont,\'PingFang SC\',\'Microsoft YaHei\',sans-serif">',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="{BG}"/>',
    ]

    # 主干连线
    for i in range(len(qs) - 1):
        y1 = TOP + i * PITCH + BOX_H
        y2 = TOP + (i + 1) * PITCH
        parts.append(f'<line x1="{BOX_X + BOX_W / 2}" y1="{y1}" x2="{BOX_X + BOX_W / 2}" y2="{y2}" '
                     f'stroke="{LINE}" stroke-width="1"/>')

    # 题框
    for i, q in enumerate(qs):
        y = TOP + i * PITCH
        disp = [r for r in q.logic if r.kind == L_DISPLAY]
        pipe = [r for r in q.logic if r.kind == L_PIPE]
        sub = TYPE_CN.get(q.qtype, q.qtype)
        if q.max_choices:
            sub += f"·最多{q.max_choices}项"
        if disp:
            sub += " ｜ 出示：" + "；".join(
                describe_rule_cond(r) for r in disp)
        if pipe:
            sub += " ｜ 引用：" + "、".join(r.source or "?" for r in pipe)
        parts.append(f'<rect x="{BOX_X}" y="{y}" width="{BOX_W}" height="{BOX_H}" rx="10" '
                     f'fill="{CARD}" stroke="{LINE}" stroke-width="1"/>')
        parts.append(f'<text x="{BOX_X + 14}" y="{y + 21}" font-size="13" font-weight="500" '
                     f'fill="{INK}">{_esc(q.id)}　{_esc(q.short)}</text>')
        parts.append(f'<text x="{BOX_X + 14}" y="{y + 40}" font-size="11" fill="{SUB}">'
                     f'{_esc(sub[:56])}</text>')
        parts.append(f'<text x="{BOX_X - 14}" y="{y + 32}" font-size="11" fill="{SUB}" '
                     f'text-anchor="end">{i + 1}</text>')

    # 结束节点
    end_y = TOP + len(qs) * PITCH
    parts.append(f'<rect x="{BOX_X + 90}" y="{end_y}" width="150" height="40" rx="20" '
                 f'fill="{BG}" stroke="{LINE}" stroke-width="1"/>')
    parts.append(f'<text x="{BOX_X + 165}" y="{end_y + 25}" font-size="13" fill="{SUB}" '
                 f'text-anchor="middle">结束访问</text>')

    # 跳转边
    for k, (a, b, cond) in enumerate(skip_edges):
        lane = lane_of.get(k, 0)
        x_lane = LANE_X0 + lane * LANE_W
        ya = TOP + a * PITCH + BOX_H / 2
        yb = TOP + b * PITCH + BOX_H / 2 if b < len(qs) else end_y + 20
        x_src = BOX_X + BOX_W
        x_dst = BOX_X + BOX_W if b < len(qs) else BOX_X + 240
        parts.append(
            f'<path d="M{x_src} {ya} H{x_lane} V{yb} H{x_dst}" fill="none" '
            f'stroke="{BLUE}" stroke-width="1.5" stroke-linejoin="round"/>')
        parts.append(f'<circle cx="{x_src}" cy="{ya}" r="3" fill="{BLUE}"/>')
        parts.append(f'<circle cx="{x_dst}" cy="{yb}" r="3" fill="{BLUE}"/>')
        parts.append(f'<text x="{x_lane + 5}" y="{ya - 5}" font-size="10" fill="{BLUE}">'
                     f'{_esc(cond[:26])}</text>')

    parts.append("</svg>")
    return "\n".join(parts)


# ---------------------------------------------------------------- HTML

CSS = """
*{box-sizing:border-box}
body{margin:0;padding:32px 24px;background:#FFFFFF;color:#1D1D1F;
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
  -webkit-font-smoothing:antialiased}
.wrap{max-width:980px;margin:0 auto}
h1{font-size:20px;font-weight:500;margin:0 0 6px}
h2{font-size:15px;font-weight:500;margin:32px 0 10px}
.meta{color:#6E6E73;font-size:13px;margin-bottom:20px}
.card{background:#F2F2F7;border-radius:12px;padding:16px 18px;margin-bottom:12px}
.kv{display:flex;gap:28px;flex-wrap:wrap;font-size:13px}
.kv b{font-weight:500;font-size:18px;display:block}
.kv span{color:#6E6E73}
table{width:100%;border-collapse:collapse;font-size:13px;margin-top:6px}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #E5E5EA;vertical-align:top}
th{color:#6E6E73;font-weight:500}
.tag{display:inline-block;padding:1px 8px;border-radius:999px;background:#E8E8ED;
  color:#1D1D1F;font-size:11px}
.tag.skip{background:#0071E3;color:#fff}
.tag.display{background:#34C759;color:#fff}
.tag.pipe{background:#AF52DE;color:#fff}
.warn{background:#FFF8E6;border-radius:10px;padding:10px 14px;font-size:13px;margin-bottom:8px}
.muted{color:#6E6E73}
pre{background:#F2F2F7;border-radius:10px;padding:14px;overflow:auto;font-size:12px;
  font-family:ui-monospace,Menlo,Consolas,monospace}
.legend{display:flex;gap:18px;font-size:12px;color:#6E6E73;margin:8px 0 0}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:5px}
"""


def to_html(spec: Spec) -> str:
    m = spec.meta
    qs = spec.questions
    n_skip = sum(1 for q in qs for r in q.logic if r.kind == L_SKIP)
    n_disp = sum(1 for q in qs for r in q.logic if r.kind == L_DISPLAY)
    n_pipe = sum(1 for q in qs for r in q.logic if r.kind == L_PIPE)

    rows = []
    for q in qs:
        for r in q.logic:
            rows.append(
                f"<tr><td>{_esc(q.id)}</td>"
                f'<td><span class="tag {r.kind}">{r.kind}</span></td>'
                f"<td>{_esc(describe_rule(r))}</td>"
                f"<td class='muted'>{_esc(r.raw[:80])}</td>"
                f"<td class='muted'>{_esc(r.locator)}</td></tr>"
            )
    logic_table = (
        "<table><thead><tr><th>归属题</th><th>类型</th><th>规则</th><th>原文</th><th>位置</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        if rows else '<p class="muted">未抽取到任何逻辑规则。</p>'
    )

    qrows = []
    for q in qs:
        opts = "；".join(f"{o.code}={o.label}" for o in q.options[:12])
        if len(q.options) > 12:
            opts += f" …（共{len(q.options)}项）"
        if q.rows:
            opts = "行：" + "、".join(q.rows[:8]) + (" …" if len(q.rows) > 8 else "")
            if q.cols:
                opts += " ｜ 列：" + "、".join(q.cols[:8])
        qrows.append(
            f"<tr><td>{_esc(q.id)}</td><td>{TYPE_CN.get(q.qtype, q.qtype)}</td>"
            f"<td>{_esc(q.text[:90])}</td><td class='muted'>{_esc(opts)}</td>"
            f"<td class='muted'>{'是' if q.required else ''}</td></tr>"
        )
    q_table = ("<table><thead><tr><th>题号</th><th>题型</th><th>题干</th><th>选项/行列</th>"
               f"<th>必答</th></tr></thead><tbody>{''.join(qrows)}</tbody></table>")

    warns = "".join(f'<div class="warn">{_esc(w)}</div>' for w in spec.warnings) or \
        '<p class="muted">无警告。</p>'
    unparsed = "".join(
        f"<tr><td class='muted'>{_esc(u['locator'])}</td><td>{_esc(u['text'][:100])}</td></tr>"
        for u in spec.unparsed[:80]
    )
    unparsed_block = (
        "<table><thead><tr><th>位置</th><th>内容</th></tr></thead><tbody>"
        f"{unparsed}</tbody></table>" if unparsed else '<p class="muted">无未归属行。</p>'
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>问卷逻辑流程图 · {_esc(os.path.basename(str(m.get('source_file',''))))}</title>
<style>{CSS}</style></head>
<body><div class="wrap">
<h1>问卷逻辑流程图</h1>
<div class="meta">源文件：{_esc(str(m.get('source_file','')))} ｜ 格式：{_esc(str(m.get('source_format','')))}
 ｜ 解析时间：{_esc(str(m.get('parsed_at','')))}</div>
<div class="card"><div class="kv">
<div><b>{len(qs)}</b><span>题目</span></div>
<div><b>{n_skip}</b><span>跳转逻辑</span></div>
<div><b>{n_disp}</b><span>出示逻辑</span></div>
<div><b>{n_pipe}</b><span>引用逻辑</span></div>
<div><b>{len(spec.warnings)}</b><span>待确认</span></div>
<div><b>{len(spec.unparsed)}</b><span>未归属行</span></div>
</div></div>
<h2>流程图</h2>
{build_svg(spec)}
<div class="legend">
<span><span class="dot" style="background:#D2D2D7"></span>主干顺序</span>
<span><span class="dot" style="background:#0071E3"></span>跳转边（线上文字为触发条件）</span>
<span>框内第二行显示题型、出示条件、引用来源</span>
</div>
<h2>逻辑规则表</h2>
{logic_table}
<h2>题目清单</h2>
{q_table}
<h2>待人工确认</h2>
{warns}
<h2>未归属行</h2>
{unparsed_block}
<h2>Mermaid 源码</h2>
<pre>{_esc(to_mermaid(spec))}</pre>
</div></body></html>"""


def write_outputs(spec: Spec, outdir: str, stem: str = "survey") -> Dict[str, str]:
    os.makedirs(outdir, exist_ok=True)
    paths = {
        "spec": os.path.join(outdir, f"{stem}_spec.json"),
        "html": os.path.join(outdir, f"{stem}_logic.html"),
        "mmd": os.path.join(outdir, f"{stem}_logic.mmd"),
    }
    spec.save(paths["spec"])
    with open(paths["html"], "w", encoding="utf-8") as f:
        f.write(to_html(spec))
    with open(paths["mmd"], "w", encoding="utf-8") as f:
        f.write(to_mermaid(spec))
    return paths
