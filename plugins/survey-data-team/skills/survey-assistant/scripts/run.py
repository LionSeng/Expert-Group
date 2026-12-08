"""统一入口：在任何工作目录下调用问卷数据助手。

用法：
    python <SKILL_DIR>/scripts/run.py <子命令> [参数...]

不要 cd 到本目录再执行；保持在当前项目目录，产物会落在 -o 指定的位置。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from survey_assistant.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
