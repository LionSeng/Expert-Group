# 问卷数据助手 · A1 解析 / A2 对齐 / A3 逻辑审核 / A4 缺失一致性 / A5 文本行为质检

把问卷源文件变成一份**可复用的结构化契约**（spec.json），把数据表对齐到这份契约上，
再逐层审核：逻辑结构是否自洽（A3）、缺失与逻辑一致性是否成立（A4）、文本与作答行为是否异常（A5）。
后续交叉表、显著性检验都只读 spec 和 map，不再回头读原始问卷。

## 装

```bash
pip install -r requirements.txt
```

`.doc` 老格式需要本机装有 Microsoft Word（走 COM 转换）或 LibreOffice；没有的话先把文件另存为 `.docx`。

## 用

```bash
# A1 解析客户确认的最终版逻辑标注 Markdown（优先级最高）
python -m survey_assistant finalmd 最终版_逻辑标注.md -o out --stem 项目名

# A1 解析问卷（自由文本 / docx / 结构化模板）
python -m survey_assistant parse 问卷.docx -o out --stem 项目名

# A1 解析问卷平台导出（题目导出表 + 逻辑方程式表）
python -m survey_assistant platform 题目导出数据.xlsx \
  --eq 逻辑方程式表.xlsx --pipe-hints 引用补录.json \
  -o out --stem 项目名

# A1 解析原始 PDF 问卷（坐标还原）——仅作历史对照，非最终权威源
python -m survey_assistant pdf 原始问卷.pdf -o out --stem 项目名

# 同一适配器的 Excel 分支：PDF 转出的 xlsx（仅在拿不到 PDF 时用）
python -m survey_assistant pdfxlsx 转换产物.xlsx -o out --stem 对照名

# A2 数据对齐
python -m survey_assistant align out/项目名_spec.json 数据.xlsx --code CODE.xlsx -o out/项目名_map.json

# A3 逻辑审核（只读 spec，产出结构冲突 flag）
python -m survey_assistant logic-audit out/项目名_spec.json -o out/项目名_a3_flags.json

# A4 缺失与逻辑一致性（spec + map + 数据，产出样本级 flag）
python -m survey_assistant missing-audit out/项目名_spec.json out/项目名_map.json 数字版.xlsx -o out/a4_flags.json

# A5 文本与行为质检（可选 --text-data 做双版交叉验证）
python -m survey_assistant text-audit out/项目名_spec.json out/项目名_map.json 数字版.xlsx \
  --text-data 文字版.xlsx -o out/a5_flags.json
```

`--eq` 强烈建议传：平台的显示/终止逻辑不在题目文本里，全在这张表。
`--pipe-hints` 用于补录「关联上题选中项」这类**导出文件里不存在**的引用关系，格式：

```json
{"source": "来源说明（如：平台截图，需人工确认）",
 "links": [{"q": "Q4bx", "source": "Q4b"}]}
```

来源不是导出文件时，工具会逐条标注「需人工确认」，不会自动认定为事实。

产出：

| 文件 | 内容 |
|---|---|
| `*_spec.json` | 题目结构：题号、题型、选项、必答、矩阵行列、三类逻辑 |
| `*_logic.html` | 自包含流程图 + 逻辑规则表 + 题目清单 + 待确认 + 未归属行（双击打开核对） |
| `*_logic.mmd` | Mermaid 流程图源码 |
| `map.json` | 列↔题映射、系统变量、未归属列、缺列题、编码标签、CODE 冲突 |
| `*_a3_flags.json` | A3 结构冲突：悬空引用/目标、自引用、编码越界、前向依赖；统一 flag 结构供 A6 汇总 |
| `*_a3_flags_report.html` | A3 单文件报告（硬冲突红 / 软提醒黄） |
| `a4_flags.json` | A4 样本级 flag：应展示却未答、不应展示却有答、多选零选、超限选、选项级显示违规、引用题越界、排他项共存、终止后继续作答、状态非完成、ID 重复 |
| `a5_flags.json` | A5 样本级 flag：文本相似度 >0.9 判重、极短/无意义文本、选了其他却无文本、时长过短、选项多但时长短、直线作答、双版取值不一致 |

A4/A5 的 flag 比 A3 多 `respondent` / `value` 两个字段。样本级 flag 可能上千条，
HTML 报告只列前 800 条，全量看 JSON。

## 支持的输入

