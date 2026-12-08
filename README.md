# Expert-Group

WorkBuddy 专家团仓库。当前收录：**问卷数据工程团（survey-data-team）**。

> ⚠️ **本仓库为公开仓库**，`plugins/survey-data-team/skills/survey-assistant/references/samples/`
> 下含真实项目样例文件（问卷 docx、CODE 表、数据表、公司标准交叉分析表模板）。
> 这些文件仅用于解析器自测，请勿在未确认合规的前提下用于其他用途。

---

## 仓库结构

```
.
├── .codebuddy-plugin/
│   └── marketplace.json              ← 本地市场清单（WorkBuddy 靠它识别专家）
└── plugins/
    └── survey-data-team/
        ├── .codebuddy-plugin/plugin.json
        ├── agents/                   ← 5 个角色（1 主理人 + 4 团员）
        │   ├── survey-data-team-team-lead.md   齐贯之 · 调研数据交付总监（主理人）
        │   ├── survey-contract-builder.md      石立纲 · 问卷契约工程师
        │   ├── survey-data-aligner.md          杜一准 · 数据对齐分析师
        │   ├── survey-quality-auditor.md       甄慎行 · 数据质量稽查员
        │   └── survey-table-designer.md        方知微 · 统计出表设计师
        ├── avatars/
        ├── settings.json
        └── skills/survey-assistant/
            ├── SKILL.md
            ├── references/           ← 模板契约 + 配置样例 + samples
            └── scripts/              ← A1–A7 全部代码
```

---

## 安装到另一台机器

仓库根目录即 `my-experts` 市场目录，直接 clone 到 WorkBuddy 的 marketplaces 下：

```bash
# Windows
git clone https://github.com/LionSeng/Expert-Group.git "%USERPROFILE%\.workbuddy\plugins\marketplaces\my-experts"

# macOS / Linux
git clone https://github.com/LionSeng/Expert-Group.git ~/.workbuddy/plugins/marketplaces/my-experts
```

装 Python 依赖（Python 3.10+）：

```bash
pip install openpyxl python-docx xlrd pypdf chardet pdfplumber rapidfuzz
```

然后**完全退出并重开 WorkBuddy** → 专家中心 → 我的专家，应能看到「问卷数据工程团」。

### 专家没出现时的兜底

```bash
python <WorkBuddy安装目录>/resources/plugins/workbuddy-builtin/skills/expert-manager/scripts/register_expert.py \
  ~/.workbuddy/plugins/marketplaces/my-experts/plugins/survey-data-team
```

再重启一次。

### 验证

```bash
cd ~/.workbuddy/plugins/marketplaces/my-experts/plugins/survey-data-team/skills/survey-assistant/scripts
python run.py --help
```

能列出 A1–A7 全部子命令即安装成功。

---

## A1–A7 流水线

| 阶段 | 归属 | 代码模块 | 产出 |
|---|---|---|---|
| A1 解析 | 石立纲 | parse / platform / finalmd / pdf / pdfxlsx | `spec.json` + 逻辑流程图 |
| A2 对齐 | 杜一准 | `align.py` | `map.json` |
| A3 逻辑审核 | 甄慎行 | `logic_audit.py` | 问卷级 flag |
| A4 缺失一致性 | 甄慎行 | `missing_audit.py` | 样本级 flag |
| A5 文本行为 | 甄慎行 | `text_audit.py` | 样本级 flag |
| A6 汇总分级 | 齐贯之 | `summarize.py` | 剔除候选（`decision.status` 恒为 `pending`） |
| A7 出表 | 方知微 | `tables.py` | 交叉分析表 xlsx + `.stats.json` |

统一 flag 契约：`{id, stage, level, qid, rule, evidence, suggestion, locator, respondent, value}`。

---

## 开发流程

### 唯一真源

**只改 `plugins/survey-data-team/skills/survey-assistant/`。**
不要再另建用户级 `~/.workbuddy/skills/survey-assistant/` 副本——两边并存必然漂移。

### 改完必走三步

```bash
# 1) 校验
python <expert-manager>/scripts/validate_expert.py plugins/survey-data-team
# 2) 注册（任何字段改动都要重跑）
python <expert-manager>/scripts/register_expert.py plugins/survey-data-team
# 3) 打包（需要分发 zip 时）
python <expert-manager>/scripts/package_expert.py plugins/survey-data-team <输出目录>
```

### 两条铁律

1. 读数据一律走 `readers.read_any`，**禁止 openpyxl `read_only=True`**
   —— 平台导出常缺 dimension，只读模式会把 139 列读成 1 列。
2. 文字版与数字版列名不同但同序，双版对照必须按 `col_index` 位置，不能按列名。

---

## 当前未解决的待办

| 待办 | 状态 |
|---|---|
| 显著性字母大小写规则 | 无法从模板复现（大写 143 / 小写 33，合并方差两比例 z 检验重算后 p 值区间重叠）。确认前 `letter_rule` 保持 `null`，只输出 z 与 p，**不生成任何字母** |
| DP 表 | 无代码 |
| A6 剔除名单 | 42 个候选待人工裁决 |

---

## 权威源优先级

1. 题号 / 题型 / 显示与终止逻辑 → **平台题目导出表 + equation 逻辑表（编程语法）**
2. 选项编码与标签 → **CODE 表**
3. PDF spec → 客户修改前版本，**仅历史对照，不得作为裁决依据**
4. 数据 → 只用于验证权威源是否被正确执行，**不反向覆盖**

编程语法与 CODE 冲突时，停下问人，不自动选边。
