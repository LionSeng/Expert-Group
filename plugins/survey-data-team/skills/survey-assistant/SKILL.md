---
name: survey-assistant
description: 问卷数据助手 A0/A-1/A1–A7。A0 联网检索行业信息并产出带来源的行业简报；A-1 按问卷逻辑与行业分布生成可复现的模拟数据（数字版+文字版，附 A3–A5 自检）；A1 解析问卷源文件为结构化 spec.json 与逻辑流程图；A2 把数据表对齐到 spec 产出 map.json；A3–A5 做逻辑审核、缺失一致性与文本行为质检；A6 汇总分级出剔除名单候选；A7 按公司标准模板出交叉分析表。当用户提到"读问卷""梳理问卷逻辑""问卷解析""跳转逻辑/出示逻辑/引用逻辑""关联上题选中项""问卷和数据对齐""CODE 表核对""数据质检""缺失值检查""乱答""开放题质检""答题时长异常""剔除名单""出交叉表""交叉分析表""显著性检验""行业信息""行业报告""查行业数据""模拟数据""造测试数据""生成假数据""问卷数据助手"时使用。
agent_created: true
---

# 问卷数据助手（A0 行业检索 / A-1 模拟数据 / A1 解析 / A2 对齐 / A3 逻辑审核 / A4 缺失一致性 / A5 文本行为 / A6 汇总分级 / A7 出表）

**用户级 skill，所有项目通用。** 工具代码随本包分发，不依赖任何工作区目录。

## 定位与安装

```
SKILL_DIR = 本 SKILL.md 所在目录
Windows:   C:/Users/ADMIN/.workbuddy/skills/survey-assistant
```

| 路径 | 内容 |
|---|---|
| `scripts/run.py` | 统一入口（自动把 `scripts/` 加进 sys.path） |
| `scripts/survey_assistant/` | 15 个 .py：CLI、解析、逻辑、流程图、对齐、读取层、数据模型、A3–A7 |
| `scripts/requirements.txt` | 依赖清单（pypdf / openpyxl / xlrd / python-docx / pandas / chardet / rapidfuzz） |
| `scripts/tests/` | 样本生成器、双源对照报告生成器 |
| `references/README.md` | 开发文档 |
| `references/crosstab_template.md` | **公司标准交叉分析表版式契约（A7 唯一出表标准）** |
| `references/crosstab_config.example.json` | A7 出表配置样例（列分组 / 行题目 / 字母规则） |
| `references/samples/` | 4 种格式测试问卷 + 数据/CODE 样本 + 公司标准交叉分析表模板.xlsx |
| `references/pipe_hints.example.json` | 引用关系补录模板 |

原开发副本 `D:/software/workdaddy/workbuddy/2026-12-07-15-31-43/survey_assistant` 保留作参考，**不要再引用它**，那个工作区可能被清理。

## 铁律

1. **不要 `cd` 到 SKILL_DIR 执行。** 保持在用户当前项目目录，`-o` 的产物才会落在正确的项目里。用绝对路径 `-o "$(pwd)/out"` 最保险；`cd` 过去会把产物写进 skill 包、多个项目互相覆盖。
2. **数值一律代码算，不许心算。** 缺失率、编码映射、列数统计全部来自工具输出。
3. **由编程语法 + CODE 生成的 spec.json 是唯一事实源。** 后续任何环节都不许重新读原始问卷文件；PDF 生成的 spec 只能当历史对照。
4. **三个人工闸门必须停下来问用户**：spec 确认、map 确认、编程语法与 CODE 互相冲突时的裁决。PDF 与权威源不一致不算冲突，直接弃用 PDF。
5. **客户修改后的编程语法 + CODE 是权威；PDF 一律降级。** 题号/题型/显示逻辑看平台题目导出表 + equation 表；编码与标签看 CODE 表；原始 PDF 与 PDF 转 Excel 只作历史对照。实测转换产物会静默丢整题、串选项、改题号大小写、截断显示条件，且不报错。