| 格式 | 说明 |
|---|---|
| 最终版逻辑标注 Markdown | `finalmd` 命令：客户确认版（编程语法 + CODE 汇总），附录 C 修正 equation、附录 D 级联题，自检 9 项；优先级最高 |
| 原始 PDF 问卷 | `pdf` 命令：用 pypdf 文本片段坐标还原阅读顺序，解决双栏问卷「题干全在页首、选项全在页尾」的错乱 |
| PDF 转出的 xlsx | `pdfxlsx` 命令：合并单元格多列布局还原；**仅作对照，不作权威源** |
| 平台题目导出表 | `platform` 命令：4 列（题型标签 / 题号或选项码 / 文本 / 备注），题型由 A 列【】声明 |
| 平台逻辑方程式表 | `platform --eq`：条件（布尔表达式 `Q2_1==true \|\| ...`）/ 动作 / 结果 |
| `.docx` | 段落 + 表格（表格按矩阵题处理） |
| `.doc` | 经 Word COM 或 LibreOffice 转换 |
| `.xlsx` / `.xlsm` | 多 sheet 全部读取；识别「题号/题干/题型/选项/逻辑」表头的结构化模板 |
| `.xls` / `.et` | 同上 |
| `.csv` / `.tsv` | 自动探测编码与分隔符 |
| `.pdf` | `pdf` 命令走 pypdf 坐标还原；`parse` 命令的 pdfplumber 路径需另装依赖 |
| `.txt` / `.md` | 自由文本 |

## 识别的逻辑类型

| 类型 | 写法示例 | 解析结果 |
|---|---|---|
| 跳转 | `Q1=2 终止访问`、`Q1选1跳至Q5`、`Q1=1→Q5` | kind=skip，target=END 或题号 |
| 出示 | `仅当 Q2=1,2,3 时出示`、`S1=1 出示 Q7` | kind=display，target=被出示题 |
| 引用 | `【引用Q2所选品牌】`、`带入Q3答案` | kind=pipe，source=取值题 |

条件表达式统一成 `{q, op, values}`。`Q1=1-3` 会展开成 `1,2,3`；`Q1选「男」` 这类中文标签条件也能识别。

## 三个人工闸门

1. **spec 确认**：`parse` 之后必须看 `*_logic.html` 的「待人工确认」和「未归属行」，确认题号、题型、逻辑都对。
2. **map 确认**：`align` 之后看「未归属的列」和「数据缺列的题」。
3. **CODE 冲突**：若冲突来自 PDF，直接弃用 PDF；若编程语法与 CODE 互相冲突，停下问用户，不自动选边。

## 目录

```
survey_assistant/
  spec.py       契约数据模型
  readers.py    多格式读取
  parse.py      题目结构化（结构化表格 / 自由文本两条路径）
  platform.py   平台导出适配器（题目表 + 逻辑方程式表 + 布尔表达式解析）
  pdfxlsx.py    原始 PDF / PDF转Excel 适配器（坐标还原 + 「者展示」条件句式）
  logic.py      跳转 / 出示 / 引用抽取
  flowchart.py  Mermaid + 自包含 HTML 流程图
  align.py      数据对齐
  dataio.py     数据加载层（列归属、编码归一化、时长解析、按位置取数）
  logic_audit.py  A3 逻辑审核
  missing_audit.py A4 缺失与逻辑一致性（含 expr 逐样本求值）
  text_audit.py   A5 文本与行为质检（含双版交叉验证）
  cli.py        命令行
tests/make_samples.py       生成测试样本
tests/make_diff_report.py   双源对照报告（PDF vs Excel 转换产物，均仅历史对照）
```

## 已知边界

- **客户修改后的编程语法与 CODE 是权威源**：题号/题型/显示逻辑以平台题目表 + equation 表为准；编码/标签以 CODE 表为准。PDF 与 PDF 转 Excel 通常是客户修改前的版本或转换产物，只作历史对照，不能裁决编码冲突。只有拿不到编程语法/CODE 时才用 PDF，并标注待确认。实测 PDF 转 Excel 会静默丢整题（Q6）、把选项并进上一题（Q5 12→17）、改题号大小写（Q2a→Q2A）、截断显示条件（Q13 丢 Q6 分支）且不报错。
- 原始 PDF 需文字可选中（有 ToUnicode 映射）。扫描版图片 PDF 走 OCR，本工具不支持。
- `pdf` 命令依赖 `pypdf`；`parse` 命令的 PDF 路径依赖 `pdfplumber`（本机代理不稳时可能装不上）。
- 自由文本解析依赖题号与选项标记的常规写法。题号缺失、选项无标记、选项与题干挤在同一行的问卷，会落到「未归属行」，需要人工补 spec。
- 矩阵题若既无表格也无对齐的空格分隔，列标签会缺失并给出警告。
- 题型识别是关键词 + 结构启发式，`unknown` 题型必须人工确认。
- `parse` 不做语义判断：题干里写错的条件表达式（如指向不存在的题号）只会报警告，不会自动修正。
- **A4/A5 只算可判定的硬规则**。缺失是否合理、排他项是否真排他、乱答文本是否有意义，都必须人工复核；
  代码给的是候选清单，不是最终剔除名单。
- A5 时长下限按「题数 × 3 秒」计算（`MIN_SECONDS_PER_QUESTION`）。问卷题量差异大时该阈值偏严或偏松，
  需按项目调整常量后重跑。
- A5 双版交叉验证按**列位置**而非列名对照（文字版列名是「题号_题干_题型」）。两版列数不同则跳过并提示。
