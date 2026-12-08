"""生成一套测试样本：同一份问卷的三种格式 + 数据表 + CODE 表。

  python tests/make_samples.py samples
"""

from __future__ import annotations

import os
import random
import sys

FREE_TEXT = """第一部分 甄别

S1. 请问您的性别？【必答】
1. 男
2. 女

S2. 请问您的年龄是？【必答】
请填写数字

S3. 请问您目前居住在哪个城市？【必答】
1. 上海
2. 北京
3. 广州
4. 深圳
5. 其他（请注明）____

第二部分 消费行为

Q1. 请问您过去3个月是否购买过袋装方便面？【必答】
1. 是
2. 否
Q1=2 终止访问

Q2. 请问您购买过哪些品牌的袋装方便面？（可多选，最多选3项）【必答】
1. 农心
2. 三养
3. 辛拉面
4. 不倒翁
5. 其他（请注明）____

Q3. 总体而言，您对所购买品牌的满意程度如何？（1-5分，1=非常不满意，5=非常满意）【必答】
1. 1分
2. 2分
3. 3分
4. 4分
5. 5分

Q4. 请对以下品牌进行评价（矩阵）
        非常不满意  不满意  一般  满意  非常满意
农心    1  2  3  4  5
三养    1  2  3  4  5
辛拉面  1  2  3  4  5

Q5. 请问您为什么选择这个品牌？（开放题）
请具体说明

Q6. 请将您购买的品牌按喜好程度排序（排序，最多排序3项）
1. 农心
2. 三养
3. 辛拉面

Q7. 请问您对【引用Q2所选品牌】的整体评价如何？
1. 非常好
2. 好
3. 一般
4. 不好
仅当 Q2=1,2,3 时出示
"""

STRUCTURED_ROWS = [
    ["题号", "题干", "题型", "选项", "逻辑", "是否必答"],
    ["S1", "请问您的性别？", "单选", "1.男\n2.女", "", "是"],
    ["S2", "请问您的年龄是？", "数字", "", "", "是"],
    ["S3", "请问您目前居住在哪个城市？", "单选",
     "1.上海\n2.北京\n3.广州\n4.深圳\n5.其他（请注明）", "", "是"],
    ["Q1", "请问您过去3个月是否购买过袋装方便面？", "单选", "1.是\n2.否",
     "Q1=2 终止访问", "是"],
    ["Q2", "请问您购买过哪些品牌的袋装方便面？", "多选",
     "1.农心\n2.三养\n3.辛拉面\n4.不倒翁\n5.其他（请注明）", "", "是"],
    ["Q3", "总体而言，您对所购买品牌的满意程度如何？", "量表",
     "1.1分\n2.2分\n3.3分\n4.4分\n5.5分", "", "是"],
    ["Q4", "请对以下品牌进行评价", "矩阵", "", "", "是"],
    ["", "农心", "", "", "", ""],
    ["", "三养", "", "", "", ""],
    ["", "辛拉面", "", "", "", ""],
    ["Q5", "请问您为什么选择这个品牌？", "开放", "", "", "否"],
    ["Q6", "请将您购买的品牌按喜好程度排序", "排序",
     "1.农心\n2.三养\n3.辛拉面", "", "否"],
    ["Q7", "请问您对所选品牌的整体评价如何？", "单选",
     "1.非常好\n2.好\n3.一般\n4.不好", "仅当 Q2=1,2,3 时出示", "否"],
]

DOCX_PARAS = [
    ("第一部分 甄别", "p"),
    ("S1. 请问您的性别？【必答】", "p"),
    ("1. 男", "p"), ("2. 女", "p"),
    ("S2. 请问您的年龄是？【必答】", "p"),
    ("请填写数字", "p"),
    ("S3. 请问您目前居住在哪个城市？【必答】", "p"),
    ("1. 上海", "p"), ("2. 北京", "p"), ("3. 广州", "p"),
    ("4. 深圳", "p"), ("5. 其他（请注明）____", "p"),
    ("第二部分 消费行为", "p"),
    ("Q1. 请问您过去3个月是否购买过袋装方便面？【必答】", "p"),
    ("1. 是", "p"), ("2. 否", "p"),
    ("Q1=2 终止访问", "p"),
    ("Q2. 请问您购买过哪些品牌的袋装方便面？（可多选，最多选3项）【必答】", "p"),
    ("1. 农心", "p"), ("2. 三养", "p"), ("3. 辛拉面", "p"),
    ("4. 不倒翁", "p"), ("5. 其他（请注明）____", "p"),
    ("Q3. 总体而言，您对所购买品牌的满意程度如何？（1-5分，1=非常不满意，5=非常满意）【必答】", "p"),
    ("1. 1分", "p"), ("2. 2分", "p"), ("3. 3分", "p"),
    ("4. 4分", "p"), ("5. 5分", "p"),
    ("Q4. 请对以下品牌进行评价（矩阵）", "p"),
    ("__TABLE__", "t"),
    ("Q5. 请问您为什么选择这个品牌？（开放题）", "p"),
    ("请具体说明", "p"),
    ("Q6. 请将您购买的品牌按喜好程度排序（排序，最多排序3项）", "p"),
    ("1. 农心", "p"), ("2. 三养", "p"), ("3. 辛拉面", "p"),
    ("Q7. 请问您对【引用Q2所选品牌】的整体评价如何？", "p"),
    ("1. 非常好", "p"), ("2. 好", "p"), ("3. 一般", "p"), ("4. 不好", "p"),
    ("仅当 Q2=1,2,3 时出示", "p"),
]

