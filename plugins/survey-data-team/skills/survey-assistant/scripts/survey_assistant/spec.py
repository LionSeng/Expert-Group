"""问卷规格（spec）的数据模型。

spec.json 是整条流水线的唯一事实源：解析器写它，审核/质检/对齐/出表都只读它。
任何环节都不允许回头重读原始问卷文件。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional

# 题型枚举
T_SINGLE = "single"      # 单选
T_MULTI = "multi"        # 多选
T_OPEN = "open"          # 开放题（纯文本）
T_NUMERIC = "numeric"    # 数字填空
T_SCALE = "scale"        # 量表 / 评分 / NPS
T_MATRIX = "matrix"      # 矩阵题
T_RANK = "rank"          # 排序题
T_DROPDOWN = "dropdown"  # 下拉
T_UNKNOWN = "unknown"

# 逻辑类型
L_SKIP = "skip"        # 跳转逻辑：满足条件则跳到另一题或结束
L_DISPLAY = "display"  # 出示逻辑：满足条件才显示本题
L_PIPE = "pipe"        # 引用逻辑：把前序答案带入本题

END = "END"            # 跳转目标：结束访问


@dataclass
class Option:
    code: str
    label: str
    other: bool = False  # 是否"其他（请注明）"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Condition:
    """一个条件表达式，例如 Q1=1,2,3 或 S2>=18。"""

    q: str                      # 依赖的题号
    op: str                     # = / != / > / >= / < / <= / in / any
    values: List[str] = field(default_factory=list)
    raw: str = ""               # 原文，便于人工核对

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def describe(self) -> str:
        if self.op == "any":
            return f"{self.q} 任意"
        if not self.values:
            return f"{self.q} {self.op}"
        return f"{self.q}{self.op}{','.join(self.values)}"


@dataclass
class LogicRule:
    kind: str                   # L_SKIP / L_DISPLAY / L_PIPE
    when: Optional[Condition]   # 触发条件；None 表示无条件（复合条件见 expr）
    target: str                 # 跳转目标题号 / END；display 与 pipe 为本题题号
    source: str = ""            # pipe 的取值来源题号
    raw: str = ""               # 原文
    locator: str = ""           # 在源文件中的位置
    expr: Optional[Dict[str, Any]] = None  # 结构化布尔表达式（AND/OR 树）
    option_code: str = ""       # 选项级显示，如 Q2b_6 → "6"

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "kind": self.kind,
            "when": self.when.to_dict() if self.when else None,
            "target": self.target,
            "raw": self.raw,
            "locator": self.locator,
        }
        if self.source:
            d["source"] = self.source
        if self.expr:
            d["expr"] = self.expr
        if self.option_code:
            d["option_code"] = self.option_code
        return d


@dataclass
class Question:
    id: str
    order: int
    qtype: str = T_UNKNOWN
    text: str = ""
    required: bool = False
    options: List[Option] = field(default_factory=list)
    rows: List[str] = field(default_factory=list)          # 矩阵题的行标签
    cols: List[str] = field(default_factory=list)          # 矩阵题的列标签
    scale: Optional[Dict[str, Any]] = None                 # {"min":1,"max":5,"min_label":"","max_label":""}
    max_choices: Optional[int] = None                      # 多选/排序的最多选几项
    open_text: bool = False                                # 是否含文本输入
    cascade: List[List[str]] = field(default_factory=list)  # 级联题的 (一级, 二级) 配对
    logic: List[LogicRule] = field(default_factory=list)
    locator: str = ""
    notes: List[str] = field(default_factory=list)         # 解析过程中的提示

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "order": self.order,
            "type": self.qtype,
            "text": self.text,
            "required": self.required,
            "options": [o.to_dict() for o in self.options],
            "rows": self.rows,
            "cols": self.cols,
            "scale": self.scale,
            "max_choices": self.max_choices,
            "open_text": self.open_text,
            "cascade": self.cascade,
            "logic": [r.to_dict() for r in self.logic],
            "locator": self.locator,
            "notes": self.notes,
        }

    @property
    def short(self) -> str:
        t = self.text.strip().replace("\n", " ")
        return t if len(t) <= 22 else t[:21] + "…"


@dataclass
class Spec:
    questions: List[Question] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    unparsed: List[Dict[str, str]] = field(default_factory=list)

    def by_id(self) -> Dict[str, Question]:
        return {q.id: q for q in self.questions}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "meta": self.meta,
            "questions": [q.to_dict() for q in self.questions],
            "warnings": self.warnings,
            "unparsed": self.unparsed,
        }

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    @staticmethod
    def load(path: str) -> "Spec":
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        spec = Spec(
            meta=d.get("meta", {}),
            warnings=d.get("warnings", []),
            unparsed=d.get("unparsed", []),
        )
        for qd in d.get("questions", []):
            q = Question(
                id=qd["id"],
                order=qd.get("order", 0),
                qtype=qd.get("type", T_UNKNOWN),
                text=qd.get("text", ""),
                required=qd.get("required", False),
                options=[Option(**o) for o in qd.get("options", [])],
                rows=qd.get("rows", []),
                cols=qd.get("cols", []),
                scale=qd.get("scale"),
                max_choices=qd.get("max_choices"),
                open_text=qd.get("open_text", False),
                cascade=qd.get("cascade", []),
                locator=qd.get("locator", ""),
                notes=qd.get("notes", []),
            )
            for r in qd.get("logic", []):
                when = r.get("when")
                q.logic.append(
                    LogicRule(
                        kind=r["kind"],
                        when=Condition(**when) if when else None,
                        target=r["target"],
                        source=r.get("source", ""),
                        raw=r.get("raw", ""),
                        locator=r.get("locator", ""),
                        expr=r.get("expr"),
                        option_code=r.get("option_code", ""),
                    )
                )
            spec.questions.append(q)
        return spec

    def summary(self) -> str:
        from collections import Counter

        c = Counter(q.qtype for q in self.questions)
        n_logic = sum(len(q.logic) for q in self.questions)
        kinds = Counter(r.kind for q in self.questions for r in q.logic)
        lines = [
            f"题目数：{len(self.questions)}",
            "题型：" + "、".join(f"{k}×{v}" for k, v in c.most_common()),
            f"逻辑规则：{n_logic} 条"
            + ("（" + "、".join(f"{k}×{v}" for k, v in kinds.most_common()) + "）" if kinds else ""),
            f"待人工确认：{len(self.warnings)} 项，未归属行：{len(self.unparsed)} 行",
        ]
        return "\n".join(lines)


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
