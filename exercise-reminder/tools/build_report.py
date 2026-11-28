# -*- coding: utf-8 -*-
"""生成训练记录表：每日打卡 + 周复盘 + 动作库 + 使用说明。

用法：
  python tools/build_report.py                    # 默认起始日 2026-11-23，输出到项目上级目录
  python tools/build_report.py 2026-12-21 out.xlsx # 指定起止与输出路径
"""
try:
    import openpyxl
except ImportError:
    import subprocess, sys
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "openpyxl>=3.1.0"])
    import openpyxl

import sys
from datetime import date, timedelta
from pathlib import Path

_HERE = Path(__file__).resolve().parent.parent
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.formatting.rule import CellIsRule


def xl_color(css_hex: str) -> str:
    value = css_hex.removeprefix("#").upper()
    if len(value) != 6:
        raise ValueError(f"Expected #RRGGBB, got: {css_hex}")
    return "FF" + value


XL_HEAD = xl_color("#70AD47")
XL_LIGHT = xl_color("#E2EFDA")
XL_ACCENT = xl_color("#548235")
XL_CALC = xl_color("#F2F2F2")
XL_BORDER = xl_color("#BFBFBF")
XL_TITLE = xl_color("#1A1A1A")
XL_GREEN_FILL = xl_color("#C6EFCE")
XL_GREEN_FONT = xl_color("#006100")
XL_RED_FILL = xl_color("#FFC7CE")
XL_RED_FONT = xl_color("#9C0006")

FONT = "微软雅黑"
thin = Side(style="thin", color=XL_BORDER)

OUT = sys.argv[2] if len(sys.argv) > 2 else str(_HERE.parent / "办公室锻炼训练记录表.xlsx")
wb = Workbook()

# ============ Sheet1 每日打卡 ============
ws = wb.active
ws.title = "每日打卡"
ws.sheet_properties.tabColor = "70AD47"

HEADERS = [
    ("日期", 12), ("星期", 7),
    ("起身次数\n(目标≥6)", 13), ("深蹲组数\n(目标≥3)", 13),
    ("静蹲(秒)\n(目标≥40)", 13), ("核心支撑(秒)\n(目标≥50)", 15),
    ("提踵(次)\n(目标≥30)", 13), ("肩胛后缩(次)\n(参考20)", 16),
    ("颈肩僵硬\n自评1-5", 13), ("当日完成率", 12), ("备注", 34),
]
for i, (name, width) in enumerate(HEADERS, start=1):
    c = ws.cell(row=1, column=i, value=name)
    c.font = Font(name=FONT, size=11, bold=True, color="FFFFFFFF")
    c.fill = PatternFill("solid", fgColor=XL_HEAD)
    c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    c.border = Border(bottom=thin)
    ws.column_dimensions[c.column_letter].width = width
ws.row_dimensions[1].height = 40

FIRST = 2
DAYS = 28
LAST = FIRST + DAYS - 1  # 29
START = date.fromisoformat(sys.argv[1] if len(sys.argv) > 1 else "2026-11-23")

for idx in range(DAYS):
    r = FIRST + idx
    d = START + timedelta(days=idx)
    ws.cell(row=r, column=1, value=d).number_format = "yyyy-mm-dd"
    ws.cell(row=r, column=2, value=(
        f'=IF(A{r}="","",CHOOSE(WEEKDAY(A{r},2),"周一","周二","周三","周四","周五","周六","周日"))'
    ))
    # 完成率：达成目标项数 / 当日已填项数
    ws.cell(row=r, column=10, value=(
        f'=IF(COUNT(C{r}:G{r})=0,"",(IF(C{r}>=6,1,0)+IF(D{r}>=3,1,0)+IF(E{r}>=40,1,0)'
        f'+IF(F{r}>=50,1,0)+IF(G{r}>=30,1,0))/COUNT(C{r}:G{r}))'
    )).number_format = "0%"
    for col in range(1, 12):
        c = ws.cell(row=r, column=col)
        c.font = Font(name=FONT, size=11, color=XL_TITLE)
        c.border = Border(bottom=thin)
        if col == 10:
            c.fill = PatternFill("solid", fgColor=XL_CALC)
            c.alignment = Alignment(horizontal="center", vertical="center")
        elif col == 11:
            c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        elif col == 1:
            c.alignment = Alignment(horizontal="center", vertical="center")
        else:
            c.alignment = Alignment(horizontal="center", vertical="center")