## 统一调用方式

先设一次变量，之后所有命令都用 `python "$RUN"`：

```bash
RUN="<SKILL_DIR>/scripts/run.py"       # 执行时替换为真实绝对路径
python "$RUN" --help                    # 查看全部子命令
```

十三个子命令：`check`（★ 一次体检）/ `industry-plan` / `industry-validate`（A0）/ `simulate`（A-1）/ `platform` / `finalmd` / `pdf` / `pdfxlsx` / `parse` / `align` / `logic-audit`（A3）/ `missing-audit`（A4）/ `text-audit`（A5）/ `summarize`（A6）/ `tables`（A7）。

## A0 行业检索 + A-1 模拟数据（新增）

**A0 分两半，职责不能混**：代码不联网，只生成检索计划 + 校验简报；**联网搜索由 LLM 用 WebSearch/WebFetch 执行**。任何没有 `source_url` 和 `evidence` 的分布建议一律拒绝采信，这条是硬契约。

```bash
# 1) 从 spec 生成检索计划（告诉 LLM 该搜什么、每题要什么分布证据）
python "$RUN" industry-plan "<spec.json>" -o "<out>/industry_plan.json"

# 2) LLM 按计划联网搜，把带来源的发现写成 industry_brief.json，然后校验
python "$RUN" industry-validate "<brief.json>" "<spec.json>" \
  -o "<out>/brief_norm.json" --dist-out "<out>/industry_dist.json"

# 3) 按逻辑 + 行业分布生成模拟数据（数字版 + 文字版）
python "$RUN" simulate "<spec.json>" "<map.json>" -o "<out>/模拟数据.xlsx" \
  -n 300 --seed 20261209 --dist "<out>/industry_dist.json" --audit
```

**industry_brief.json 契约**（每条 finding 必须有来源）：
```json
{"meta":{"topic":"...","generated_at":"..."},"findings":[
  {"qid":"S3","claim":"一句话结论","distribution":{"1":0.14,"2":0.28},
   "source_url":"https://...","source_title":"...","captured_at":"2026-12-09",
   "evidence":"原文摘录（≤200字）"}]}
```

**simulate 铁律**：
- 真执行问卷逻辑：display / skip（含 END 终止）/ option_code 选项级 / max_choices / 排他项 / pipe 引用；命中终止的样本"不计入结果"，直接重抽。
- 固定 `--seed` 完全可复现（同 seed 两次输出逐格一致，已验证）。
- 分布优先取行业简报（带来源），未覆盖题目用默认先验。
- 输出列结构完全对齐 map.json；数字版写编码、文字版写标签（与 A5 同口径）。
- `--audit` 自动跑 A3/A4/A5，**硬冲突必须为 0** 才算合格，否则不许交付。
- 口径不同的数据（如个人收入 vs 家庭收入）必须在 evidence 里声明，不可硬套。

**★ 数据体检（推荐，一条命令跑完 A3+A4+A5+A6）**：
```bash
python "$RUN" check "<spec.json>" "<map.json>" "<数字版数据.xlsx>" \
  --text-data "<文字版数据.xlsx>" -o "<输出目录>/体检报告"
```
产出 `体检报告.html`（给用户看）+ `体检报告.json`（全量）。
报告特点：
- **按问题类型组织**（问卷本身 / 该答没答 / 作答行为 / 开放题 / 数据文件），不按 A3/A4/A5 阶段
- **全部说人话**：内部规则码翻译成白话标题 +「这是什么」+「你该做什么」；
  选项编码换成选项文字；列名换成题干
- 顶部直接给结论：多少样本建议剔除、多少建议复核、分别为什么
- 样本编号清单可直接复制去过滤数据
- 数据文件读错（列数不符、双行表头）时**中止并说明原因**，不产出误报