MATRIX_TABLE = [
    ["品牌", "非常不满意", "不满意", "一般", "满意", "非常满意"],
    ["农心", "", "", "", "", ""],
    ["三养", "", "", "", "", ""],
    ["辛拉面", "", "", "", "", ""],
]

DATA_COLS = [
    ("序号", "序号"),
    ("提交答卷时间", "提交答卷时间"),
    ("所用时间", "所用时间"),
    ("S1", "请问您的性别？"),
    ("S2", "请问您的年龄是？"),
    ("S3", "请问您目前居住在哪个城市？"),
    ("S3_其他", "其他（请注明）"),
    ("Q1", "请问您过去3个月是否购买过袋装方便面？"),
    ("Q2_1", "农心"),
    ("Q2_2", "三养"),
    ("Q2_3", "辛拉面"),
    ("Q2_4", "不倒翁"),
    ("Q2_5", "其他（请注明）"),
    ("Q2_5_其他", "其他（请注明）文本"),
    ("Q3", "总体而言，您对所购买品牌的满意程度如何？"),
    ("Q4_1", "农心"),
    ("Q4_2", "三养"),
    ("Q4_3", "辛拉面"),
    ("Q5", "请问您为什么选择这个品牌？"),
    ("Q6_1", "排序第1位"),
    ("Q6_2", "排序第2位"),
    ("Q6_3", "排序第3位"),
    ("Q7", "请问您对所选品牌的整体评价如何？"),
]

CODE_ROWS = [
    ["变量名", "编码", "标签"],
    ["S1", "1", "男"], ["S1", "2", "女"],
    ["S3", "1", "上海"], ["S3", "2", "北京"], ["S3", "3", "广州"],
    ["S3", "4", "深圳"], ["S3", "5", "其他（请注明）"],
    ["Q1", "1", "是"], ["Q1", "2", "否"],
    ["Q2", "1", "农心"], ["Q2", "2", "三养"], ["Q2", "3", "辛拉面"],
    ["Q2", "4", "不倒翁"], ["Q2", "5", "其他（请注明）"],
    ["Q3", "1", "1分"], ["Q3", "2", "2分"], ["Q3", "3", "3分"],
    ["Q3", "4", "4分"], ["Q3", "5", "5分（非常满意）"],  # 故意与问卷不一致，用来验证冲突检测
    ["Q7", "1", "非常好"], ["Q7", "2", "好"], ["Q7", "3", "一般"], ["Q7", "4", "不好"],
]

OPEN_ANSWERS = [
    "味道好，汤底浓郁", "包装好看", "性价比高", "朋友推荐", "超市促销",
    "口感不错", "辣度合适", "方便快捷", "不知道", "好吃",
]


def make_txt(outdir: str) -> str:
    p = os.path.join(outdir, "问卷_自由文本.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write(FREE_TEXT)
    return p


def make_structured_xlsx(outdir: str) -> str:
    from openpyxl import Workbook

    p = os.path.join(outdir, "问卷_结构化.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "问卷"
    for r in STRUCTURED_ROWS:
        ws.append(r)
    wb.save(p)
    return p


def make_docx(outdir: str) -> str:
    from docx import Document

    p = os.path.join(outdir, "问卷.docx")
    d = Document()
    for text, kind in DOCX_PARAS:
        if kind == "p":
            d.add_paragraph(text)
        else:
            t = d.add_table(rows=len(MATRIX_TABLE), cols=len(MATRIX_TABLE[0]))
            for ri, row in enumerate(MATRIX_TABLE):
                for ci, val in enumerate(row):
                    t.cell(ri, ci).text = val
    d.save(p)
    return p


def make_data(outdir: str, n: int = 40) -> str:
    from openpyxl import Workbook

    random.seed(7)
    p = os.path.join(outdir, "数据.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "data"
    ws.append([c[0] for c in DATA_COLS])
    ws.append([c[1] for c in DATA_COLS])
    for i in range(1, n + 1):
        gender = random.choice(["1", "2"])
        age = str(random.randint(18, 55))
        city = random.choice(["1", "2", "3", "4", "5", "5"])
        q1 = random.choice(["1", "1", "1", "1", "2"])
        row = [str(i), f"2026-11-{random.randint(1, 28):02d} 10:00",
               str(random.randint(90, 600)), gender, age, city,
               "某地" if city == "5" else ""]
        row.append(q1)
        if q1 == "2":
            row += [""] * 6 + [""] * 3 + [""] * 3 + [""]
        else:
            picked = random.sample(["1", "2", "3", "4", "5"], k=random.randint(1, 3))
            for code in ["1", "2", "3", "4", "5"]:
                row.append("1" if code in picked else "0")
            row.append("某品牌" if "5" in picked else "")
            row.append(str(random.randint(1, 5)))
            row += [str(random.randint(1, 5)) for _ in range(3)]
            row.append(random.choice(OPEN_ANSWERS))
            order = random.sample(["1", "2", "3"], k=3)
            row += order
            if set(picked) & {"1", "2", "3"}:
                row.append(str(random.randint(1, 4)))
            else:
                row.append("")
        ws.append(row)
    wb.save(p)
    return p


def make_code(outdir: str) -> str:
    from openpyxl import Workbook

    p = os.path.join(outdir, "CODE.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = "code"
    for r in CODE_ROWS:
        ws.append(r)
    wb.save(p)
    return p


def main() -> int:
    outdir = sys.argv[1] if len(sys.argv) > 1 else "samples"
    os.makedirs(outdir, exist_ok=True)
    for fn in (make_txt, make_structured_xlsx, make_docx, make_data, make_code):
        print(fn(outdir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