# 自评列：1-5 整数，便于后续统计
dv_score = DataValidation(type="whole", operator="between", formula1="1", formula2="5",
                          allow_blank=True, showErrorMessage=True,
                          errorTitle="取值 1-5", error="1=很轻松，3=一般，5=很僵")
dv_score.promptTitle = "颈肩僵硬自评"
dv_score.prompt = "1=很轻松 2=轻松 3=一般 4=偏僵 5=很僵"
dv_score.showInputMessage = True
ws.add_data_validation(dv_score)
dv_score.add(f"I{FIRST}:I{LAST}")

ws.freeze_panes = "C2"
ws.auto_filter.ref = f"A1:K{LAST}"

# 条件格式：完成率与自评
ws.conditional_formatting.add(f"J{FIRST}:J{LAST}",
    CellIsRule(operator="greaterThanOrEqual", formula=["1"],
               fill=PatternFill("solid", fgColor=XL_GREEN_FILL),
               font=Font(name=FONT, color=XL_GREEN_FONT)))
ws.conditional_formatting.add(f"J{FIRST}:J{LAST}",
    CellIsRule(operator="lessThan", formula=["0.5"],
               fill=PatternFill("solid", fgColor=XL_RED_FILL),
               font=Font(name=FONT, color=XL_RED_FONT)))
ws.conditional_formatting.add(f"I{FIRST}:I{LAST}",
    CellIsRule(operator="greaterThanOrEqual", formula=["4"],
               fill=PatternFill("solid", fgColor=XL_RED_FILL),
               font=Font(name=FONT, color=XL_RED_FONT)))
ws.conditional_formatting.add(f"I{FIRST}:I{LAST}",
    CellIsRule(operator="lessThanOrEqual", formula=["2"],
               fill=PatternFill("solid", fgColor=XL_GREEN_FILL),
               font=Font(name=FONT, color=XL_GREEN_FONT)))

# ============ Sheet2 周复盘 ============
w2 = wb.create_sheet("周复盘")
w2.sheet_properties.tabColor = "548235"
W2_HEAD = [
    ("周次", 10), ("起始日期", 13), ("结束日期", 13), ("打卡天数", 10),
    ("平均完成率", 12), ("深蹲总组数", 12), ("静蹲最佳(秒)", 13),
    ("颈肩自评均值", 14), ("主观变化", 12), ("下周调整", 40),
]
for i, (name, width) in enumerate(W2_HEAD, start=1):
    c = w2.cell(row=1, column=i, value=name)
    c.font = Font(name=FONT, size=11, bold=True, color="FFFFFFFF")
    c.fill = PatternFill("solid", fgColor=XL_HEAD)
    c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    c.border = Border(bottom=thin)
    w2.column_dimensions[c.column_letter].width = width
w2.row_dimensions[1].height = 32

WEEKS = 4
W2_FIRST = 2
W2_LAST = W2_FIRST + WEEKS - 1  # 5
for i in range(WEEKS):
    r = W2_FIRST + i
    s = FIRST + i * 7
    e = s + 6
    w2.cell(row=r, column=1, value=f"第{i + 1}周")
    w2.cell(row=r, column=2, value=START + timedelta(days=i * 7)).number_format = "yyyy-mm-dd"
    w2.cell(row=r, column=3, value=START + timedelta(days=i * 7 + 6)).number_format = "yyyy-mm-dd"
    w2.cell(row=r, column=4, value=f'=COUNT(每日打卡!J{s}:J{e})')
    w2.cell(row=r, column=5, value=(
        f'=IF(COUNT(每日打卡!J{s}:J{e})=0,"",AVERAGE(每日打卡!J{s}:J{e}))'
    )).number_format = "0%"
    w2.cell(row=r, column=6, value=(
        f'=IF(COUNT(每日打卡!D{s}:D{e})=0,"",SUM(每日打卡!D{s}:D{e}))'
    ))
    w2.cell(row=r, column=7, value=(
        f'=IF(COUNT(每日打卡!E{s}:E{e})=0,"",MAX(每日打卡!E{s}:E{e}))'
    ))
    w2.cell(row=r, column=8, value=(
        f'=IF(COUNT(每日打卡!I{s}:I{e})=0,"",AVERAGE(每日打卡!I{s}:I{e}))'
    )).number_format = "0.0"
    for col in range(1, 11):
        c = w2.cell(row=r, column=col)
        c.font = Font(name=FONT, size=11, color=XL_TITLE)
        c.border = Border(bottom=thin)
        if col == 10:
            c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        elif col >= 4:
            c.font = Font(name=FONT, size=11, color=XL_TITLE)
            c.fill = PatternFill("solid", fgColor=XL_CALC)
            c.alignment = Alignment(horizontal="center", vertical="center")
        else:
            c.alignment = Alignment(horizontal="center", vertical="center")

