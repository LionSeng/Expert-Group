"""命令行入口。

  python -m survey_assistant parse 问卷.docx -o out
  python -m survey_assistant align out/survey_spec.json 数据.xlsx --code CODE.xlsx -o out/map.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import align as AL
from . import flowchart as FC
from .parse import parse_document
from .readers import read_any
from .spec import Spec


def cmd_platform(a: argparse.Namespace) -> int:
    from .platform import build_spec
    hints = None
    if a.pipe_hints:
        with open(a.pipe_hints, "r", encoding="utf-8") as f:
            hints = json.load(f)
    spec, stats = build_spec(a.source, a.equation, hints)
    paths = FC.write_outputs(spec, a.out, a.stem)
    print(spec.summary())
    print()
    for k, v in paths.items():
        print(f"{k:5s} {v}")
    if stats:
        print(f"\n逻辑方程式：{stats['rows']} 行 → 跳转 {stats['skip']} 条、"
              f"出示 {stats['display']} 条（其中选项级 {stats['option_display']} 条）")
        print(f"条件引用 {stats['expr_refs']} 个；悬空引用 {len(stats['dangling_refs'])} 个；"
              f"悬空目标 {len(stats['dangling_targets'])} 个")
    if spec.warnings:
        print(f"\n待人工确认（共 {len(spec.warnings)} 条）：")
        for w in spec.warnings:
            print("  - " + w)
    return 0


def cmd_finalmd(a: argparse.Namespace) -> int:
    from .finalmd import build_spec
    spec, stats = build_spec(a.source)
    paths = FC.write_outputs(spec, a.out, a.stem)
    print(spec.summary())
    print()
    for k, v in paths.items():
        print(f"{k:5s} {v}")
    print(f"\n修正版 equation：{stats['rows']} 行 → 终止 {stats['skip']} 条、"
          f"显示 {stats['display']} 条（其中选项级 {stats['option_display']} 条）")
    checks = spec.meta.get("checks", {})
    if checks:
        failed = [k for k, v in checks.items() if not v]
        print(f"最终版自检：{'全部通过' if not failed else '未通过 ' + '、'.join(failed)}")
    if spec.warnings:
        print(f"\n待人工确认（共 {len(spec.warnings)} 条）：")
        for w in spec.warnings:
            print("  - " + w)
    return 0


def cmd_pdfxlsx(a: argparse.Namespace) -> int:
    from .pdfxlsx import build_spec
    spec = build_spec(a.source)
    paths = FC.write_outputs(spec, a.out, a.stem)
    print(spec.summary())
    print()
    for k, v in paths.items():
        print(f"{k:5s} {v}")
    if spec.warnings:
        print(f"\n待人工确认（共 {len(spec.warnings)} 条）：")
        for w in spec.warnings[:25]:
            print("  - " + w)
    if spec.unparsed:
        print(f"\n未归属行 {len(spec.unparsed)} 行，详见 HTML 报告。")
    return 0


def cmd_parse(a: argparse.Namespace) -> int:
    doc = read_any(a.source)
    spec = parse_document(doc, os.path.basename(a.source))
    paths = FC.write_outputs(spec, a.out, a.stem)
    print(spec.summary())
    print()
    for k, v in paths.items():
        print(f"{k:5s} {v}")
    if spec.warnings:
        print(f"\n待人工确认（前 15 条，共 {len(spec.warnings)} 条）：")
        for w in spec.warnings[:15]:
            print("  - " + w)
    if spec.unparsed:
        print(f"\n未归属行 {len(spec.unparsed)} 行，详见 HTML 报告。")
    return 0


def cmd_align(a: argparse.Namespace) -> int:
    spec = Spec.load(a.spec)
    result = AL.align(spec, a.data, a.code)
    out = a.out or os.path.join(os.path.dirname(a.spec), "map.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    m = result["meta"]
    n_mapped = sum(1 for c in result["columns"] if c["q"])
    print(f"数据行数：{m['data_rows']}　表头行数：{m['header_rows']}")
    print(f"列总数：{len(result['columns'])}　已归属题目：{n_mapped}　"
          f"系统变量：{len(result['system_columns'])}　未归属：{len(result['unmapped_columns'])}")
    print(f"问卷题目：{len(spec.questions)}　数据里找不到列的题：{len(result['questions_without_data'])}")
    print(f"\nmap 已写入：{out}")
    if result["questions_without_data"]:
        print("\n数据缺列的题：")
        for q in result["questions_without_data"][:30]:
            print("  - " + q)
    if result["unmapped_columns"]:
        print("\n未归属的列：")
        for c in result["unmapped_columns"][:30]:
            print(f"  - {c['col']}　{c['header_text'][:40]}")
    if result.get("code_only_questions"):
        q = result["code_only_questions"]
        print(f"\nCODE 有但 spec 无（{len(q)} 题，多为 A1 漏题，需回补 spec）：")
        print("  - " + " ".join(q))
    if result.get("cascade_notes"):
        print(f"\n级联题结构差异（{len(result['cascade_notes'])} 题，不算冲突）：")
        for c in result["cascade_notes"]:
            print("  ~ " + c)
    if result["code_conflicts"]:
        print(f"\nCODE 与问卷不一致（{len(result['code_conflicts'])} 条，必须人工核对）：")
        for c in result["code_conflicts"][:30]:
            print("  ! " + c)
    if result["needs_review"]:
        print(f"\n待确认（{len(result['needs_review'])} 条）：")
        for c in result["needs_review"][:30]:
            print("  ? " + c)
    return 0


def cmd_logic_audit(a: argparse.Namespace) -> int:
    from .logic_audit import audit, render_report
    spec = Spec.load(a.spec)
    result = audit(spec)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    report = os.path.splitext(a.out)[0] + "_report.html"
    with open(report, "w", encoding="utf-8") as f:
        f.write(render_report(result))

    m = result["meta"]
    print(f"A3 逻辑审核：题目 {m['spec_questions']} ｜ 规则 {m['rules']} ｜ "
          f"硬冲突 {m['hard']} ｜ 软提醒 {m['soft']}")
    print(f"flags  → {a.out}")
    print(f"report → {report}")
    for f in result["flags"]:
        if f["level"] == "hard":
            print(f"  ! {f['id']} {f['rule']}｜{f['qid']}｜{f['evidence'][:70]}")
    if m["soft"]:
        print(f"\n软提醒 {m['soft']} 条，详见报告；语义自洽需团员复核。")
    return 0


def cmd_missing_audit(a: argparse.Namespace) -> int:
    from .missing_audit import audit, render_report

    spec = Spec.load(a.spec)
    with open(a.map, "r", encoding="utf-8") as f:
        map_data = json.load(f)
    result = audit(spec, map_data, a.data)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    report = os.path.splitext(a.out)[0] + "_report.html"
    with open(report, "w", encoding="utf-8") as f:
        f.write(render_report(result))

    m = result["meta"]
    print(f"A4 缺失与逻辑一致性：样本 {m['respondents']} ｜ 题目 {m['spec_questions']} ｜ "
          f"硬冲突 {m['hard']} ｜ 软提醒 {m['soft']}")
    print(f"flags  → {a.out}")
    print(f"report → {report}")
    by_rule: dict = {}
    for f in result["flags"]:
        by_rule[f["rule"]] = by_rule.get(f["rule"], 0) + 1
    for r, n in sorted(by_rule.items(), key=lambda x: -x[1]):
        print(f"  {n:5d}  {r}")
    return 0


def cmd_text_audit(a: argparse.Namespace) -> int:
    from .text_audit import audit, render_report

    spec = Spec.load(a.spec)
    with open(a.map, "r", encoding="utf-8") as f:
        map_data = json.load(f)
    result = audit(spec, map_data, a.data, a.text_data)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    report = os.path.splitext(a.out)[0] + "_report.html"
    with open(report, "w", encoding="utf-8") as f:
        f.write(render_report(result))

    m = result["meta"]
    print(f"A5 文本与行为质检：样本 {m['respondents']} ｜ 开放文本列 {m['text_columns']} ｜ "
          f"硬冲突 {m['hard']} ｜ 软提醒 {m['soft']}")
    print(f"flags  → {a.out}")
    print(f"report → {report}")
    by_rule: dict = {}
    for f in result["flags"]:
        by_rule[f["rule"]] = by_rule.get(f["rule"], 0) + 1
    for r, n in sorted(by_rule.items(), key=lambda x: -x[1]):
        print(f"  {n:5d}  {r}")
    return 0


def cmd_summarize(a: argparse.Namespace) -> int:
    from .summarize import summarize, render_report

    result = summarize(a.flags, soft_escalate=a.soft_escalate)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    report = os.path.splitext(a.out)[0] + "_report.html"
    with open(report, "w", encoding="utf-8") as f:
        f.write(render_report(result))

    m = result["meta"]
    print(f"A6 汇总分级：输入 flag {m['flags_in']} 条 → 去重后 {m['flags_deduped']} 条"
          f"（重复 {m['duplicates_dropped']}）")
    print(f"问卷级 {m['questionnaire_flags']} 条 ｜ 样本级 {m['sample_flags']} 条 ｜ "
          f"涉及样本 {m['respondents_flagged']} 个")
    print(f"建议剔除候选 {m['reject_candidates']} ｜ 重点复核 {m['review_high']} ｜ "
          f"一般复核 {m['review']}")
    print(f"summary → {a.out}")
    print(f"report  → {report}")
    print("\n人工闸门：decision.status 仍为 pending。剔除名单须由用户确认后填入 "
          "decision.reject 并把 status 改为 confirmed，A7 才会排除样本。")
    return 0


def cmd_check(a: argparse.Namespace) -> int:
    from .check import run_check, render_report

    result = run_check(a.spec, a.map, a.data,
                       text_data_path=a.text_data or "",
                       soft_escalate=a.soft_escalate)

    base = os.path.splitext(a.out)[0]
    json_path = base + ".json"
    html_path = base + ".html"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    col_labels = None
    opt_labels = None
    if not result["meta"].get("blocked"):
        from .check import _build_col_labels, _build_option_labels
        from .spec import Spec
        spec = Spec.load(a.spec)
        with open(a.map, "r", encoding="utf-8") as f:
            map_data = json.load(f)
        col_labels = _build_col_labels(
            map_data, {q.id: q.text for q in spec.questions})
        opt_labels = _build_option_labels(spec)

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(render_report(result, col_labels=col_labels, opt_labels=opt_labels))

    m = result["meta"]
    s = result["summary"]
    if m.get("blocked"):
        print("数据体检没能开始——数据文件没有正确读取。\n")
        for b in m.get("blockers", []):
            print(f"问题：{b['title']}")
            print(f"  {b['detail']}")
            print(f"  怎么解决：{b['action']}\n")
        print(f"说明 → {html_path}")
        return 0
    print(f"数据体检：样本 {m['respondents']} ｜ 题目 {m['spec_questions']} ｜ "
          f"共检查 {m['flags_total']} 处")
    print(f"必须处理 {m['hard']} 处 ｜ 建议看一眼 {m['soft']} 处")
    print(f"建议剔除 {len(s['reject_candidates'])} 个样本 ｜ "
          f"建议复核 {len(s['review_high']) + len(s['review'])} 个样本")
    print(f"报告 → {html_path}")
    print(f"数据 → {json_path}")
    print("\n打开报告就能看到具体问题。工具不会替你剔除样本——"
          "是否剔除由你决定。")
    return 0


def cmd_tables(a: argparse.Namespace) -> int:
    from .tables import build

    stats_path = a.stats or (os.path.splitext(a.out)[0] + ".stats.json")
    stats = build(a.spec, a.map, a.data, a.config, a.out,
                  summary_path=a.summary, stats_path=stats_path)
    m = stats["meta"]
    print(f"A7 出表：样本 {m['respondents_total']} → 纳入 {m['respondents_used']}"
          f"（排除 {m['excluded']}）")
    print(f"题目 {m['rows']} 道 ｜ 数据列 {m['data_columns']} 列（含 total 共 "
          f"{m['data_columns'] + 1} 列）")
    print(f"剔除说明：{m['exclusion_note']}")
    print(f"字母：{m['letter_note']}")
    print(f"xlsx  → {a.out}")
    print(f"stats → {stats_path}")
    return 0


def cmd_industry_plan(a: argparse.Namespace) -> int:
    from .industry import build_search_plan, write_json

    spec = Spec.load(a.spec)
    plan = build_search_plan(spec, a.topic)
    write_json(a.out, plan)
    print(f"A0 行业检索计划：主题「{plan['meta']['topic']}」")
    print(f"检索词 {len(plan['search_queries'])} 条 ｜ 分布目标题 {len(plan['distribution_targets'])} 道")
    print("下一步：把此计划交给 LLM 联网检索，按 brief_template 结构填写 industry_brief.json")
    print(f"plan → {a.out}")
    return 0


def cmd_industry_validate(a: argparse.Namespace) -> int:
    from .industry import (export_dist_config, read_json,
                           validate_brief, write_json)

    brief = read_json(a.brief)
    spec = Spec.load(a.spec)
    norm, warns = validate_brief(brief, spec)
    write_json(a.out, norm)
    print(f"A0 简报校验：采信 {norm['meta']['accepted']} 条 ｜ 拒绝 {norm['meta']['rejected_count']} 条")
    print(f"覆盖题目分布 {len(norm['dist'])} 道")
    for w in warns[:10]:
        print(f"  ⚠ {w}")
    if len(warns) > 10:
        print(f"  …另有 {len(warns) - 10} 条警告")
    print(f"brief → {a.out}")
    if a.dist_out:
        n = export_dist_config(norm, a.dist_out)
        print(f"dist  → {a.dist_out}（{n} 题，供 simulate --dist 使用）")
    return 0


def cmd_simulate(a: argparse.Namespace) -> int:
    from .simulate import generate

    out_text = a.out_text or (os.path.splitext(a.out)[0] + "_文字版.xlsx")
    meta_path = a.meta or (os.path.splitext(a.out)[0] + ".meta.json")
    meta = generate(a.spec, a.map, a.n, a.seed, a.dist, a.out, out_text)
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    print(f"A-1 模拟数据：{meta['n']} 样本 ｜ {meta['question_count']} 题 ｜ seed={meta['seed']}")
    print(f"行业分布覆盖 {len(meta['dist_covered_questions'])} 题"
          f" ｜ 默认先验 {len(meta['dist_default_questions'])} 题")
    print(f"数字版 → {a.out}")
    print(f"文字版 → {out_text}")
    print(f"元信息 → {meta_path}")

    if a.audit:
        from . import missing_audit as A4
        from . import text_audit as A5
        from . import logic_audit as A3
        spec = Spec.load(a.spec)
        with open(a.map, "r", encoding="utf-8") as f:
            map_data = json.load(f)
        a3 = A3.audit(spec) if hasattr(A3, "audit") else {"flags": []}
        a4 = A4.audit(spec, map_data, a.out)
        a5 = A5.audit(spec, map_data, a.out, out_text)
        hard = sum(1 for f in a4.get("flags", []) + a5.get("flags", []) + a3.get("flags", [])
                   if f.get("level") == "hard")
        soft = sum(1 for f in a4.get("flags", []) + a5.get("flags", []) + a3.get("flags", [])
                   if f.get("level") == "soft")
        print(f"自检：hard={hard} ｜ soft={soft}")
        if hard:
            print("  ⚠ 存在硬冲突，生成数据未通过自检，请检查逻辑执行")
        else:
            print("  ✓ 模拟数据通过 A3/A4/A5 硬冲突自检")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="survey_assistant",
                                description="问卷数据助手 A1/A2/A3/A4/A5/A6/A7")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("parse", help="A1 解析问卷，产出 spec.json + 逻辑流程图")
    sp.add_argument("source", help="问卷源文件 docx/doc/xlsx/xls/csv/pdf/txt")
    sp.add_argument("-o", "--out", default="out", help="输出目录")
    sp.add_argument("--stem", default="survey", help="输出文件名前缀")
    sp.set_defaults(func=cmd_parse)

    spl = sub.add_parser("platform", help="A1 解析平台导出表（题目表 + 逻辑方程式表）")
    spl.add_argument("source", help="题目导出数据 xlsx")
    spl.add_argument("--eq", "--equation", dest="equation", help="逻辑方程式表 xlsx")
    spl.add_argument("--pipe-hints", dest="pipe_hints",
                     help="引用关系补录 JSON（来源非导出文件时必须标注）")
    spl.add_argument("-o", "--out", default="out", help="输出目录")
    spl.add_argument("--stem", default="survey", help="输出文件名前缀")
    spl.set_defaults(func=cmd_platform)

    spx = sub.add_parser("pdfxlsx", help="A1 解析原始 PDF 问卷或 PDF 转出的 xlsx（自动分流）")
    spx.add_argument("source", help="原始 .pdf（推荐）或 PDF 转出的 .xlsx")
    spx.add_argument("-o", "--out", default="out", help="输出目录")
    spx.add_argument("--stem", default="survey", help="输出文件名前缀")
    spx.set_defaults(func=cmd_pdfxlsx)

    spdf = sub.add_parser("pdf", help="A1 解析原始 PDF 问卷（坐标还原，等价 pdfxlsx 传 .pdf）")
    spdf.add_argument("source", help="原始问卷 .pdf")
    spdf.add_argument("-o", "--out", default="out", help="输出目录")
    spdf.add_argument("--stem", default="survey", help="输出文件名前缀")
    spdf.set_defaults(func=cmd_pdfxlsx)

    spfm = sub.add_parser("finalmd", help="A1 解析最终版逻辑标注 Markdown（编程语法 + CODE 汇总）")
    spfm.add_argument("source", help="最终版_逻辑标注.md（docx 请先导出 md）")
    spfm.add_argument("-o", "--out", default="out", help="输出目录")
    spfm.add_argument("--stem", default="survey", help="输出文件名前缀")
    spfm.set_defaults(func=cmd_finalmd)

    sa = sub.add_parser("align", help="A2 数据对齐，产出 map.json")
    sa.add_argument("spec", help="上一步产出的 spec.json")
    sa.add_argument("data", help="数据文件 xlsx/xls/csv")
    sa.add_argument("--code", help="CODE 表（变量名/编码/标签）")
    sa.add_argument("-o", "--out", help="map.json 输出路径")
    sa.set_defaults(func=cmd_align)

    sl = sub.add_parser("logic-audit", help="A3 逻辑审核，产出 flag 清单与 HTML 报告")
    sl.add_argument("spec", help="A1 产出的 spec.json")
    sl.add_argument("-o", "--out", required=True, help="flags.json 输出路径")
    sl.set_defaults(func=cmd_logic_audit)

    sm = sub.add_parser("missing-audit", help="A4 缺失与逻辑一致性，产出样本级 flag")
    sm.add_argument("spec", help="A1 产出的 spec.json")
    sm.add_argument("map", help="A2 产出的 map.json")
    sm.add_argument("data", help="数据文件 xlsx/xls/csv（数字版）")
    sm.add_argument("-o", "--out", required=True, help="flags.json 输出路径")
    sm.set_defaults(func=cmd_missing_audit)

    st = sub.add_parser("text-audit", help="A5 文本与行为质检，产出样本级 flag")
    st.add_argument("spec", help="A1 产出的 spec.json")
    st.add_argument("map", help="A2 产出的 map.json")
    st.add_argument("data", help="数据文件 xlsx/xls/csv（数字版）")
    st.add_argument("--text-data", dest="text_data",
                    help="文字版数据（可选，用于与数字版交叉验证）")
    st.add_argument("-o", "--out", required=True, help="flags.json 输出路径")
    st.set_defaults(func=cmd_text_audit)

    ss = sub.add_parser("summarize", help="A6 汇总分级，产出剔除名单候选（需人工确认）")
    ss.add_argument("flags", nargs="+", help="A3/A4/A5 的 flags.json，可传多份")
    ss.add_argument("--soft-escalate", dest="soft_escalate", type=int, default=3,
                    help="软提醒叠加升级为重点复核的阈值（默认 3，不自动剔除）")
    ss.add_argument("-o", "--out", required=True, help="summary.json 输出路径")
    ss.set_defaults(func=cmd_summarize)

    sc = sub.add_parser("check", help="★ 一次体检：跑完 A3+A4+A5+A6，产出一份看得懂的报告")
    sc.add_argument("spec", help="A1 产出的 spec.json")
    sc.add_argument("map", help="A2 产出的 map.json")
    sc.add_argument("data", help="数据文件 xlsx/xls/csv（数字版）")
    sc.add_argument("--text-data", help="文字版数据（可选，用于双版交叉核对）")
    sc.add_argument("--soft-escalate", type=int, default=3,
                    help="软提醒叠加到几条算「重点复核」，默认 3")
    sc.add_argument("-o", "--out", required=True,
                    help="输出前缀，会生成 <前缀>.html 与 <前缀>.json")
    sc.set_defaults(func=cmd_check)

    sb = sub.add_parser("tables", help="A7 出表，按公司标准交叉分析表模板产出 xlsx")
    sb.add_argument("spec", help="A1 产出的 spec.json")
    sb.add_argument("map", help="A2 产出的 map.json")
    sb.add_argument("data", help="数据文件 xlsx/xls/csv（数字版）")
    sb.add_argument("--config", required=True, help="出表配置 JSON（列分组 / 行题目 / 字母规则）")
    sb.add_argument("--summary", help="A6 产出的 summary.json（仅 status=confirmed 时才排除样本）")
    sb.add_argument("--stats", help="stats.json 输出路径（默认与 xlsx 同名）")
    sb.add_argument("-o", "--out", required=True, help="输出 xlsx 路径")
    sb.set_defaults(func=cmd_tables)

    # ---- A0 行业信息检索 ----
    si = sub.add_parser("industry-plan", help="A0 从 spec 生成行业检索任务清单（交给 LLM 联网搜）")
    si.add_argument("spec", help="A1 产出的 spec.json")
    si.add_argument("--topic", default="", help="调研主题（可选，默认从题干推断）")
    si.add_argument("-o", "--out", required=True, help="搜索计划 JSON 输出路径")
    si.set_defaults(func=cmd_industry_plan)

    sv = sub.add_parser("industry-validate", help="A0 校验/归一化 LLM 填回的行业简报")
    sv.add_argument("brief", help="LLM 填写的 industry_brief.json")
    sv.add_argument("spec", help="A1 产出的 spec.json")
    sv.add_argument("-o", "--out", required=True, help="归一化简报输出路径")
    sv.add_argument("--dist-out", help="导出 simulate 可直接用的 dist 配置 JSON")
    sv.set_defaults(func=cmd_industry_validate)

    sm = sub.add_parser("simulate", help="A-1 按逻辑+行业分布生成模拟数据（数字版+文字版）")
    sm.add_argument("spec", help="A1 产出的 spec.json")
    sm.add_argument("map", help="A2 产出的 map.json")
    sm.add_argument("-o", "--out", required=True, help="数字版 xlsx 输出路径")
    sm.add_argument("--out-text", help="文字版 xlsx 输出路径（默认与数字版同目录加 _文字版）")
    sm.add_argument("-n", "--n", type=int, default=100, help="生成样本数（默认 100）")
    sm.add_argument("--seed", type=int, default=20261209, help="随机种子（默认固定，可复现）")
    sm.add_argument("--dist", help="行业分布配置 JSON（industry-validate --dist-out 产出）")
    sm.add_argument("--meta", help="生成元信息 JSON 输出路径")
    sm.add_argument("--audit", action="store_true", help="生成后自动跑 A3/A4/A5 自检")
    sm.set_defaults(func=cmd_simulate)

    a = p.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
