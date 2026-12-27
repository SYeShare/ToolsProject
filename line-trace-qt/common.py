from __future__ import annotations

from datetime import datetime
from queue import SimpleQueue, Empty
from workers import Background

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
)

STYLE = """
QWidget { color: #193446; font-size: 10pt; }
QMainWindow, QDialog { background: #f2f5f8; }
QLabel#title { font-size: 18pt; font-weight: 700; color: #12354d; }
QLabel#metric { font-size: 17pt; font-weight: bold; }
QLabel#muted { color: #506877; font-size: 9pt; }
QFrame#card { border: 1px solid #dce4ea; background: white; border-radius: 8px; }
QLineEdit, QSpinBox, QDateEdit, QComboBox, QPlainTextEdit {
    border: 1px solid #cfdce6; background: white; padding: 5px; border-radius: 5px; }
QLineEdit:focus, QComboBox:focus { border: 1px solid #177b86; }
QPushButton { background: white; padding: 6px 13px; border: 1px solid #c6d6df;
    border-radius: 5px; font-weight: 500; }
QPushButton:hover { background: #e7f4f5; border-color: #16858b; }
QPushButton#primary { color: white; background: #126d76; border: 1px solid #126d76; }
QPushButton#primary:hover { background: #075860; }
QPushButton:disabled { background: #e5ecf0; color: #92a2ad; }
QTableWidget { border: 1px solid #d7e2eb; background: #ffffff;
    alternate-background-color: #f5f9fb; selection-background-color: #cff0f2;
    selection-color: #142c3c; }
QHeaderView::section { background: #e9eff4; color: #355369; padding: 8px;
    text-align: left; border: 0; border-bottom: 1px solid #d2dfe6; font-weight: bold; }
QTabWidget::pane { border: 0; background: white; }
QTabBar::tab { padding: 10px 17px; color: #506577; }
QTabBar::tab:selected { background: white; color: #075860; border-bottom: 3px solid #147d82; }
QMenu { background: white; padding: 4px; }
QMenu::item { padding: 6px 16px; }
QMenu::item:selected { background: #d9eff0; }
QToolTip { background: #ffffff; padding: 4px; }
"""
GREEN = "#08704b"
RED = "#b63837"
AMBER = "#985207"
COLORS = {"OK": GREEN, "NG": RED, "部分NG": RED, "NA": AMBER, "部分": AMBER,
          "疑似剔除": AMBER, "缺站记录": AMBER, "待同步": AMBER, "已到齐": GREEN,
          "流转中": "#175e99", "—": "#8495a1", "正常": GREEN, "需关注": AMBER,
          "警告": AMBER, "无条码": AMBER, "疑似重复触发": AMBER, "缺站": AMBER,
          "NG 检测": RED, "读取失败": RED, "列异常": RED, "无文件": AMBER, "补采中": AMBER}


def clock(stamp):
    return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M:%S") if stamp else "—"


def label(text, role="muted", wrap=False):
    item = QLabel()
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setText(text)
    item.setObjectName(role)
    item.setWordWrap(wrap)
    return item


def button(text, action, primary=False):
    btn = QPushButton(text)
    if primary:
        btn.setObjectName("primary")
    btn.setAutoDefault(False)
    btn.clicked.connect(action)
    return btn


def table(headers):
    view = QTableWidget(0, len(headers))
    view.setHorizontalHeaderLabels(headers)
    view.verticalHeader().hide()
    view.verticalHeader().setDefaultSectionSize(36)
    view.horizontalHeader().setStretchLastSection(True)
    view.horizontalHeader().setMinimumSectionSize(68)
    view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    view.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    view.setAlternatingRowColors(True)
    view.setShowGrid(False)
    view.setWordWrap(False)
    return view


def put(view, row, col, value, hint="", center=False):
    item = QTableWidgetItem(str(value))
    item.setToolTip(hint or str(value))
    if center:
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    if value in COLORS:
        item.setForeground(QColor(COLORS[value]))
        font = item.font()
        font.setBold(True)
        item.setFont(font)
    view.setItem(row, col, item)
    return item


class Inbox(QObject):
    """后台只写 Python 队列。窗口关闭不等待 SMB，也不从线程回调已销毁控件。"""
    def __init__(self, parent):
        super().__init__(parent)
        self.events = SimpleQueue()
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.receive)
        self.timer.start()

    def run(self, work, done):
        events = self.events

        def execute():
            try:
                data, error = work(), ""
            except Exception as exc:
                data, error = None, f"{type(exc).__name__} · {exc}"
            events.put((done, data, error))

        Background(target=execute, name="local-query-or-preview", daemon=True).start()

    def receive(self):
        while True:
            try:
                done, data, error = self.events.get_nowait()
            except Empty:
                return
            done(data, error)
