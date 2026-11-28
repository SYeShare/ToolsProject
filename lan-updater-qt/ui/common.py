"""共用样式与工具函数。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QLabel, QTableWidgetItem, QWidget

# 与 Web 版保持同一套配色
C_BG = "#f4f6f9"
C_CARD = "#ffffff"
C_LINE = "#e3e8ef"
C_TEXT = "#1c2430"
C_TEXT2 = "#5b6472"
C_TEXT3 = "#8b95a5"
C_PRIMARY = "#2563eb"
C_OK = "#12855f"
C_WARN = "#b45309"
C_ERR = "#c2261d"

QSS = """
QWidget { font-family: "Microsoft YaHei", "Segoe UI"; font-size: 13px; color: %(text)s; }
QMainWindow, QDialog { background: %(bg)s; }
QWidget#Sidebar { background: #171b23; }
QWidget#Content { background: %(bg)s; }

QLabel#Title { font-size: 18px; font-weight: 600; }
QLabel#Hint { color: %(text2)s; font-size: 12px; }
QLabel#Dim { color: %(text3)s; font-size: 12px; }
QLabel#Brand { color: #f1f4f9; font-size: 14px; font-weight: 600; }

QPushButton {
    background: %(card)s; border: 1px solid #ccd4e0; border-radius: 6px;
    padding: 6px 14px; color: %(text)s;
}
QPushButton:hover { background: #f0f4fa; }
QPushButton:pressed { background: #e6ecf5; }
QPushButton:disabled { color: #a8b2c1; background: #f3f5f8; border-color: #e0e5ec; }
QPushButton#Primary { background: %(primary)s; border-color: %(primary)s; color: #fff; }
QPushButton#Primary:hover { background: #1d4ed8; }
QPushButton#Primary:disabled { background: #9db8f0; border-color: #9db8f0; color: #f0f4ff; }
QPushButton#Small { padding: 3px 9px; font-size: 12px; }
QPushButton#Link { border: 0; background: transparent; color: %(primary)s; padding: 2px 4px; }
QPushButton#Link:hover { text-decoration: underline; background: transparent; }

QWidget#Sidebar QPushButton {
    background: transparent; border: 1px solid #2f3a4a; border-radius: 6px;
    color: #b9c3d2; padding: 5px 10px; font-size: 12px;
}
QWidget#Sidebar QPushButton:hover { background: #1f2430; color: #ffffff; }
QWidget#Sidebar QPushButton:pressed { background: #262d3a; }

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: %(card)s; border: 1px solid #ccd4e0; border-radius: 6px;
    padding: 5px 8px; selection-background-color: %(primary)s;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: %(primary)s; }
QLineEdit:read-only { background: #f7f9fc; color: %(text2)s; }
QComboBox { padding-right: 4px; }
QComboBox QAbstractItemView {
    background: %(card)s; border: 1px solid %(line)s; selection-background-color: #eaf1ff;
    selection-color: %(text)s; outline: 0;
}

QTableWidget, QTreeWidget {
    background: %(card)s; border: 1px solid %(line)s; border-radius: 8px;
    gridline-color: #eef1f5; selection-background-color: #eaf1ff;
    selection-color: %(text)s;
}
QHeaderView::section {
    background: #f7f9fc; border: 0; border-bottom: 1px solid %(line)s;
    border-right: 1px solid #eef1f5; padding: 6px 8px; color: %(text2)s;
    font-size: 12px; font-weight: normal;
}
QTableWidget::item { padding: 3px 6px; }

QProgressBar {
    border: 1px solid %(line)s; border-radius: 4px; background: #eef2f8;
    height: 8px; text-align: center; color: transparent;
}
QProgressBar::chunk { background: %(primary)s; border-radius: 3px; }

QPlainTextEdit#Log {
    background: #1f2733; color: #c8d4e2; border: 1px solid #2b3442;
    border-radius: 6px; font-family: Consolas, "Courier New", monospace; font-size: 11px;
}

QListWidget#Steps { background: transparent; border: 0; outline: 0; }
QListWidget#Steps::item {
    color: #c8d0dc; padding: 9px 10px; border-radius: 6px; margin: 1px 0;
}
QListWidget#Steps::item:hover { background: #1f2430; }
QListWidget#Steps::item:selected { background: #1f2430; color: #ffffff; }

QCheckBox { spacing: 6px; }
QCheckBox::indicator { width: 14px; height: 14px; }
QGroupBox {
    border: 1px solid %(line)s; border-radius: 8px;
    margin-top: 0; padding: 10px 12px 12px 12px; background: transparent;
}
QLabel#Caption { color: %(text2)s; font-size: 12px; font-weight: 600; padding: 0 0 2px 0; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #c9d2df; border-radius: 5px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: #aab6c6; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; }
QScrollBar::handle:horizontal { background: #c9d2df; border-radius: 5px; min-width: 24px; }

QStatusBar { background: %(card)s; border-top: 1px solid %(line)s; color: %(text2)s; font-size: 11px; }
QStatusBar::item { border: 0; }
""" % {
    "bg": C_BG, "card": C_CARD, "line": C_LINE, "text": C_TEXT,
    "text2": C_TEXT2, "text3": C_TEXT3, "primary": C_PRIMARY,
}


def human_size(n) -> str:
    if n is None:
        return "-"
    units = ["B", "KB", "MB", "GB", "TB"]
    v = float(n)
    i = 0
    while v >= 1024 and i < len(units) - 1:
        v /= 1024.0
        i += 1
    return ("%.0f %s" % (v, units[i])) if i == 0 else ("%.1f %s" % (v, units[i]))


def mono_font(size: int = 11) -> QFont:
    f = QFont("Consolas")
    f.setStyleHint(QFont.Monospace)
    f.setPointSize(size)
    return f


def label(text: str, kind: str = "") -> QLabel:
    lb = QLabel(text)
    if kind == "title":
        lb.setObjectName("Title")
    elif kind == "hint":
        lb.setObjectName("Hint")
    elif kind == "dim":
        lb.setObjectName("Dim")
    elif kind == "caption":
        lb.setObjectName("Caption")
    return lb


def item(text: str, editable: bool = False, align=None) -> QTableWidgetItem:
    it = QTableWidgetItem(str(text))
    if not editable:
        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    if align is not None:
        it.setTextAlignment(align)
    return it


def check_item(checked: bool, editable: bool = True) -> QTableWidgetItem:
    it = QTableWidgetItem()
    it.setFlags((it.flags() | Qt.ItemIsUserCheckable | (Qt.ItemIsEditable if editable else 0))
                & ~Qt.ItemIsEditable)
    it.setCheckState(Qt.Checked if checked else Qt.Unchecked)
    return it


def color_item(text: str, color: str) -> QTableWidgetItem:
    it = QTableWidgetItem(str(text))
    it.setForeground(QColor(color))
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    return it


class Worker(QThread):
    """把耗时动作放后台跑，避免探针 / 网络目录把界面卡住。

    done/failed 在调用方线程外发射，槽函数里更新界面是安全的（Qt 自动排队）。
    """

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            self.done.emit(self._fn())
        except Exception as e:  # noqa: BLE001 - 后台任务统一把异常变成提示
            self.failed.emit(str(e) or e.__class__.__name__)


class Card(QWidget):
    """白底卡片容器（只标记 objectName 给 QSS 用）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            "QWidget#Card { background: %s; border: 1px solid %s; border-radius: 9px; }"
            % (C_CARD, C_LINE)
        )
        self.setObjectName("Card")