**A3 逻辑审核**（只读 spec，不读数据，仅在要单独看问卷结构时用）：
```bash
python "$RUN" logic-audit "<spec.json>" -o "<输出目录>/a3_flags.json"
```
产出 `a3_flags.json`（统一 flag：`id/stage/level/qid/rule/evidence/suggestion/locator`）与同名 `_report.html`。
代码只判结构硬冲突（悬空引用/目标、自引用、编码越界、前向依赖、选项级显示越界）；
语义自洽（条件是否讲得通）必须交团员复核，不得由代码下结论。
筛选题「本题选X→END」是合法终止模式，不算自引用。

**A4 缺失与逻辑一致性**（spec + map + 数据）：
```bash
python "$RUN" missing-audit "<spec.json>" "<map.json>" "<数字版数据.xlsx>" -o "<输出目录>/a4_flags.json"
```
用 spec 的 `expr` 逐样本求值，判 10 类：应展示却未答、不应展示却有答、多选零选、超 max_choices、
选项级显示违规、引用题取值不在来源题选中项内、排他项共存、终止后继续作答、答题状态非完成、答题ID 重复。
flag 比 A3 多 `respondent` / `value` 两字段。样本级 flag 可能上千条，HTML 报告只列前 800 条，全量看 JSON。

**A5 文本与行为质检**（spec + map + 数据，可选文字版）：
```bash
python "$RUN" text-audit "<spec.json>" "<map.json>" "<数字版数据.xlsx>" \
  --text-data "<文字版数据.xlsx>" -o "<输出目录>/a5_flags.json"
```
文本类（需要开放文本列，全空则自动跳过）：相似度 >0.9 判重、极短、无意义文本、选了其他却无文本。
行为类（不依赖文本，任何问卷都能跑）：答题时长低于「题数 × 3 秒」下限、多选选得多但时长短、直线作答。
传 `--text-data` 时做双版交叉验证：**文字版列名是「题号_题干_题型」，与数字版不同名但同序，
必须按列位置（`col_index`）对照，不能按列名**；用 `value_labels` 把数字版编码翻译成文字后逐格比对。

依赖装在全局 Python 环境，跨项目不用重装。若报缺库：`python -m pip install -r "<SKILL_DIR>/scripts/requirements.txt"`。

## A1 解析问卷

先判断来源类型，选错命令会解析出 0 题。

**A. 问卷平台导出（题目导出数据.xlsx + equation 逻辑表）→ 用 `platform`**

```bash
python "$RUN" platform "<题目导出表.xlsx>" \
  --eq "<逻辑方程式表.xlsx>" \
  --pipe-hints "<引用补录.json>" \
  -o "$(pwd)/out" --stem 项目名
```

判断依据：题目表是 4 列（A列【单选题】等题型标签 / B列题号或 "1.0" 选项码 / C列文本 / D列备注）；逻辑表是 3 列（条件 / 动作 / 结果），条件形如 `Q2_1==true || Q2_2==true`。

- `--eq` 必须传。平台的显示/终止逻辑**不在题干里**，只在这张表。不传会漏掉全部显示逻辑。
- 工具会自动交叉核对：条件引用的题号与选项码是否存在、显示目标题是否存在、哪些题在逻辑表里完全没出现。**这几条要原样汇报给用户。**
- 「关联[Q4b]选中项」这类引用题，导出表里只有题干没有选项、也没有来源关系。若用户给了平台截图，把关系写进 `--pipe-hints` JSON（模板见 `references/pipe_hints.example.json`）并标注来源，工具会逐条标「需人工确认」；**不许自动推断成事实**。
- 选项级显示（如结果列出现 `Q2b_6`）会单独告警，A2 对齐和 A3 逻辑审核必须单独处理。

**A2. 客户确认的最终版逻辑标注 Markdown → 用 `finalmd`（优先级最高）**

```bash
python "$RUN" finalmd "<最终版_逻辑标注.md>" -o "$(pwd)/out" --stem 项目名
```