# 28 天合计行
tr = W2_LAST + 1  # 6
w2.cell(row=tr, column=1, value="28 天合计")
w2.cell(row=tr, column=2, value=START).number_format = "yyyy-mm-dd"
w2.cell(row=tr, column=3, value=START + timedelta(days=DAYS - 1)).number_format = "yyyy-mm-dd"
w2.cell(row=tr, column=4, value=f"=COUNT(每日打卡!J{FIRST}:J{LAST})")
w2.cell(row=tr, column=5, value=(
    f'=IF(COUNT(每日打卡!J{FIRST}:J{LAST})=0,"",AVERAGE(每日打卡!J{FIRST}:J{LAST}))'
)).number_format = "0%"
w2.cell(row=tr, column=6, value=f"=SUM(F{W2_FIRST}:F{W2_LAST})")
w2.cell(row=tr, column=7, value=(
    f'=IF(COUNT(G{W2_FIRST}:G{W2_LAST})=0,"",MAX(G{W2_FIRST}:G{W2_LAST}))'
))
w2.cell(row=tr, column=8, value=(
    f'=IF(COUNT(H{W2_FIRST}:H{W2_LAST})=0,"",AVERAGE(H{W2_FIRST}:H{W2_LAST}))'
)).number_format = "0.0"
for col in range(1, 11):
    c = w2.cell(row=tr, column=col)
    c.font = Font(name=FONT, size=11, bold=True, color="FFFFFFFF")
    c.fill = PatternFill("solid", fgColor=XL_ACCENT)
    c.border = Border(top=thin)
    c.alignment = Alignment(horizontal="center", vertical="center")

dv_mood = DataValidation(type="list", formula1='"明显变好,略好,无变化,变差"', allow_blank=True)
w2.add_data_validation(dv_mood)
dv_mood.add(f"I{W2_FIRST}:I{W2_LAST}")

w2.freeze_panes = "A2"

# ============ Sheet3 动作库 ============
w3 = wb.create_sheet("动作库")
w3.sheet_properties.tabColor = "A9D08E"
W3_HEAD = [
    ("序号", 6), ("动作", 18), ("目标肌群", 20), ("剂量", 16),
    ("关键要点", 46), ("常见错误", 30), ("退阶", 20), ("进阶", 22), ("隐蔽度", 10),
]
for i, (name, width) in enumerate(W3_HEAD, start=1):
    c = w3.cell(row=1, column=i, value=name)
    c.font = Font(name=FONT, size=11, bold=True, color="FFFFFFFF")
    c.fill = PatternFill("solid", fgColor=XL_HEAD)
    c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    c.border = Border(bottom=thin)
    w3.column_dimensions[c.column_letter].width = width
w3.row_dimensions[1].height = 30

