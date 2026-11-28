"""修复模板里被编辑器多写一个等号的公式（<f>=IF(...)</f> 导致 '==IF'）。

用法：python fix_template.py [xlsx 路径]
不传路径时使用「办公室锻炼训练记录表.xlsx」。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from openpyxl import load_workbook

from core.exporter import normalize_formulas
from core.paths import DEFAULT_TEMPLATE


def main() -> int:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_TEMPLATE
    if not target.exists():
        print(f"找不到文件：{target}")
        return 1
    try:
        wb = load_workbook(str(target))
        fixed = normalize_formulas(wb)
        if not fixed:
            print("没有需要修复的公式。")
            return 0
        wb.save(str(target))
    except PermissionError:
        print("文件被占用（可能正在预览/Excel 中打开），请关闭后重试。")
        return 2
    print(f"已修复 {fixed} 个公式单元格：{target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
