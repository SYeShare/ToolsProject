"""导出：直接回填现有报表模板，不另立格式。

模板列位（与 办公室锻炼训练记录表.xlsx 一致）：
A 日期  B 星期  C 起身次数  D 深蹲组数  E 静蹲  F 核心支撑  G 提踵  H 肩胛后缩  I 自评  J 完成率  K 备注
"""
from datetime import date, datetime, timedelta
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.formula import ArrayFormula

from . import exercises as ex_mod

SHEET_NAME = "每日打卡"
COL_DATE, COL_COUNT = 1, 3
COL_METRIC = {"squat": 4, "wall_sit": 5, "core": 6, "calf": 7, "scap": 8}
COL_SCORE, COL_NOTE = 9, 11

HEADERS = [
    ("日期", 12), ("星期", 7), ("起身次数\n(目标≥6)", 13), ("深蹲组数\n(目标≥3)", 13),
    ("静蹲(秒)\n(目标≥40)", 13), ("核心支撑(秒)\n(目标≥50)", 15),
    ("提踵(次)\n(目标≥30)", 13), ("肩胛后缩(次)\n(参考20)", 16),
    ("颈肩僵硬\n自评1-5", 13), ("当日完成率", 12), ("备注", 34),
]


def normalize_formulas(wb) -> int:
    """有些编辑器回写时会写成 <f>=IF(...)</f>，多出一个等号；
    读进来就是 '==IF'，再存回去 Excel 会认不出。这里统一抹平。"""
    fixed = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if isinstance(v, ArrayFormula):
                    text = v.text
                    cell.value = text[1:] if text.startswith("==") else text
                    fixed += 1
                elif isinstance(v, str) and v.startswith("=="):
                    cell.value = v[1:]
                    fixed += 1
    return fixed


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
            try:
                return datetime.strptime(value.strip(), fmt).date()
            except ValueError:
                continue
    return None


def _find_row(ws, target: date):
    for row in ws.iter_rows(min_row=2, min_col=COL_DATE, max_col=COL_DATE):
        cell = row[0]
        if cell.value is None:
            continue
        if _as_date(cell.value) == target:
            return cell.row
    return None


def _write_fallback_header(ws):
    for i, (name, width) in enumerate(HEADERS, start=1):
        c = ws.cell(row=1, column=i, value=name)
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="FF70AD47")
        c.font = Font(bold=True, color="FFFFFFFF")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[c.column_letter].width = width


def _fill_row(ws, row: int, target: date, metrics: dict, score, note: str, append=False):
    if append:
        ws.cell(row=row, column=COL_DATE, value=target).number_format = "yyyy-mm-dd"
        ws.cell(row=row, column=2, value=(
            f'=IF(A{row}="","",CHOOSE(WEEKDAY(A{row},2),"周一","周二","周三","周四","周五","周六","周日"))'
        ))
    # 0 一律留空：写 0 会被算作「已填」，反而拉低完成率
    if metrics.get("count"):
        ws.cell(row=row, column=COL_COUNT, value=metrics["count"])
    for key, col in COL_METRIC.items():
        val = metrics.get(key, 0)
        if val:
            ws.cell(row=row, column=col, value=val)
    if score:
        ws.cell(row=row, column=COL_SCORE, value=score)
    if note:
        ws.cell(row=row, column=COL_NOTE, value=note)


def export_day(store, target: date, template_path, out_path) -> dict:
    """把单日数据写进模板副本。返回 {'ok','row','file','reason'}。"""
    tpl = Path(template_path) if template_path else None
    use_template = bool(tpl and tpl.exists())

    if use_template:
        wb = load_workbook(str(tpl))
        ws = wb[SHEET_NAME] if SHEET_NAME in wb.sheetnames else wb.active
        normalize_formulas(wb)
        row = _find_row(ws, target)
        if row is None:
            return {"ok": False, "row": None, "file": None,
                    "reason": f"模板里没有 {target.isoformat()} 这一行，请确认日期在 4 周区间内"}
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = SHEET_NAME
        _write_fallback_header(ws)
        row = 2

    metrics = store.metrics(target.isoformat())
    self_info = store.get_self(target.isoformat())
    _fill_row(ws, row, target, metrics, self_info.get("score"),
              self_info.get("note") or "", append=not use_template)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out))
    return {"ok": True, "row": row, "file": str(out),
            "reason": "" if use_template else "未找到模板，已生成新表"}


def export_range(store, start: date, end: date, template_path, out_path) -> dict:
    """区间导出：逐日写入同一份副本。"""
    tpl = Path(template_path) if template_path else None
    use_template = bool(tpl and tpl.exists())

    if use_template:
        wb = load_workbook(str(tpl))
        ws = wb[SHEET_NAME] if SHEET_NAME in wb.sheetnames else wb.active
        normalize_formulas(wb)
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = SHEET_NAME
        _write_fallback_header(ws)

    days = store.days_between(start, end)
    filled, missing = 0, []
    next_row = ws.max_row + 1 if not use_template else 0

    for day_str in days:
        d = date.fromisoformat(day_str)
        if use_template:
            row = _find_row(ws, d)
            if row is None:
                missing.append(day_str)
                continue
            append = False
        else:
            row, append = next_row, True
            next_row += 1
        metrics = store.metrics(day_str)
        info = store.get_self(day_str)
        _fill_row(ws, row, d, metrics, info.get("score"),
                  info.get("note") or "", append=append)
        filled += 1

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out))
    return {"ok": True, "filled": filled, "missing": missing, "file": str(out),
            "range": f"{start.isoformat()} ~ {end.isoformat()}"}


def week_bounds(ref: date = None):
    """本周一 ~ 本周日。"""
    ref = ref or date.today()
    monday = ref - timedelta(days=ref.weekday())
    return monday, monday + timedelta(days=6)