MOVES = [
    ("椅子深蹲", "臀大肌、股四头肌", "3 组 × 10 次",
     "站到椅前，髋部先后坐，轻触椅面即起；下蹲 2 秒、起身 1 秒；起身呼气，膝与脚尖同向。",
     "弯腰代偿、膝盖内扣、锁死膝关节", "手扶桌沿减负荷", "单腿箱式深蹲", "中"),
    ("靠墙静蹲", "股四头肌、臀大肌", "40-60 秒 × 3 组",
     "背贴墙下滑至膝角约 100-120°，重心压全脚掌；用力时持续呼吸，不要憋气。",
     "膝角过小、塌腰、憋气升血压", "角度调浅至 120-140°", "单腿静蹲", "中"),
    ("坐姿腹部支撑", "腹横肌、深层核心", "5 组 × 10 秒",
     "坐直，吸气让肋骨向两侧扩张；呼气时像系紧腰带一样轻收腹，不是吸肚子。保持时正常呼吸。",
     "吸肚子、憋气、塌腰后靠", "保持时间减到 5 秒", "加单腿抬起保持", "高"),
    ("桌沿斜板", "腹直肌、抗伸展链", "2 组 × 20 秒",
     "双手撑桌沿，身体前倾成一条斜线，收腹夹臀，肩胛稳定不塌陷。角度越平越难。",
     "塌腰翘臀、抬头看屏幕", "站直一些降低角度", "脚后移降低支撑高度", "中"),
    ("肩胛后缩", "中下斜方肌、菱形肌", "2 组 × 10 次，每次保持 3 秒",
     "先把肩胛骨向下沉，再向后靠拢，胸口不刻意挺起；放松时缓慢回到中立位。",
     "耸肩、过度挺胸、弹震", "幅度减半只做意念收缩", "加弹力带划船", "高"),
    ("靠墙天使", "胸椎伸展、肩外旋肌群", "2 组 × 8 次",
     "背贴墙，后脑、上背、臀贴墙；手臂呈 W 位沿墙上下滑动，腰不离墙。",
     "腰椎顶墙代偿、耸肩", "只做手臂滑动不抬肘", "站近墙增加难度", "低"),
    ("下巴内收", "深层颈屈肌", "2 组 × 10 次，每次保持 5 秒",
     "下巴水平微收做出双下巴，后脑向上顶；眼睛保持平视，不低头。",
     "低头代替后缩、用力过猛", "靠椅背做，减少负荷", "加弹力带抗阻", "高"),
    ("站姿提踵", "小腿三头肌、静脉泵", "30 次 × 2 组",
     "踮到最高停 1 秒，再缓慢落到底；全程慢速，不弹震。作用是把小腿当第二心脏促回流。",
     "速度过快、幅度不全", "坐姿提踵", "单腿提踵", "极高"),
    ("扶椅髋外展", "臀中肌", "2 组 × 15 次/侧",
     "手扶椅背，单腿向侧方抬起，骨盆保持水平不歪，脚尖朝前。",
     "身体侧倾代偿、抬腿过高", "减小幅度贴地滑", "加弹力圈", "中"),
    ("站姿髋屈肌拉伸", "髂腰肌、股直肌", "30 秒 × 2 组/侧",
     "前后分腿，收腹夹臀让骨盆后倾，再把重心前移；感觉在大腿根前侧而非腰部。",
     "塌腰前推、拉伸到腰痛", "改为坐姿单腿拉伸", "弓步加深、抬后腿", "中"),
    ("门框胸大肌拉伸", "胸大肌、胸小肌", "30 秒 × 2 组/侧",
     "前臂贴门框，肘略低于肩，身体缓慢前倾至胸前有牵拉感；不憋气。",
     "耸肩、弹震式拉伸", "单手做减小幅度", "加大前倾与抬肘", "中"),
    ("4-6 呼吸", "膈肌、副交感神经", "2 分钟",
     "鼻吸 4 秒、口呼 6 秒，吸气时肋骨向两侧与后背扩张，肩不抬。用于收尾降张力。",
     "只鼓肚子、耸肩式吸气", "缩短为 3-4 呼吸", "延长呼气到 8 秒", "极高"),
    ("踝泵", "小腿肌群、下肢循环", "20 次",
     "勾脚到极限停 1 秒，再绷脚到极限停 1 秒；坐姿即可完成，配合提踵效果更好。",
     "幅度小、速度快", "无", "坐姿抬腿做抗阻", "极高"),
]
for i, row in enumerate(MOVES):
    r = 2 + i
    w3.cell(row=r, column=1, value=i + 1)
    for j, val in enumerate(row, start=2):
        w3.cell(row=r, column=j, value=val)
    for col in range(1, 10):
        c = w3.cell(row=r, column=col)
        c.font = Font(name=FONT, size=10, color=XL_TITLE)
        c.border = Border(bottom=thin)
        if col in (1, 4, 9):
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        elif col in (5, 6):
            c.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        else:
            c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    w3.row_dimensions[r].height = 42