- 这类文件是「编程语法 + CODE」的人工汇总版，优先级高于平台原始导出，更高于 PDF。若同时拿到 docx，直接用同名 `.md`；没有 md 时先从 docx 导出。
- 逻辑以**附录 C 修正版 equation 表**为准；逐题「逻辑标注」区块用于必答、选项来源（关联引用题）和备注；附录 D 用于 S2c 级联题。
- 工具自检 9 项：Q7b 第 6 项、Q6b、S3、Q4bx←Q4b、Q7ax←Q7a、Q7cx←Q7c、Q11 最多选 3 项、Q2b 选项级规则、Q13 含 Q6b。任何一项失败都会进 `warnings`，必须人工核对。

**B. 自由文本 / docx / 结构化模板 → 用 `parse`**

```bash
python "$RUN" parse "<问卷文件>" -o "$(pwd)/out" --stem 项目名
```

**C. 原始 PDF 问卷（客户修改前的设计稿 / 内部评审版）→ 仅作历史对照**

```bash
python "$RUN" pdf "<原始问卷.pdf>" -o "$(pwd)/out" --stem 项目名
# 只有 PDF 转出的 xlsx（拿不到原始 PDF）时：
python "$RUN" pdfxlsx "<转换产物.xlsx>" -o "$(pwd)/out" --stem 对照名
```

- 用户已给平台导出/CODE 时，**不要用 PDF 产出最终 spec**；PDF 只用于比对「修改前 vs 修改后」。差异不进入裁决，也不据此改 CODE。
- 只有拿不到编程语法/CODE 时，才用 PDF 解析结果作 spec，并逐条标注来源与待确认。

判断依据：题号写成 `Q4a｜标题`，显示逻辑是独立行 `Q3选择"很愿意／比较愿意"者展示 · 单选`，选项用 `□` 标记。

- 用 pypdf 文本片段坐标还原阅读顺序。双栏 PDF 直接 `extract_text()` 会把题干全排到页首、选项全排到页尾，必须走坐标还原。
- 条件会翻译成结构化 `expr`（AND/OR 树），中文标签映射到选项编码；映射不到或简写模糊匹配会进「待人工确认」，**必须原样汇报**。
- `pdfxlsx` 只作对照。双源都跑完后，在项目目录执行 `python "<SKILL_DIR>/scripts/tests/make_diff_report.py"` 生成 `out/echo_diff.html`，重点看「丢题 / 串选项 / 条件被截断」。该脚本读的是相对当前目录的 `out/echo_pdf_spec.json` 和 `out/echo_xlsx_spec.json`，stem 必须是 `echo_pdf` / `echo_xlsx`。

产出 `<项目名>_spec.json`、`<项目名>_logic.html`、`<项目名>_logic.mmd`。

**解析完必须做**：打开 `_logic.html`，逐条核对「待人工确认」和「未归属行」，然后向用户汇报：
- 题目数、题型分布
- 三类逻辑各多少条
- 有几条待确认、几行未归属

不要替用户决定未归属行该归到哪道题。

## A2 数据对齐

```bash
python "$RUN" align "<spec.json>" "<数据文件>" --code "<CODE表>" -o "$(pwd)/out/map.json"
```

`--code` 可省，但省了就失去编码交叉核对能力——只要有 CODE 表就必须传。

CODE 表兼容两种格式：经典三列（变量名/编码/标签）；平台导出（A 列题目标识 `(必答)Q1`，随后「选项编码/选项内容」子表，编码 `1.0` 会归一化为 `1`）。同一题号出现两次（多选版+单选版，编码相同）会合并。

