"""规则白话词典：把内部规则码翻译成用户能直接看懂的话。

**为什么存在这个模块**：A3/A4/A5 产出的 flag 里 `rule` 字段是内部命名
（如 `missing_when_shown`），`evidence` 是给工程师看的技术描述。
直接把规则码印在报告里，用户看到的是天书。这个模块是唯一的翻译层：

    规则码 → 白话标题 + 这问题是什么 + 你该做什么 + 归哪一类

**硬约束（由 test_plain.py 机械守卫，不靠人自觉）**：
`audit` 模块里出现的每一个规则码，都必须在 `PLAIN` 里登记。
新增规则忘记登记 → 守卫测试失败 → 报告不会出现未翻译的规则码。

报告侧的分组也在这里定义（`CATEGORIES`），因为"按什么维度组织问题"
是产品决策，不是渲染细节。
"""

from __future__ import annotations

from typing import Any, Dict, List

# --------------------------------------------------------------------------
# 级别白话
# --------------------------------------------------------------------------

LEVEL_PLAIN: Dict[str, Dict[str, str]] = {
    "hard": {
        "label": "必须处理",
        "meaning": "数据在逻辑上自相矛盾，不可能是真实作答。这类样本建议剔除。",
    },
    "soft": {
        "label": "建议看一眼",
        "meaning": "有可疑之处，但也可能是真实情况。需要你判断后再决定。",
    },
}

# --------------------------------------------------------------------------
# 问题分类：报告按这个顺序组织，而不是按 A3/A4/A5 阶段
# --------------------------------------------------------------------------

CATEGORIES: List[Dict[str, str]] = [
    {
        "key": "questionnaire",
        "title": "问卷本身的问题",
        "desc": "问卷的跳转/显示逻辑写错了，和数据无关。改问卷或改编程配置。",
    },
    {
        "key": "logic",
        "title": "该答的没答、不该答的却答了",
        "desc": "样本的作答和问卷逻辑对不上，说明平台逻辑没生效，或数据不是这个版本问卷收的。",
    },
    {
        "key": "behavior",
        "title": "作答行为不像真人",
        "desc": "答题太快、全部选同一个答案、选了很多项却秒交卷。典型刷手特征。",
    },
    {
        "key": "opentext",
        "title": "开放题作答质量差",
        "desc": "开放题填了「无」「111」这类无意义内容，或多人答案高度雷同。",
    },
    {
        "key": "datafile",
        "title": "数据文件本身的问题",
        "desc": "数字版和文字版对不上、答题状态不是完成、样本编号重复。这类问题影响整个数据集。",
    },
]

# --------------------------------------------------------------------------
# 规则白话词典
# key = 内部规则码；category 见 CATEGORIES
# --------------------------------------------------------------------------

