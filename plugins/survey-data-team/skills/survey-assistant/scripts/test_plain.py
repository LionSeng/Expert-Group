"""守卫测试：词典必须覆盖 audit 模块里出现的每一个规则码。

**这条守卫替代了一句人写的规则。** 以前靠"记得登记新规则"这种自觉，
现在靠这个测试：任何 audit 模块新增规则码而没登记白话，测试直接失败。

运行：
    python test_plain.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from survey_assistant import plain  # noqa: E402

AUDIT_MODULES = ["logic_audit.py", "missing_audit.py", "text_audit.py"]

# 规则码出现在 _flag(...) 的第 4 个位置参数。抓「_flag( 之后 400 字符内的
# 第一个带下划线的 snake_case 字面量」——flag 的前三个参数分别是
# seq / level / qid，都不是 snake_case 字面量（level 是常量，qid 是变量）。
_FLAG_RULE = re.compile(r'"([a-z][a-z0-9]*(?:_[a-z0-9]+)+)"')


def collect_rules_from_source() -> set:
    here = Path(__file__).resolve().parent / "survey_assistant"
    found = set()
    for name in AUDIT_MODULES:
        src = (here / name).read_text(encoding="utf-8")
        for m in re.finditer(r"_flag\(", src):
            seg = src[m.end():m.end() + 400]
            hit = _FLAG_RULE.search(seg)
            if hit:
                found.add(hit.group(1))
    return found


def main() -> int:
    failures = []

    # 守卫 1：源码里的规则码全部登记
    src_rules = collect_rules_from_source()
    gaps = plain.missing_rules(sorted(src_rules))
    if gaps:
        failures.append(
            f"以下规则码没有白话说明，请补进 plain.PLAIN：\n  " + "\n  ".join(gaps))

    # 守卫 2：词典条目结构完整
    for rule, item in plain.PLAIN.items():
        for field in ("category", "title", "what", "action"):
            if not str(item.get(field, "")).strip():
                failures.append(f"{rule} 缺字段 {field}")
        if item["category"] not in {c["key"] for c in plain.CATEGORIES}:
            failures.append(f"{rule} 的 category={item['category']} 不在 CATEGORIES 里")

    # 守卫 3：分类里没有空壳
    for c in plain.CATEGORIES:
        if not (c.get("title") and c.get("desc")):
            failures.append(f"分类 {c.get('key')} 缺 title 或 desc")

    print(f"源码规则码 {len(src_rules)} 条 ｜ 词典登记 {len(plain.PLAIN)} 条")
    if failures:
        print("\n❌ 守卫失败：")
        for f in failures:
            print(" -", f)
        return 1
    print("✅ 词典覆盖完整，无未翻译规则")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