**对齐完必须做**：向用户汇报五件事
1. 数据行数、列总数、已归属列数、系统变量列数、未归属列数
2. 系统变量列——这些不进 QC 的题目统计
3. 数据里找不到列的题 + 未归属的列（逐条列）
4. `code_only_questions`：CODE 有但 spec 无 → 通常是 A1 漏题或引用题，需回补 spec
5. `code_conflicts` 全部条目——**逐条列出，不许概括**；`cascade_notes` 单独报，不算冲突

**权威源与裁定顺序（用户已确认：PDF 是客户修改前版本）**
1. 题号/题型/显示与终止逻辑：平台题目导出表 + equation 表（编程语法）。
2. 选项编码/标签：CODE 表。
3. 数据（数字版/文字版）：只验证权威源是否被正确执行，不反向覆盖。
4. PDF / PDF 转 Excel：历史对照，差异只记录；不据此改 CODE 或 spec。

此前「实际数据 > CODE 表 > spec」口径作废。历史案例 Q7b 的「PDF 漏项」不再参与裁决，一律按编程语法 + CODE 处理。编程语法与 CODE 互相冲突时停下问用户，不自动选边。

**规范题号大小写**：CODE 题号保留原样（`Q4b` ≠ `Q4B`），比较时先精确匹配、再 upper 兜底，不要一上来就 upper（会把 24 个题号全报成不存在）。标签比较走 NFKC 归一化（`⺟/⽤/⽆` 等康熙部首兼容字符要与 `母/用/无` 视为同一）。

## A6 汇总分级（剔除名单候选）

```bash
python "$RUN" summarize "<a3_flags.json>" "<a4_flags.json>" "<a5_flags.json>" -o "<输出目录>/a6_summary.json"
```

合并三份 flag，按 respondent 聚合（命中数 / 级别 / 规则种类 / 涉及题号），分层：
`hard ≥ 1` → `reject_candidate`；`soft ≥ 3` → `review_high`（重点复核）；
`soft 1–2` → `review`。A3 问卷级 flag 单独列出，不影响样本去留。
样本级 flag 按 `(respondent, stage, rule, qid)` 去重；**问卷级 flag 不去重**
（A3 多条 spec_warning 的 rule 与 qid 相同，只有 evidence 不同）。

**代码不判定剔除。** `decision.status` 恒为 `pending`；只有用户改成 `confirmed`
并填好 `decision.reject`，A7 才会排除样本。软提醒叠加只升级为「重点复核」，不自动剔除。

## A7 出表（公司标准模板）

```bash
python "$RUN" tables "<spec.json>" "<map.json>" "<数字版数据.xlsx>" \
  --config "<出表配置.json>" --summary "<a6_summary.json>" \
  -o "<输出目录>/交叉分析表.xlsx"
```

配置样例见 `references/crosstab_config.example.json`：`column_groups` 定列（同名连续列合并为
一个一级分组，组内独立从 (A) 编号并只做组内比较）、`rows` 定出哪些题、`letter_rule` 定字母规则。
`total` 列自动生成，不用配。`base_mode` 默认 `shown`（按显示逻辑算 base），可改 `answered`。

同时产出 `<输出名>.stats.json`，含每格计数、百分比、每对列的 z 值与 p 值。

**数值口径**：选项标签以 **CODE 表**为准（权威源优先级：CODE > spec），选项顺序按 spec；
base 按该列「应展示」人数算；多选题 base = 有作答人数。

## A7 出表版式（公司标准模板，强制）

出交叉表**必须**遵守 `references/crosstab_template.md`，样本见 `references/samples/公司标准交叉分析表模板.xlsx`。
任何与该规格不一致的输出都算错。九条硬约束：

1. **sheet 顺序固定**：目录 → 显著性 → 百分比 → 频数。
2. **显著性表整表写文本**（如 `45.9%\nB`），百分比/频数写**数值 + 数字格式**。写反会丢字母。
   文本格仍要挂数字格式串（`###0` / `###0.0%`），与模板一致。