PLAIN: Dict[str, Dict[str, str]] = {
    # ---------------- 问卷本身（A3，问卷级） ----------------
    "dangling_reference": {
        "category": "questionnaire",
        "title": "逻辑里引用了一个不存在的题号",
        "what": "问卷的跳转/显示条件里写了某个题号，但整份问卷里找不到这道题。",
        "action": "核对逻辑标注里的题号是否写错，或这道题被删掉了但逻辑没跟着改。",
    },
    "dangling_target": {
        "category": "questionnaire",
        "title": "跳转目标题不存在",
        "what": "某道题写了「选X就跳到Y题」，但Y题在问卷里找不到。",
        "action": "核对跳转目标题号是否写错。",
    },
    "dangling_pipe_source": {
        "category": "questionnaire",
        "title": "引用题的来源题不存在",
        "what": "某道题的选项本该从另一道题「带过来」，但来源题找不到。",
        "action": "核对引用（pipe）配置里的来源题号。",
    },
    "self_reference": {
        "category": "questionnaire",
        "title": "题目逻辑引用了它自己",
        "what": "这道题的显示/跳转条件里出现了自己的题号，等于「我决定我显不显示」，逻辑上死循环。",
        "action": "核对这道题的逻辑条件，通常是题号笔误。",
    },
    "code_out_of_range": {
        "category": "questionnaire",
        "title": "逻辑里的选项编码超出这道题的范围",
        "what": "条件里写了「选 5 就跳」，但这道题只有 1–4 四个选项，编码 5 根本不存在。",
        "action": "核对条件里的选项编码，或这道题的选项是否被删过。",
    },
    "option_display_out_of_range": {
        "category": "questionnaire",
        "title": "选项显示规则指向了不存在的选项",
        "what": "配置了「某个选项在某种情况下才出现」，但那个选项编码在这道题里找不到。",
        "action": "核对选项级显示配置的选项编码。",
    },
    "forward_dependency": {
        "category": "questionnaire",
        "title": "题目引用了排在它后面的题",
        "what": "这道题的显示条件依赖后面才出现的题。正常问卷不会这样设计。",
        "action": "确认是否有意为之（如回填题）；若不是，调整题目顺序或逻辑。",
    },
    "negative_display": {
        "category": "questionnaire",
        "title": "显示条件永远不成立",
        "what": "这道题的显示条件在任何作答情况下都不可能满足，等于永远不会出现。",
        "action": "核对显示条件是否写反了。",
    },
    "post_terminal_unconditional": {
        "category": "questionnaire",
        "title": "终止题后面的题没有设置显示条件",
        "what": "前面有题会让人提前结束，但后面的题没配置「什么情况下才显示」，可能导致终止后仍被展示。",
        "action": "核对终止后的题目是否都配了显示条件。",
    },
    "spec_warning": {
        "category": "questionnaire",
        "title": "问卷结构有其他需要留意的地方",
        "what": "解析时发现了结构上的可疑点，不影响作答但值得核对。",
        "action": "看具体说明，判断是否需要修正问卷。",
    },

    # ---------------- 逻辑一致性（A4，样本级） ----------------
    "missing_when_shown": {
        "category": "logic",
        "title": "该答的题没答",
        "what": "按问卷逻辑这道题应该出现在这位受访者面前，但数据里是空的。",
        "action": "三种可能：受访者拒答、平台漏记、导出丢数据。建议抽查几个样本确认。",
    },
    "answered_when_hidden": {
        "category": "logic",
        "title": "不该出现的题却有答案",
        "what": "按问卷逻辑这道题不该给这位受访者看，但数据里却有作答。",
        "action": "多半是平台的显示逻辑没生效，或这份数据来自旧版问卷。核对问卷版本。",
    },
    "multi_zero_selected": {
        "category": "logic",
        "title": "多选题一个都没选",
        "what": "这道多选题出现了，但这位受访者一项都没勾。",
        "action": "确认是拒答还是导出丢失。",
    },
    "exceed_max_choices": {
        "category": "logic",
        "title": "选的项数超过了题目上限",
        "what": "题目设了「最多选 N 项」，但这位受访者选超了。",
        "action": "平台的限选功能没生效，核对平台配置。",
    },
    "hidden_option_selected": {
        "category": "logic",
        "title": "选了本该隐藏的选项",
        "what": "某个选项按逻辑不该出现在这位受访者面前，却被勾选了。",
        "action": "核对平台的选项级显示逻辑是否生效。",
    },
    "exclusive_conflict": {
        "category": "logic",
        "title": "「以上都不是」和别的选项一起选了",
        "what": "这道题有排他选项（选它就不能选别的），但这位受访者同时勾了它和别的选项。",
        "action": "平台的互斥控制没生效，核对平台配置。这类样本建议剔除。",
    },
    "exclusive_suspect": {
        "category": "logic",
        "title": "疑似排他选项和别的选项一起选了",
        "what": "这个选项看起来像排他项（但题目没明确标注），却和别的选项同时被勾选。",
        "action": "你需要判断：这个选项到底允不允许和别的共存？不允许就是硬冲突。",
    },
    "pipe_value_out_of_source": {
        "category": "logic",
        "title": "引用题的答案不在来源题里",
        "what": "这道题的选项是从前面某题「带过来」的，但这位受访者选的答案，在前面那题里他并没选过。",
        "action": "平台的引用（pipe）配置没生效，核对平台配置。",
    },
    "continued_after_terminate": {
        "category": "logic",
        "title": "本该结束的问卷却继续答了下去",
        "what": "这位受访者命中了终止条件（按逻辑问卷该到此结束），但后面还有题目被作答。",
        "action": "终止逻辑没生效，或数据来自不同版本问卷。这类样本通常要剔除。",
    },

    # ---------------- 作答行为（A5，样本级） ----------------
    "duration_too_short": {
        "category": "behavior",
        "title": "答题速度快得不可能看完题",
        "what": "这位受访者的答题时长低于「题数 × 3 秒」的最低合理值。",
        "action": "基本可判定没认真读题，建议剔除。",
    },
    "straight_lining": {
        "category": "behavior",
        "title": "所有单选题都选同一个答案",
        "what": "这位受访者在大量单选题里都勾了同一个编码，且答题速度偏快。",
        "action": "典型的「一路选到底」刷答特征，建议剔除。",
    },
    "many_choices_short_time": {
        "category": "behavior",
        "title": "选了很多项却秒交卷",
        "what": "多选题勾选了很多项，但答题时长远低于全样本中位数。",
        "action": "看一眼他具体选了什么，判断是否乱选。",
    },

    # ---------------- 开放题（A5，样本级） ----------------
    "meaningless_text": {
        "category": "opentext",
        "title": "开放题填了无意义内容",
        "what": "填的是「无」「不知道」「111」「测试」这类没有实质信息的内容。",
        "action": "属于废答，建议剔除。",
    },
    "text_duplicate": {
        "category": "opentext",
        "title": "多份开放题答案高度雷同",
        "what": "有多个样本的开放题内容几乎一模一样（相似度超过 90%）。",
        "action": "疑似互相抄答案或同一人批量作答，建议剔除这批样本。",
    },
    "text_too_short": {
        "category": "opentext",
        "title": "开放题只写了几个字",
        "what": "开放题填的内容太短，可能没认真回答。",
        "action": "看一眼内容，判断是简短但有效，还是敷衍。",
    },
    "other_selected_no_text": {
        "category": "opentext",
        "title": "选了「其他」却没写具体内容",
        "what": "勾了「其他」这个选项，但对应的开放文本框是空的。",
        "action": "平台可能漏记了文本，或受访者没填。这类样本的「其他」答案无效。",
    },
    "text_without_other": {
        "category": "opentext",
        "title": "写了内容却没选「其他」",
        "what": "开放文本框里有内容，但这位受访者并没勾「其他」选项。",
        "action": "可能是列归属错位，核对数据导出。",
    },

    # ---------------- 数据文件（A4/A5） ----------------
    "status_not_complete": {
        "category": "datafile",
        "title": "答题状态不是「完成」",
        "what": "这条记录的答题状态不是「完成」（可能是中途退出、被终止等）。",
        "action": "确认这类记录是否要纳入分析样本。",
    },
    "duplicate_respondent_id": {
        "category": "datafile",
        "title": "样本编号重复",
        "what": "同一个答题ID在数据里出现了不止一次。",
        "action": "核实是重复提交还是导出时重复了，去重后再分析。",
    },
    "version_row_mismatch": {
        "category": "datafile",
        "title": "数字版和文字版行数对不上",
        "what": "数字版和文字版的样本数不一致，说明这两份不是同一批数据。",
        "action": "重新导出配套的两版数据，否则无法交叉核对。",
    },
    "version_value_mismatch": {
        "category": "datafile",
        "title": "数字版和文字版同一格的答案不一致",
        "what": "同一个样本同一道题，数字版和文字版记的答案不一样。",
        "action": "有一版导错了，核对导出配置。",
    },
    "version_crosscheck_skipped": {
        "category": "datafile",
        "title": "数字版和文字版列序对不上，跳过核对",
        "what": "两版的列排列顺序无法对应，所以没做逐格交叉核对。",
        "action": "如需交叉验证，提供列序一致的两版数据。",
    },
    "text_version_unreadable": {
        "category": "datafile",
        "title": "文字版文件读不出来",
        "what": "文字版数据文件无法读取。",
        "action": "文字版只用于交叉验证，可跳过；但建议检查文件是否损坏。",
    },
}


# --------------------------------------------------------------------------
# 查询接口
# --------------------------------------------------------------------------

def plain_of(rule: str) -> Dict[str, str]:
    """规则码 → 白话条目。未登记的规则码会显式标出，不会静默漏掉。"""
    item = PLAIN.get(rule)
    if item:
        return item
    return {
        "category": "datafile",
        "title": f"未翻译的规则：{rule}",
        "what": "这条规则还没有白话说明（工具版本可能比词典新）。",
        "action": "把规则码反馈给开发者补进词典。",
    }


def level_plain(level: str) -> Dict[str, str]:
    return LEVEL_PLAIN.get(level, {"label": level, "meaning": ""})


def category_of(rule: str) -> str:
    return plain_of(rule).get("category", "datafile")


def category_meta(key: str) -> Dict[str, str]:
    for c in CATEGORIES:
        if c["key"] == key:
            return c
    return {"key": key, "title": key, "desc": ""}


def missing_rules(rules: List[str]) -> List[str]:
    """守卫用：返回未在词典登记的规则码。"""
    return sorted({r for r in rules if r and r not in PLAIN})
