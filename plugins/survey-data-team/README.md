# 问卷数据工程团（survey-data-team）

Team 型专家：把调研项目从问卷文件走到可交付的数据结论，覆盖 A1 解析、A2 对齐、A3–A5 质检、A6–A7 出表设计。

## 类型

Team 型（1 主理人 + 4 团员）

## 成员与能力状态

| 成员 ID | 名字 | 职责 | 状态 |
|---------|------|------|------|
| survey-data-team-team-lead | 齐贯之 | 编排调度、四道人工闸门 | 可用 |
| survey-contract-builder | 石立纲 | A1 问卷解析 → spec.json + 逻辑流程图 | 已实现（skill 5 适配器） |
| survey-data-aligner | 杜一准 | A2 数据对齐 → map.json + 冲突清单 | 已实现 |
| survey-quality-auditor | 甄慎行 | A3–A5 质检标记 | 已实现（logic-audit / missing-audit / text-audit） |
| survey-table-designer | 方知微 | A6–A7 表规格与检验设计 | 无专用工具，只出规格不出数值 |

**已知边界**：A1–A5 已实现代码工具；A6（汇总分级）与 A7（出表）无自动工具，只做规格设计与可执行脚本，禁止 LLM 心算统计值。用户需要的成品数值表，目前需按脚本自行执行。

**A3/A4/A5 产出统一 flag 结构**（A4/A5 多 `respondent`/`value` 字段），A6 汇总可直接消费：
`{id, stage, level, qid, rule, evidence, suggestion, locator, respondent, value}`

## 权威源优先级（全团铁律）

1. 题号 / 题型 / 显示与终止逻辑：平台题目表 + equation（编程语法）
2. 选项编码与标签：CODE 表
3. 数据：只验证权威源是否被正确执行，不反向覆盖
4. PDF / PDF转Excel：客户修改前版本，仅历史对照
5. 编程语法与 CODE 冲突：停下问用户，不选边

四道人工闸门：spec 确认 / map 确认 / CODE 冲突裁决 / 剔除名单确认。

## 内置 Skill

`skills/survey-assistant`：用户级 skill 的完整副本，含 A1–A5 全部脚本与样本。统一入口 `scripts/run.py`，产物落在用户当前项目目录。

## 使用示例

- 帮我解析这份问卷，梳理跳转逻辑并产出 spec.json 和流程图
- 用 CODE 表把这份数据对齐到 spec，列出冲突和漏题
- 检查这份数据的缺失、乱答和开放题，再设计交叉表与显著性检验

## 头像

`avatars/` 下 6 张（团队 + 5 成员），1024×1024 PNG，约 1.4–1.6MB/张。规范建议 512×512、≤500KB；当前环境缺图像处理库，未压缩，不影响使用。可手动替换。

## 安装与注册

专家目录：
```
C:\Users\ADMIN\.workbuddy\plugins\marketplaces\my-experts\plugins\survey-data-team\
```

注册命令：
```bash
python3 <expert-manager>/scripts/validate_expert.py <expert-dir>
python3 <expert-manager>/scripts/register_expert.py <expert-dir>
```

## 打包分享

```bash
python3 <expert-manager>/scripts/package_expert.py <expert-dir> <output-dir>
```