3. **数字格式**：百分比 `###0.0%`（`xx.x%`，带百分号）、计数 `###0`（**无千分位**）、均值 `###0.00`。
   **显著性文本的百分比必须用 `Decimal` + `ROUND_HALF_UP`**——Python `f"{x:.1f}"` 是银行家舍入，
   遇 `.x5` 边界会与 Excel 显示差 0.1pp（实测 12 处）。
4. **口径标注只有三个**：`total`（列头小写）/ `base`（行头小写）/ `Mean`（行头首字母大写）。
   模板全文**不存在**「样本量」「百分比」「基数」「Total」——写这些即错。
5. **显著性字母写在同一单元格第二行**，半角空格分隔、升序；字母出现在**比例较高**的一侧，
   指向比例较低的那一列；**只在同一一级分组内部比较**。含字母的格子 `wrapText=true`；
   **显著性表全部选项行**行高 42.67px（不只含字母的行）。
6. **块结构**：每题一块、块间空一行；A 列题目纵向合并（**不含 Mean 行**）、B 列选项；
   块起始行按公式推算（显著性表头 3 行、百分比/频数 2 行），**不许写死行号**；
   分组列数按实际项目算合并区间，**不许固定 D:J / K:L**。
7. **样式常量**：数据区宋体 9pt（表头加粗）；表头填充 `#C5D9F1`；
   所有数据/表头单元格四边 SOLID `#003399`；列宽 A/B=132px、C–L=106px；
   A/B 列左对齐顶对齐，数据区居中。`—返回目录`：**宋体 11pt 链接蓝 `#0000FF`、只画外框边框**。
   目录页：全部宋体 11pt；A1 灰底 `#808080` + 白字、居中不换行；序号链接蓝；**行高不设**。
   百分比/频数块间空行**不设行高**（显著性空行 64px）。
8. **不生成图表、条件格式、公式**（模板里一个都没有）。
9. **超链接必须重建**：原模板所有链接已悬空（目标 sheet_id 000005–000022 在簿中不存在）。

**显著性字母按 SPSS 标准规则生成（默认启用）。** 依据 IBM SPSS Statistics 定制表
「检验统计」选项卡：大写 = p ≤ 较小水平（默认 `upper=0.05`），小写 = p ≤ 较大水平
（默认 `lower=0.10`），默认 Bonferroni 校正（p × 组内比较对数）。
配置 `letter_rule` 可覆盖；显式设 `null` 才关闭字母、只输出 z 与 p。
**案例 Excel 的字母分布不作为标准**，不要为了复现它反推阈值。

## 与其他已有 skill 的关系（不冲突，是上下游）

| skill | 位置 | 与本工具关系 |
|---|---|---|
| `survey-logic-generator` | 生成平台方程式逻辑表 | 本工具 `platform --eq` 读它产出的表 |
| `questionnaire-data-check` | A3 逻辑审核 | 读本工具产出的 spec + map |
| `confirmit-quota-remaining` | A4 配额 | 同上 |
| `crosstab-spec-reproducer` | A7 交叉表复刻 | 同上 |
| `问卷分析助手` | 通用分析 | frontmatter 为 `{}` 缺 description，自动触发可能失效 |

## 汇报口径

- 结论先行：先给"能不能继续"，再给细节。
- 待确认项用清单，不用叙述。
- 不要把"未归属"自动归类成"应该没问题"。
- 工具跑失败就报失败原因，不要用推测补结果。

## 常见坑