w3.freeze_panes = "B2"
w3.auto_filter.ref = f"A1:I{1 + len(MOVES)}"

# 隐蔽度：越高越不容易被同事注意
w3.conditional_formatting.add(f"I2:I{1 + len(MOVES)}",
    CellIsRule(operator="equal", formula=['"极高"'],
               fill=PatternFill("solid", fgColor=XL_GREEN_FILL),
               font=Font(name=FONT, size=10, color=XL_GREEN_FONT)))

# ============ Sheet4 使用说明 ============
w4 = wb.create_sheet("使用说明")
w4.sheet_properties.tabColor = "C6E0B4"
w4.column_dimensions["A"].width = 18
w4.column_dimensions["B"].width = 96

NOTES = [
    ("怎么用", "每天下班前花 1 分钟，把当天实际完成的数字填进「每日打卡」空白色块；没做就留空，不要填 0。"),
    ("完成率算法", "当日达成目标的项目数 ÷ 当日已填写的项目数。只填了两项且都达标，同样记 100%。"),
    ("每日目标", "起身 ≥6 次（约每 45-60 分钟一次）；深蹲 ≥3 组；静蹲 ≥40 秒；核心支撑 ≥50 秒；提踵 ≥30 次。"),
    ("周复盘", "每周日填「主观变化」和「下周调整」两列，其余数字由打卡表自动汇总，不要手改。"),
    ("颈肩自评", "1=很轻松 2=轻松 3=一般 4=偏僵 5=很僵。连续两周均值不降，说明动作选错或剂量不足，要调整方案。"),
    ("训练原则", "用力时呼气不憋气；离心（下放）慢、向心（发力）快；关节不锁死；无痛范围内完成。"),
    ("进阶顺序", "延长保持时间（40→60 秒）→ 改单侧 → 离心数 4 秒 → 加弹力带。加阻力优先于加幅度。"),
    ("立即停练", "出现刺痛、麻木、向手脚放射的疼，或头晕、眼前发黑，立刻停止并就医评估。"),
    ("高血压", "避免长时间静蹲与憋气用力，静蹲改为 20-30 秒、角度调浅，全程开口呼吸或低声数数。"),
    ("腰椎间盘突出", "避免弯腰触地、仰卧起坐、双腿同时抬起的动作；优先坐姿支撑、提踵、肩胛后缩。"),
    ("膝关节疼痛", "静蹲角度调浅至 120-140°，深蹲改为坐椅起身；疼痛加重即停。"),
    ("孕期", "避免仰卧类动作与长时间站立；以呼吸、踝泵、坐姿支撑为主，先咨询产科医生。"),
]
w4.cell(row=1, column=1, value="项目")
w4.cell(row=1, column=2, value="说明")
for i, (k, v) in enumerate(NOTES, start=2):
    w4.cell(row=i, column=1, value=k)
    w4.cell(row=i, column=2, value=v)
    for col in (1, 2):
        c = w4.cell(row=i, column=col)
        c.font = Font(name=FONT, size=10, color=XL_TITLE)
        c.border = Border(bottom=thin)
        c.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
    w4.row_dimensions[i].height = 30

for col in (1, 2):
    c = w4.cell(row=1, column=col)
    c.font = Font(name=FONT, size=11, bold=True, color="FFFFFFFF")
    c.fill = PatternFill("solid", fgColor=XL_HEAD)
    c.alignment = Alignment(horizontal="center", vertical="center")
    c.border = Border(bottom=thin)
w4.freeze_panes = "A2"

wb.properties.title = "办公室锻炼训练记录表"
# 本机无重算引擎，标记打开时全量重算，保证 Excel/WPS 一打开即算出结果
wb.calculation.fullCalcOnLoad = True
wb.save(OUT)
print("saved:", OUT)