| 现象 | 原因 | 处理 |
|---|---|---|
| 解析 xlsx 只得到 1 列 / 0 题 | 平台导出缺 dimension，`read_only=True` 误判 | 已修：`read_xlsx` 用普通模式；若重现检查 readers.py |
| 报几十条「CODE 表里的 XX 在问卷中不存在」 | 题号被 upper，或康熙部首字符差异 | 已修：保留原大小写 + NFKC 标签归一化 |
| 报几百条级联题编码冲突 | 级联题 CODE 列全部省市、spec 只有占位项 | 已修：归入 `cascade_notes`，不算冲突 |
| `No module named survey_assistant` | 直接 `python -m survey_assistant` 却没设 PYTHONPATH | 一律走 `python "$RUN"`，别用 `-m` |
| 产物没落在当前项目 | 误 `cd` 到 SKILL_DIR，或 `-o` 用了相对路径 | 回到项目目录，`-o "$(pwd)/out"` |
| 解析出 0 道题 | 用 `parse` 跑了平台导出表 | 改用 `platform`，并传 `--eq` |
| 题目全是 matrix / 逻辑只剩 1 条 | 用 `parse` 跑了 PDF 转出的 xlsx，或来源不是平台导出 | 优先用 `platform --eq`；拿不到编程语法时才用 `pdf`/`pdfxlsx` 作对照 |
| 少了一道核心题、上一题选项变多 | PDF 转 Excel 丢了题号行，其选项被并进上一题 | 按平台题目表 + CODE 回补；PDF/转换产物只作对照 |
| 显示逻辑「无条件」但原文有条件 | 来源题整题丢失或标签写法不同 | 看待确认清单；用 `make_diff_report.py` 查「条件被截断」 |
| 解析出 0 道题 | 源文件是扫描版 PDF 或纯图片 | 让用户给可复制文本的版本 |
| 题号少了几个 | 题号带双字母后缀（Q4bx / Q7ax）被旧正则漏掉 | `platform` 已支持；`parse` 路径仍需人工补 |
| 显示逻辑全丢 | 只传了题目表，没传 equation 表 | 补 `--eq`，重新跑 `platform` |
| 大量行未归属 | 选项没有标记（1./A./①） | 让用户确认是否改用结构化 Excel 模板 |
| 矩阵题列标签缺失 | 表格结构不规整 | 人工补 spec |
| 多选题列数少于选项数 | 平台用了其他编码方式 | 看 `needs_review`，人工确认 |
| CODE 与 PDF 不一致 | PDF 是客户修改前版本 | 以编程语法 + CODE 为准，PDF 只作历史对照 |
| CODE 与平台导出不一致 | 两个修改后来源仍冲突 | 停下问用户，不自动选边；保留两份证据 |
| A4 报一堆「排他项冲突」但选项其实不排他 | 关键词用了「目前没有」这类片段，误伤「目前没有明确需要…」 | 已修：`EXCLUSIVE_WEAK` 只用完整短语；新增关键词前先核真实选项标签 |
| A4 报「选了其他却无文本」但问卷没有其他开放列 | other 文本列全空 | 属真实情况：列存在但无人填，看 flag 确认 |
| A5 报「文字版无法对照」 | 按列名匹配，而文字版列名带题干 | 已修：按 `col_index` 位置对照 |
| A5 时长 flag 数量异常多 | 下限按「题数 × 3 秒」算，问卷题多时偏严 | 阈值是 `MIN_SECONDS_PER_QUESTION` 常量，需按问卷长度调整后重跑 |
| 出表用了「样本量/基数/Total」字样 | 没读 `crosstab_template.md` | 模板只有 `total`/`base`/`Mean` 三个口径标注，改掉 |
| 显著性表字母丢失 | 写了数值而非文本 | 显著性表整表必须写字符串 |
| 交叉表行号错位 | 写死了行号 | 按「表头行数 + base + 选项数 + Mean + 空行」推算 |
| 显著性表与百分比表同一格差 0.1pp | 文本用 `f"{x:.1f}"`（银行家舍入） | 改用 `Decimal` + `ROUND_HALF_UP` |
| 「—返回目录」没边框 | 先写边框后设超链接，链接样式覆盖了边框 | `_link` 之后再写字体/边框/对齐 |
| A6 把多条 spec_warning 合并成一条 | 去重键含 qid/rule，问卷级 flag 撞键 | 问卷级（无 respondent）不去重 |
