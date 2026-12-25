# -*- coding: utf-8 -*-
"""PySide6 GUI 入口：连接组管理、启停控制、实时统计与日志。

界面为扁平化风格：中性灰底 + 白色卡片 + 主色 #185FA5，无渐变与阴影。
启动方式：
    python -m plc_simulator.gui
    python -m plc_simulator.gui --scenario scenarios/example.json
"""

from __future__ import annotations

import argparse
import copy
import html
import sys
import time
from pathlib import Path

from PySide6.QtCore import (QMimeData, QPoint, QPointF, QSettings, QSize, Qt,
                            QTimer, Signal)
from PySide6.QtGui import QColor, QCursor, QDrag, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog,
    QFrame, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QPlainTextEdit,
    QPushButton, QScrollArea, QSpinBox, QSplitter,
    QSystemTrayIcon, QTabWidget, QTableWidget, QTableWidgetItem, QToolButton,
    QVBoxLayout, QWidget,
)

from . import version_text
from .core import (Event, FrameTail, GroupConfig, ProtocolFormat,
                   Scenario, SimEngine, clear_session, default_scenario,
                   export_events_csv, export_stats_csv, load_scenario,
                   load_session, save_scenario, save_session)
from .instance import InstanceGuard, force_foreground
from .test_panel import TestPanel
from .template_tools import template_tools
from .core.sync import Cohort
from collections import deque
from itertools import islice

_MAX_LOG_BLOCKS = 5000
_MAX_EVENTS = 50_000
# 程序目录根（开发目录或离线包目录）：上次会话快照与默认场景目录都以它为基准，
# 便携版整个目录拷走后状态跟着走，多份副本互不干扰。
_APP_ROOT = Path(__file__).resolve().parent.parent
# 界面偏好的 QSettings 归属（写在 %APPDATA%\EbsVision\PLCSimulator.ini）
_PREFS_ORG = "EbsVision"
_PREFS_APP = "PLCSimulator"

_KIND_COLORS = {
    "send": "#185FA5", "result": "#3B6D11", "busy": "#854F0B",
    "fqf": "#A32D2D", "timeout": "#A32D2D", "error": "#A32D2D",
    "conn": "#0F6E56", "disconn": "#993556", "ready": "#8A95A3",
    "info": "#8A95A3",
}

THEME_QSS = """
QWidget { font-family: "Microsoft YaHei UI"; font-size: 12px; color: #1D2733; }
QWidget#root { background: #F3F5F7; }
QFrame#topbar { background: #FFFFFF; border: none; border-bottom: 1px solid #E4E7EC; }
QFrame#toolbar { background: #FFFFFF; border: none; border-bottom: 1px solid #E4E7EC; }
QLabel#appTitle { font-size: 14px; font-weight: 500; }
QLabel#appVer { color: #6B7684; font-size: 12px; }
QLabel#scenarioTag { color: #3A4553; font-size: 11px; background: #F3F5F7;
    border: 1px solid #E4E7EC; border-radius: 4px; padding: 2px 8px; }
QLabel[class="metric"] { color: #6B7684; font-size: 11px; }
QFrame[class="card"] { background: #FFFFFF; border: 1px solid #E4E7EC; border-radius: 8px; }
QLabel[class="cardTitle"] { color: #5F6B7A; font-size: 11px; font-weight: 500; }
QLabel[class="fieldLabel"] { color: #6B7684; font-size: 11px; }
QLabel[class="hint"] { color: #8A95A3; font-size: 11px; }
QPushButton { background: #FFFFFF; border: 1px solid #D5DAE1; border-radius: 6px;
    padding: 5px 12px; color: #3A4553; font-size: 12px; }
QPushButton:hover { background: #F7F8FA; border-color: #C6CDD6; }
QPushButton:pressed { background: #EEF1F4; }
QPushButton:disabled { color: #AEB6C0; border-color: #E4E7EC; }
QPushButton[variant="primary"] { background: #185FA5; border: 1px solid #185FA5;
    color: #FFFFFF; font-weight: 500; }
QPushButton[variant="primary"]:hover { background: #1A6BB8; border-color: #1A6BB8; }
QPushButton[variant="primary"]:disabled { background: #BCCADC; border-color: #BCCADC;
    color: #FFFFFF; }
QPushButton[variant="danger"] { color: #A32D2D; border: 1px solid #E9C4C4; }
QPushButton[variant="danger"]:hover { background: #FCEBEB; }
QPushButton[variant="danger"]:disabled { color: #D8B5B5; border-color: #F0E3E3; }
QPushButton[layoutBtn="true"]:checked { background: #EEF4FB; border-color: #C9DDF2;
    color: #185FA5; }
QPushButton[layoutBtn="true"]:checked:hover { background: #E3EDF9; border-color: #B7D2EE; }
QToolButton#pinButton { background-color: transparent; border: 1px solid transparent;
    border-radius: 4px; padding: 3px; }
QToolButton#pinButton:hover { background-color: #F0F3F7; border-color: #E4E7EC; }
QToolButton#pinButton:checked { background-color: #EEF4FB; border-color: #C9DDF2; }
QToolButton#pinButton:checked:hover { background-color: #E3EDF9; border-color: #B7D2EE; }
QToolButton#liteButton { background: transparent; border: 1px solid #D5DAE1; border-radius: 4px;
    padding: 3px 8px; color: #3A4553; font-size: 11px; }
QToolButton#liteButton:hover { background: #F7F8FA; border-color: #C6CDD6; }
QToolButton#liteButton:checked { background: #EEF4FB; border-color: #C9DDF2; color: #185FA5; }
QFrame#liteBar { background: #FFFFFF; border: none; border-bottom: 1px solid #E4E7EC; }
QLineEdit, QSpinBox, QComboBox { background: #F7F8FA; border: 1px solid #E4E7EC;
    border-radius: 4px; padding: 3px 6px; font-size: 12px; }
QLineEdit:focus, QSpinBox:focus, QComboBox:focus { border-color: #185FA5; background: #FFFFFF; }
QComboBox::drop-down { border: none; width: 18px; }
QComboBox QAbstractItemView { background: #FFFFFF; border: 1px solid #E4E7EC;
    selection-background-color: #EEF4FB; selection-color: #185FA5; outline: none; }
QPlainTextEdit { background: #F7F8FA; border: 1px solid #E4E7EC; border-radius: 4px; }
QPlainTextEdit#templateEdit { font-family: Consolas; font-size: 12px; }
QPlainTextEdit#logView, QPlainTextEdit#rawView { background: #FBFCFD; border: none;
    font-family: Consolas; font-size: 12px; }
QListWidget#groupList { background: #FFFFFF; border: 1px solid #E4E7EC; border-radius: 8px;
    padding: 4px; outline: none; }
QListWidget#groupList::item { border-radius: 6px; margin: 2px; }
QListWidget#groupList::item:hover { background: #F7F8FA; }
QListWidget#groupList::item:selected { background: #EEF4FB; }
QLabel#groupName { font-size: 12px; font-weight: 500; }
QLabel#groupSub { font-size: 11px; color: #6B7684; }
QTableWidget { background: #FFFFFF; alternate-background-color: #FAFBFC; border: none;
    gridline-color: transparent; outline: none; }
QHeaderView::section { background: #FFFFFF; color: #6B7684; border: none;
    border-bottom: 1px solid #E4E7EC; padding: 5px 4px; font-size: 11px; font-weight: 500; }
QTableWidget::item { padding: 3px 4px; border-bottom: 1px solid #F0F2F5; }
QTableWidget::item:selected { background: #EEF4FB; color: #185FA5; }
QTabWidget::pane { border: none; background: #FFFFFF; }
QTabBar::tab { background: transparent; padding: 7px 12px; color: #6B7684;
    border-bottom: 2px solid transparent; font-size: 12px; }
QTabBar::tab:selected { color: #185FA5; border-bottom: 2px solid #185FA5; font-weight: 500; }
QTabBar::tab:hover { color: #1D2733; }
QStatusBar { background: #F7F8FA; border-top: 1px solid #E4E7EC; }
QStatusBar QLabel { color: #6B7684; font-size: 11px; }
QScrollArea { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #CBD2DB; border-radius: 4px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: #B4BDC8; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #CBD2DB; border-radius: 4px; min-width: 28px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QSplitter::handle { background: #F3F5F7; }
QMenu { background: #FFFFFF; border: 1px solid #E4E7EC; border-radius: 6px; padding: 4px; }
QMenu::item { padding: 5px 18px 5px 12px; border-radius: 4px; font-size: 12px; }
QMenu::item:selected { background: #EEF4FB; color: #185FA5; }
"""


def _field_label(text: str) -> QLabel:
    lb = QLabel(text)
    lb.setProperty("class", "fieldLabel")
    return lb


def _pair(text: str, field: QWidget) -> QWidget:
    """字段对：label + 输入控件水平排列，整体显隐的原子单元。

    发送节拍卡片按模式显隐时以 pair 为单位 setVisible，隐藏后行高完全
    收缩，不留空格子（QGridLayout 直接藏 cell 会残留行距）。
    """
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    lb = _field_label(text)
    lb.setMinimumWidth(72)
    lay.addWidget(lb)
    lay.addWidget(field)
    return w


_ASSET_DIR = Path(__file__).resolve().parent / "assets"
_ICON_FILE = _ASSET_DIR / "app.ico"
_APP_ICON: QIcon | None = None


def _app_icon() -> QIcon:
    """应用图标（assets/app.ico，由 assets/make_icon.py 生成）。

    文件缺失时返回空 QIcon，不影响启动。
    """
    global _APP_ICON
    if _APP_ICON is None:
        _APP_ICON = QIcon(str(_ICON_FILE)) if _ICON_FILE.exists() else QIcon()
    return _APP_ICON


def _tray_available() -> bool:
    """系统是否有托盘区域（部分远程桌面/精简系统没有）。

    单独包一层便于判断与测试；没有托盘时「关闭到托盘」直接置灰不可选。
    """
    return QSystemTrayIcon.isSystemTrayAvailable()


def _pin_icon(active: bool) -> QIcon:
    """顶栏「置顶」图标：一道横杠 + 向上箭头，选中时用主色。"""
    size, dpr = 16, 2
    pixmap = QPixmap(size * dpr, size * dpr)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.scale(dpr, dpr)
    pen = QPen(QColor("#185FA5" if active else "#5F6B7A"), 1.5)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.drawLine(QPointF(3.5, 3.2), QPointF(12.5, 3.2))
    painter.drawLine(QPointF(8.0, 12.8), QPointF(8.0, 6.4))
    painter.drawLine(QPointF(5.0, 9.4), QPointF(8.0, 6.4))
    painter.drawLine(QPointF(11.0, 9.4), QPointF(8.0, 6.4))
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return QIcon(pixmap)


class _Card(QFrame):
    """白面圆角卡片：标题（可选右侧提示）+ 内容网格。

    fill=True 时内容区吸收全部剩余高度（列表/表格/日志类卡片）；
    fill=False 时内容顶部对齐（配置表单类卡片）。
    hint 与标题同一行右对齐，不独占一行——并排半宽时省出纵向空间给内容。
    """

    def __init__(self, title: str, fill: bool = False, hint: str = "") -> None:
        super().__init__()
        self.setProperty("class", "card")
        self.setAttribute(Qt.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 12)
        outer.setSpacing(8)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        caption = QLabel(title)
        caption.setProperty("class", "cardTitle")
        head.addWidget(caption)
        head.addStretch(1)
        self.hint_label: QLabel | None = None
        if hint:
            lb = QLabel(hint)
            lb.setProperty("class", "hint")
            lb.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            head.addWidget(lb)
            self.hint_label = lb
        outer.addLayout(head)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(7)
        outer.addLayout(self.grid)
        if fill:
            self.grid.setRowStretch(0, 1)
        else:
            outer.addStretch(1)


class _GroupList(QListWidget):
    """连接组列表：支持拖动调整顺序。

    条目通过 setItemWidget 放了自定义控件，交给 Qt 默认的内部移动会丢失控件，
    因此这里不执行真正的移动，只在 dropEvent 里算出目标行后发出 reordered，
    由主窗口统一重排数据并重建列表。

    两个必须自己处理的地方：
    - 拖动源行要在 startDrag 时记下来。dropEvent 里的 currentRow() 不可靠——
      Qt 在拖拽过程中可能改变当前行，导致 src 与 target 相同而漏掉重排；
    - 拖拽要以 Copy 语义执行。Qt 的 InternalMove 在 drag.exec 返回 MoveAction 后
      会调用 clearOrRemove 删掉源行，而这里的条目控件不会跟着迁移，表现就是
      「拖动哪个，哪个就不显示」。真正的顺序调整由 reordered → 主窗口重建完成。
    """

    reordered = Signal(int, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setDropIndicatorShown(True)
        self._drag_src = -1

    def startDrag(self, supportedActions) -> None:  # noqa: N802 - Qt 回调
        row = self.currentRow()
        item = self.item(row) if row >= 0 else None
        if item is None:
            return
        self._drag_src = row
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData("application/x-plc-group", str(row).encode("ascii"))
        drag.setMimeData(mime)
        # 必须同时声明 Move 与 Copy：InternalMove 的 dragMoveEvent 要求
        # possibleActions 含 MoveAction，否则拖拽会被直接拒绝；而 drop 时要
        # setDropAction(CopyAction) 让 exec 返回 Copy，才不会触发基类的
        # clearOrRemove 删掉源行。
        drag.exec(Qt.MoveAction | Qt.CopyAction)

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt 回调
        src = self._drag_src
        pos = event.position().toPoint()
        index = self.indexAt(pos)
        if index.isValid():
            target = index.row()
            if pos.y() > self.visualRect(index).center().y():
                target += 1
        else:
            target = self.count()  # 拖到空白处 → 末尾
        event.setDropAction(Qt.CopyAction)
        event.accept()  # 不接受默认移动，条目与控件原样保留
        self._drag_src = -1
        if src < 0:
            return
        if target > src:
            target -= 1
        target = max(0, min(target, self.count() - 1))
        # 即使 target == src 也要通知一次：主窗口会按数据重建列表，
        # 顺带把拖拽可能留下的视图残留清掉。
        QTimer.singleShot(0, lambda: self.reordered.emit(src, target))


class _LogView(QPlainTextEdit):
    """日志视图：保留标准右键菜单（复制/全选），末尾追加「清空统计」。"""

    clearRequested = Signal()

    def append_batch(self, chunks: list[str]) -> None:
        """一次追加一批已渲染好的 HTML 行（每行一个 <div>，仍按块计数裁剪）。

        逐条 appendHtml 在高频事件下会把 UI 线程吃满（实测 3000 条约 188 ms，
        合并后 33–56 ms）。顺带保留阅读位置：用户向上翻看历史时不再被新日志
        拽回底部，滚回底部即恢复自动跟随。
        """
        if not chunks:
            return
        bar = self.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        keep = bar.value()
        self.appendHtml("".join(f"<div>{c}</div>" for c in chunks))
        if not at_bottom:
            bar.setValue(min(keep, bar.maximum()))

    def contextMenuEvent(self, event) -> None:  # noqa: N802 - Qt 回调
        menu = self.createStandardContextMenu()
        menu.setParent(self)
        menu.addSeparator()
        act_clear = menu.addAction("清空统计")
        act_clear.triggered.connect(lambda: self.clearRequested.emit())
        menu.exec(event.globalPos())
        menu.deleteLater()


class MainWindow(QMainWindow):
    def __init__(self, scenario_path: str | None = None) -> None:
        super().__init__()
        self.setWindowTitle("PLC TCP 并发模拟器")
        self.setWindowIcon(_app_icon())
        # 默认并排宽度：启动按实测算一次，窗口缩放时跟随（用户拖过分隔条后即交出控制权）
        self._side_defaults_applied = False
        self._side_user_adjusted = False
        self._align_pending = False
        self.tray: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._quitting = False  # 区分「收进托盘」与真正退出（closeEvent 用）
        self.resize(1320, 920)

        self.engine = SimEngine()
        self._events = deque(maxlen=_MAX_EVENTS)
        self._rebuilding = False  # 配置表单回填时屏蔽 change 信号
        self._run_epoch = 0.0
        self._last_group_sig: tuple[str, ...] | None = None  # 组状态签名（三态）
        self._scenario_path: Path | None = None  # 当前场景文件；None=内置示例
        self._session_restored = False  # 当前内容来自上次会话快照
        # 丢帧率告警：0 = 关闭；armed 防止同一次超阈值反复弹气泡（掉回阈值下再武装）
        self._alert_limit = self._load_alert_limit()
        self._alert_armed = True
        self._alert_last = 0.0

        scenario = None
        if scenario_path:
            try:
                scenario = load_scenario(scenario_path)
                # 启动参数常是相对路径（run_gui.bat 传 scenarios/example.json），
                # 统一成绝对路径：标题/tooltip/保存对话框预填都不受工作目录影响
                self._scenario_path = Path(scenario_path).resolve()
            except Exception as exc:  # noqa: BLE001 - 提示用户即可
                self._startup_error = f"场景加载失败: {exc}"
        else:
            # 没给 --scenario 时恢复上次退出前的场景（含未保存的修改）；
            # 快照缺失/损坏时返回 None，退回内置示例，不影响启动。
            restored = load_session(_APP_ROOT)
            if restored is not None:
                scenario, source = restored
                self._session_restored = True
                self._scenario_path = self._resolve_scenario_source(source)
        if scenario is None:
            scenario = default_scenario()
        self.engine.load_scenario(scenario)

        self._build_ui()
        self._refresh_group_list()
        self._update_scenario_view()

        if self._session_restored:
            self._status_info(
                "已恢复上次退出前的场景（含未保存的修改）；右键顶部场景名可回到内置示例")

        if getattr(self, "_startup_error", ""):
            self._status_error(self._startup_error)

        # 批量事件消费 + 统计刷新（低频批量，避免高频 UI 开销）
        self._event_timer = QTimer(self)
        self._event_timer.setInterval(100)
        self._event_timer.timeout.connect(self._drain_events)
        self._event_timer.start()
        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(500)
        self._stats_timer.timeout.connect(self._refresh_stats)
        self._stats_timer.start()

    # ---------------------------------------------------------------- UI

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("root")
        central.setAttribute(Qt.WA_StyledBackground, True)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.topbar = self._build_topbar()
        self.toolbar = self._build_toolbar()
        self.lite_bar = self._build_lite_bar()
        self.lite_bar.setVisible(False)
        root.addWidget(self.topbar)
        root.addWidget(self.lite_bar)
        root.addWidget(self.toolbar)

        body = QWidget()
        body.setObjectName("root")
        body.setAttribute(Qt.WA_StyledBackground, True)
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(10, 10, 10, 8)
        body_lay.setSpacing(0)

        # 主分隔：上（组列表+配置）/ 下（统计+日志）。
        # 下半区默认左右并排（工具栏「统计·日志 并排」按钮的勾选态），
        # 首次显示后按上方「报文模板」卡实测宽度对齐两列，见 _apply_default_side_widths。
        self.main_splitter = QSplitter(Qt.Vertical)
        self.main_splitter.setHandleWidth(10)
        self.bottom_splitter = QSplitter(Qt.Horizontal)
        self.bottom_splitter.setHandleWidth(10)
        self.upper_panel = self._build_upper()
        self.stats_card = self._build_stats_card()
        self.log_card = self._build_log_card()
        self.bottom_splitter.addWidget(self.stats_card)
        self.bottom_splitter.addWidget(self.log_card)
        self.bottom_splitter.splitterMoved.connect(self._on_bottom_splitter_moved)
        self.main_splitter.addWidget(self.upper_panel)
        self.main_splitter.addWidget(self.bottom_splitter)
        self.main_splitter.setStretchFactor(0, 3)
        self.main_splitter.setStretchFactor(1, 4)
        self.main_splitter.setSizes([420, 430])
        # 首帧占位尺寸；show() 之后按「报文模板」卡实测宽度重算（见 showEvent）
        self.bottom_splitter.setSizes([720, 560])
        self._stack_bottom_sizes = [230, 200]   # 上下堆叠时的记忆尺寸
        self._side_bottom_sizes = [720, 560]    # 左右并排时的记忆尺寸（首帧后为实测值）
        body_lay.addWidget(self.main_splitter)
        root.addWidget(body, stretch=1)

        self._build_statusbar()

    def _build_topbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("topbar")
        bar.setFixedHeight(44)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 0, 14, 0)
        lay.setSpacing(8)

        logo = QLabel()
        logo.setFixedSize(18, 18)
        logo.setPixmap(_app_icon().pixmap(18, 18))
        lay.addWidget(logo)

        title = QLabel("PLC TCP 并发模拟器")
        title.setObjectName("appTitle")
        lay.addWidget(title)

        # 当前场景文件名：加载/保存后更新，超长中间省略（保留扩展名），
        # tooltip 给完整路径；未关联文件时显示「内置示例」/「上次会话」。
        # 右键可恢复内置示例并清除上次会话快照。
        self.lbl_scenario = QLabel("内置示例")
        self.lbl_scenario.setObjectName("scenarioTag")
        self.lbl_scenario.setMaximumWidth(240)
        self.lbl_scenario.setCursor(Qt.PointingHandCursor)
        self.lbl_scenario.setContextMenuPolicy(Qt.CustomContextMenu)
        self.lbl_scenario.customContextMenuRequested.connect(self._scenario_menu)
        lay.addWidget(self.lbl_scenario)

        self.btn_lite = QToolButton()
        self.btn_lite.setObjectName("liteButton")
        self.btn_lite.setCheckable(True)
        self.btn_lite.setText("轻量模式")
        self.btn_lite.setCursor(Qt.PointingHandCursor)
        self.btn_lite.setToolTip(
            "轻量模式：只保留收发数据窗口与启停按钮，窗口缩为小窗，便于贴在调试界面旁观察")
        self.btn_lite.toggled.connect(self._toggle_lite)
        lay.addWidget(self.btn_lite)
        lay.addStretch(1)

        # 版本放顶栏中间：现场最常问「这台装的是哪一版」，一眼看日期即可，
        # 不需要跑脚本。值取自同目录 version.json / build-info.json（toolver 盖章）。
        ver = QLabel(version_text())
        ver.setObjectName("appVer")
        ver.setToolTip("版本与构建时间来自目录内 build-info.json（每次打包自动更新）；"
                       "要确认与最新包是否逐文件相同，运行 tools\\Check-ToolVersion.ps1")
        lay.addWidget(ver)
        lay.addStretch(1)

        self.topbar_metrics = QWidget()
        metrics = QHBoxLayout(self.topbar_metrics)
        metrics.setContentsMargins(0, 0, 0, 0)
        metrics.setSpacing(8)
        self.lbl_m_conn = QLabel("运行 0 连接")
        self.lbl_m_conn.setProperty("class", "metric")
        self.lbl_m_events = QLabel("事件 0")
        self.lbl_m_events.setProperty("class", "metric")
        self.lbl_m_drop = QLabel("丢帧 0.0%")
        self.lbl_m_drop.setProperty("class", "metric")
        metrics.addWidget(self.lbl_m_conn)
        metrics.addWidget(self._vline())
        metrics.addWidget(self.lbl_m_events)
        metrics.addWidget(self._vline())
        metrics.addWidget(self.lbl_m_drop)
        metrics.addWidget(self._vline())
        lay.addWidget(self.topbar_metrics)

        self.btn_pin = QToolButton()
        self.btn_pin.setObjectName("pinButton")
        self.btn_pin.setCheckable(True)
        self.btn_pin.setAutoRaise(True)
        self.btn_pin.setIconSize(QSize(16, 16))
        self.btn_pin.setCursor(Qt.PointingHandCursor)
        self.btn_pin.setToolTip("窗口置顶：让本窗口始终压在其他窗口之上")
        self.btn_pin.setIcon(_pin_icon(False))
        self.btn_pin.toggled.connect(self._on_pin_toggled)
        lay.addWidget(self.btn_pin)
        return bar

    def _on_pin_toggled(self, checked: bool) -> None:
        self.btn_pin.setIcon(_pin_icon(checked))
        flags = self.windowFlags()
        if checked:
            flags = flags | Qt.WindowStaysOnTopHint
        else:
            flags = flags & ~Qt.WindowStaysOnTopHint
        was_visible = self.isVisible()
        was_maximized = self.isMaximized()
        self.setWindowFlags(flags)
        if was_visible:
            # setWindowFlags 会隐藏窗口，必须重新显示并还原最大化状态
            if was_maximized:
                self.showMaximized()
            else:
                self.show()
        self.sb_msg.setText("窗口已置顶" if checked else "已取消置顶")

    def _build_toolbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("toolbar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 8, 14, 8)
        lay.setSpacing(6)

        self.btn_start_all = QPushButton("启动全部")
        self.btn_start_all.setProperty("variant", "primary")
        self.btn_stop_all = QPushButton("停止全部")
        self.btn_stop_all.setProperty("variant", "danger")
        self.btn_restart = QPushButton("再次触发")
        self.btn_restart.setToolTip(
            "对所有运行中的组清零本轮发送计数、从头再发一轮；连接不断开。\n"
            "适用于发满「总量」后进入只收不发的状态，无需先停止再启动。")
        self.btn_load = QPushButton("加载场景")
        self.btn_save = QPushButton("保存场景")
        self.btn_csv = QPushButton("导出 CSV")
        self.btn_side = QPushButton("统计·日志 并排")
        self.btn_side.setCheckable(True)
        self.btn_side.setChecked(True)  # 默认并排；在 connect 之前置位，不触发切换逻辑
        self.btn_side.setProperty("layoutBtn", True)
        self.btn_side.setToolTip(
            "切换「实时统计」与「运行日志」的排列方式：\n"
            "默认左右并排，运行日志宽度与上方「报文模板」卡一致（左缘对齐）；\n"
            "取消勾选改为上下堆叠，统计表恢复宽列。\n"
            "分隔条可拖动调整占比，两种方向各自记忆尺寸。")

        # 关闭到托盘：勾选后点 × 只隐藏窗口、模拟继续跑，真正退出走托盘菜单。
        # 偏好用 QSettings 记在本机（%APPDATA%\EbsVision\PLCSimulator.ini），下次启动保持。
        self.btn_tray = QPushButton("关闭到托盘")
        self.btn_tray.setCheckable(True)
        self.btn_tray.setProperty("layoutBtn", True)  # 与「并排」同款选中态样式
        self.btn_tray.setToolTip(
            "勾选后点窗口关闭按钮不退出程序：窗口收进右下角托盘，模拟继续运行。\n"
            "单击托盘图标恢复窗口，右键托盘图标可「退出程序」。\n"
            "系统没有托盘区域时该选项不可用。")
        if not _tray_available():
            self.btn_tray.setEnabled(False)
            self.btn_tray.setToolTip("当前系统没有可用的托盘区域，无法使用该选项")
        else:
            self.btn_tray.setChecked(self._load_tray_pref())

        lay.addWidget(self.btn_start_all)
        lay.addWidget(self.btn_stop_all)
        lay.addWidget(self.btn_restart)
        lay.addWidget(self._vline())
        lay.addWidget(self.btn_load)
        lay.addWidget(self.btn_save)
        lay.addWidget(self.btn_csv)
        lay.addStretch(1)
        lay.addWidget(self.btn_side)
        lay.addWidget(self.btn_tray)

        self.btn_start_all.clicked.connect(self._start_all)
        self.btn_stop_all.clicked.connect(self._stop_all)
        self.btn_restart.clicked.connect(self._restart_all)
        self.btn_load.clicked.connect(self._load_scenario_dialog)
        self.btn_save.clicked.connect(self._save_scenario_dialog)
        self.btn_csv.clicked.connect(self._export_csv)
        self.btn_side.toggled.connect(self._toggle_bottom_layout)
        self.btn_tray.toggled.connect(self._on_tray_pref_changed)
        return bar

    def _build_lite_bar(self) -> QWidget:
        """轻量模式顶栏：只留启停与运行概览。"""
        bar = QFrame()
        bar.setObjectName("liteBar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(6)

        self.btn_lite_start = QPushButton("启动全部")
        self.btn_lite_start.setProperty("variant", "primary")
        self.btn_lite_stop = QPushButton("停止全部")
        self.btn_lite_stop.setProperty("variant", "danger")
        self.btn_lite_restart = QPushButton("再次触发")
        self.btn_lite_restart.setToolTip(
            "对所有运行中的组清零本轮发送计数、从头再发一轮；连接不断开。")
        self.btn_lite_start.clicked.connect(self._start_all)
        self.btn_lite_stop.clicked.connect(self._stop_all)
        self.btn_lite_restart.clicked.connect(self._restart_all)

        self.lbl_lite_status = QLabel("未运行")
        self.lbl_lite_status.setProperty("class", "metric")

        lay.addWidget(self.btn_lite_start)
        lay.addWidget(self.btn_lite_stop)
        lay.addWidget(self.btn_lite_restart)
        lay.addStretch(1)
        lay.addWidget(self.lbl_lite_status)
        return bar

    def _toggle_lite(self, active: bool) -> None:
        """轻量模式：隐藏组列表/配置/统计，只留收发数据窗口与启停按钮，窗口缩为小窗。"""
        if active:
            self._full_size = self.size()
            self._full_splitter = self.main_splitter.sizes()
            self._full_bottom_sizes = self.bottom_splitter.sizes()
            self._full_maximized = self.isMaximized()
            self.topbar_metrics.setVisible(False)
            self.toolbar.setVisible(False)
            self.upper_panel.setVisible(False)
            self.stats_card.setVisible(False)
            self.statusBar().setVisible(False)
            self.lite_bar.setVisible(True)
            self.btn_lite.setText("退出轻量")
            self.setMinimumSize(420, 280)
            if self._full_maximized:
                self.showNormal()
            self.resize(640, 460)
            return

        self.lite_bar.setVisible(False)
        self.statusBar().setVisible(True)
        self.toolbar.setVisible(True)
        self.topbar_metrics.setVisible(True)
        self.upper_panel.setVisible(True)
        self.stats_card.setVisible(True)
        self.btn_lite.setText("轻量模式")
        self.setMinimumSize(0, 0)
        self.main_splitter.setSizes(self._full_splitter)
        self.bottom_splitter.setSizes(self._full_bottom_sizes)
        if self._full_maximized:
            self.showMaximized()
        else:
            self.resize(self._full_size)

    # ------------------------------------------------------------ 托盘

    @staticmethod
    def _load_tray_pref() -> bool:
        try:
            return bool(QSettings(_PREFS_ORG, _PREFS_APP).value(
                "ui/closeToTray", False, type=bool))
        except Exception:  # noqa: BLE001 - 偏好读不到不影响启动
            return False

    def _on_tray_pref_changed(self, checked: bool) -> None:
        try:
            QSettings(_PREFS_ORG, _PREFS_APP).setValue("ui/closeToTray", checked)
        except Exception:  # noqa: BLE001 - 只影响下次启动的默认值
            pass
        if not checked and self.tray is not None:
            self.tray.hide()
        self._status_info("关闭窗口将收进托盘、模拟继续运行"
                          if checked else "关闭窗口将退出程序")

    # ------------------------------------------------------------ 丢帧告警

    @staticmethod
    def _load_alert_limit() -> float:
        try:
            return float(QSettings(_PREFS_ORG, _PREFS_APP).value(
                "alert/dropRate", 0.0, type=float))
        except Exception:  # noqa: BLE001 - 偏好读不到按关闭处理
            return 0.0

    def _set_alert_limit(self) -> None:
        """设置丢帧率告警阈值（0 = 关闭），落在 QSettings 里下次启动仍在。"""
        value, ok = QInputDialog.getDouble(
            self, "丢帧率告警", "丢帧率 ≥ 该值时提醒（%，0 = 关闭）：",
            self._alert_limit, 0.0, 100.0, 1)
        if not ok:
            return
        self._alert_limit = value
        self._alert_armed = True
        try:
            QSettings(_PREFS_ORG, _PREFS_APP).setValue("alert/dropRate", value)
        except Exception:  # noqa: BLE001 - 只影响下次启动的默认值
            pass
        if value <= 0:
            self._status_info("丢帧率告警已关闭")
        else:
            self._status_info(
                f"丢帧率告警阈值 {value:.1f}%：超过时状态栏转红并弹托盘气泡（窗口隐藏时）")

    def _check_alert(self, total_rate: float, running: int) -> None:
        """丢帧率越限提醒：只在「从未超限转为超限」时触发一次。

        长时间无人值守压测时，靠盯着界面不现实；托盘气泡 + 状态栏红字是最小可用提醒。
        掉回阈值以下（或停止运行）后重新武装，避免同一次超标反复刷屏。
        """
        limit = self._alert_limit
        if limit <= 0:
            return
        if running <= 0 or total_rate < limit:
            self._alert_armed = True
            return
        now = time.time()
        if not self._alert_armed or now - self._alert_last < 10.0:
            return
        self._alert_armed = False
        self._alert_last = now
        msg = f"丢帧率告警：{total_rate:.2f}% ≥ 阈值 {limit:.1f}%"
        self.sb_msg.setStyleSheet(
            "color: #A32D2D; font-size: 11px; font-weight: 600;")
        self.sb_msg.setText(msg)
        self.lbl_m_drop.setStyleSheet(
            "color: #A32D2D; font-size: 11px; font-weight: 700;")
        self.event_log.appendPlainText(f"[!] {msg}")
        if self.tray is not None and self.tray.isVisible():
            self.tray.showMessage("PLC TCP 并发模拟器", msg,
                                  QSystemTrayIcon.Warning, 6000)

    def _ensure_tray(self) -> QSystemTrayIcon:
        """惰性创建托盘图标与右键菜单（仅隐藏到托盘期间存在）。"""
        if self.tray is not None:
            return self.tray
        tray = QSystemTrayIcon(_app_icon(), self)
        tray.setToolTip("PLC TCP 并发模拟器")
        menu = QMenu(self)
        act_show = menu.addAction("显示主窗口")
        act_start = menu.addAction("启动全部")
        act_stop = menu.addAction("停止全部")
        menu.addSeparator()
        act_quit = menu.addAction("退出程序")
        act_show.triggered.connect(self._show_from_tray)
        act_start.triggered.connect(self._start_all)
        act_stop.triggered.connect(self._stop_all)
        act_quit.triggered.connect(self._quit_from_tray)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        self.tray = tray
        self._tray_menu = menu  # 防止菜单被回收
        return tray

    def _hide_to_tray(self) -> bool:
        """收进托盘；系统无托盘区域时返回 False，由调用方退回「正常退出」。"""
        if not _tray_available():
            return False
        tray = self._ensure_tray()
        tray.show()
        self.hide()
        # 收进托盘时也落一次快照：万一之后被强杀/断电，状态不至于全丢
        self._save_last_session()
        if QSystemTrayIcon.supportsMessages():
            tray.showMessage(
                "PLC TCP 并发模拟器",
                "窗口已收进托盘，模拟仍在后台运行\n单击托盘图标恢复窗口",
                _app_icon(), 4000)
        return True

    def _show_from_tray(self) -> None:
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        if self.tray is not None:
            self.tray.hide()

    def _on_tray_activated(self, reason) -> None:  # noqa: ANN001 - Qt 枚举
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._show_from_tray()

    def activate_from_launcher(self) -> None:
        """再次点击启动脚本时（单实例），把已运行的窗口恢复到前台。

        与托盘恢复的区别：这里保留最大化状态（``showNormal()`` 会把最大化窗口
        还原成普通大小），并且补一次 Win32 强制前置——请求来自另一个进程，
        Windows 前台锁定会拦下 Qt 自己的激活请求。
        """
        state = self.windowState()
        if state & Qt.WindowMinimized:
            self.setWindowState(state & ~Qt.WindowMinimized)
        if not self.isVisible():
            self.show()
        self.raise_()
        self.activateWindow()
        if self.tray is not None:
            self.tray.hide()
        force_foreground(self)

    def _quit_from_tray(self) -> None:
        """托盘菜单「退出程序」：走正常关闭流程（停线程 + 落快照）。"""
        self._quitting = True
        if self.tray is not None:
            self.tray.hide()
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _vline(self) -> QFrame:
        line = QFrame()
        line.setFixedSize(1, 16)
        line.setStyleSheet("background: #E4E7EC;")
        return line

    def _build_upper(self) -> QWidget:
        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(10)

        left = _Card("连接组", fill=True)
        left.setMinimumWidth(210)
        left.setMaximumWidth(300)
        left.grid.setColumnStretch(0, 1)
        left.grid.setColumnStretch(1, 1)
        self.group_list = _GroupList()
        self.group_list.setObjectName("groupList")
        self.group_list.setMinimumHeight(150)
        self.group_list.setToolTip(
            "按住任意一行上下拖动可调整顺序；点击行首方框可启用/停用该组\n"
            "停用的组不参与「启动全部」，但仍可单组启动")
        self.group_list.reordered.connect(self._on_groups_reordered)
        self.group_list.currentRowChanged.connect(self._on_group_selected)
        self.group_list.itemClicked.connect(self._on_group_clicked)
        self.group_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.group_list.customContextMenuRequested.connect(self._group_menu)
        left.grid.addWidget(self.group_list, 0, 0, 1, 2)

        btns = QGridLayout()
        btns.setSpacing(5)
        self.btn_start_group = QPushButton("启动组")
        self.btn_stop_group = QPushButton("停止组")
        self.btn_manual = QPushButton("手动发一条")
        self.btn_add_group = QPushButton("添加组")
        self.btn_del_group = QPushButton("删除组")
        self.btn_del_group.setProperty("variant", "danger")
        btns.addWidget(self.btn_start_group, 0, 0)
        btns.addWidget(self.btn_stop_group, 0, 1)
        btns.addWidget(self.btn_manual, 1, 0, 1, 2)
        btns.addWidget(self.btn_add_group, 2, 0)
        btns.addWidget(self.btn_del_group, 2, 1)
        self.btn_add_group.clicked.connect(self._add_group)
        left.grid.addLayout(btns, 1, 0, 1, 2)
        splitter.addWidget(left)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        holder = QWidget()
        holder.setObjectName("root")
        holder.setAttribute(Qt.WA_StyledBackground, True)
        holder_lay = QHBoxLayout(holder)
        holder_lay.setContentsMargins(0, 0, 0, 0)
        holder_lay.setSpacing(0)
        holder_lay.addWidget(self._build_config_panel())
        scroll.setWidget(holder)
        splitter.addWidget(scroll)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([240, 980])

        self.btn_start_group.clicked.connect(self._start_group)
        self.btn_stop_group.clicked.connect(self._stop_group)
        self.btn_manual.clicked.connect(self._manual_send)
        self.btn_del_group.clicked.connect(self._del_group)
        return splitter

    def _build_config_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("root")
        grid = QGridLayout(panel)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)

        # ── 卡片 1：连接组 ──
        c1 = _Card("连接组")
        self.ed_name = QLineEdit()
        self.ed_host = QLineEdit()
        self.sp_port = QSpinBox()
        self.sp_port.setRange(1, 65535)
        self.sp_conns = QSpinBox()
        self.sp_conns.setRange(1, 32)
        self.chk_reconnect = QCheckBox("断线自动重连")
        g = c1.grid
        g.addWidget(_field_label("名称"), 0, 0)
        g.addWidget(self.ed_name, 0, 1, 1, 3)
        g.addWidget(_field_label("目标 IP"), 1, 0)
        g.addWidget(self.ed_host, 1, 1)
        g.addWidget(_field_label("端口"), 1, 2)
        g.addWidget(self.sp_port, 1, 3)
        g.addWidget(_field_label("并发连接"), 2, 0)
        g.addWidget(self.sp_conns, 2, 1)
        g.addWidget(self.chk_reconnect, 2, 2, 1, 2)

        # ── 卡片 2：报文模板 ──
        c2 = _Card("报文模板")
        self.card_template = c2  # 默认并排时日志卡的宽度基准（_apply_default_side_widths）
        self.cmb_format = QComboBox()
        self.cmb_format.addItems(["json", "text", "hex"])
        self.cmb_tail = QComboBox()
        self.cmb_tail.addItems(["none", "lf", "crlf", "custom"])
        self.ed_templates = QPlainTextEdit()
        self.ed_templates.setObjectName("templateEdit")
        self.ed_templates.setFixedHeight(62)
        self.ed_templates.setPlaceholderText(
            "每行一条；{seq} {groupSeq} {stepSeq} {groupBarcode} {barcode} {conn}")
        self.ed_custom_tail = QLineEdit()
        self.ed_custom_tail.setPlaceholderText("自定义帧尾，支持 \\n \\r \\t")
        g = c2.grid
        g.addWidget(_field_label("格式"), 0, 0)
        g.addWidget(self.cmb_format, 0, 1)
        g.addWidget(_field_label("帧尾"), 0, 2)
        g.addWidget(self.cmb_tail, 0, 3)
        g.addWidget(_field_label("模板"), 1, 0, Qt.AlignTop)
        g.addWidget(self.ed_templates, 1, 1, 1, 3)
        g.addLayout(template_tools(self), 2, 0, 1, 4)
        g.addWidget(_field_label("自定义帧尾"), 3, 0)
        g.addWidget(self.ed_custom_tail, 3, 1, 1, 3)

        # ── 卡片 3：发送节拍（参数按模式显隐） ──
        c3 = _Card("发送节拍")
        self.cmb_mode = QComboBox()
        for label, value in (("固定节拍 fixed", "fixed"),
                             ("随机间隔 random", "random"),
                             ("突发连发 burst", "burst"),
                             ("等回复 lockstep", "lockstep"),
                             ("手动单发 manual", "manual")):
            self.cmb_mode.addItem(label, value)
        self.sp_interval = QSpinBox()
        self.sp_interval.setRange(1, 3_600_000)
        self.sp_rmin = QSpinBox()
        self.sp_rmin.setRange(1, 3_600_000)
        self.sp_rmax = QSpinBox()
        self.sp_rmax.setRange(1, 3_600_000)
        self.sp_burst = QSpinBox()
        self.sp_burst.setRange(1, 1000)
        self.sp_burst_every = QSpinBox()
        self.sp_burst_every.setRange(1, 3_600_000)
        self.sp_total = QSpinBox()
        self.sp_total.setRange(0, 100_000_000)
        self.sp_total.setSpecialValueText("无限")
        self.sp_groups = QSpinBox()
        self.sp_groups.setRange(0, 100_000_000)
        self.sp_groups.setSpecialValueText("无限循环")
        self.sp_groups.setToolTip("每条连接循环全部模板的次数。0 表示无限循环。")
        self.sp_delay = QSpinBox()
        self.sp_delay.setRange(0, 600_000)
        self.sp_group_delay = QSpinBox()
        self.sp_group_delay.setRange(0, 2_147_483_647)
        self.sp_group_delay.setToolTip("全部模板为一组。末条收到回复后开始等待，0 表示立即继续。末条超时不额外等待。")

        # 行 0：模式 + 总量（manual 下 totalSend 不生效，随模式隐藏）
        self._pair_total = _pair("总量（条）", self.sp_total)
        self._pair_groups = _pair("发送组数", self.sp_groups)
        top_row = QWidget()
        top_lay = QHBoxLayout(top_row)
        top_lay.setContentsMargins(0, 0, 0, 0)
        top_lay.setSpacing(8)
        top_lay.addWidget(_pair("模式", self.cmb_mode))
        top_lay.addWidget(self._pair_groups)
        top_lay.addWidget(self._pair_total)
        top_lay.addStretch(1)

        # 行 1：模式专属参数（互斥显隐）+ 模式说明
        self._pair_interval = _pair("固定间隔 ms", self.sp_interval)
        self._pair_group_delay = _pair("组间等待 ms", self.sp_group_delay)
        self._pair_rmin = _pair("随机下限 ms", self.sp_rmin)
        self._pair_rmax = _pair("随机上限 ms", self.sp_rmax)
        self._pair_burst = _pair("突发条数", self.sp_burst)
        self._pair_burst_every = _pair("突发周期 ms", self.sp_burst_every)
        self._mode_hint = QLabel()
        self._mode_hint.setProperty("class", "hint")
        self._mode_hint.setWordWrap(True)
        self._mode_row = QWidget()
        mode_lay = QHBoxLayout(self._mode_row)
        mode_lay.setContentsMargins(0, 0, 0, 0)
        mode_lay.setSpacing(8)
        mode_lay.addWidget(self._pair_interval)
        mode_lay.addWidget(self._pair_group_delay)
        mode_lay.addWidget(self._pair_rmin)
        mode_lay.addWidget(self._pair_rmax)
        mode_lay.addWidget(self._pair_burst)
        mode_lay.addWidget(self._pair_burst_every)
        mode_lay.addWidget(self._mode_hint)
        mode_lay.addStretch(1)

        # 行 2：起始延迟（所有模式生效，固定显示）
        delay_row = QWidget()
        delay_lay = QHBoxLayout(delay_row)
        delay_lay.setContentsMargins(0, 0, 0, 0)
        delay_lay.setSpacing(8)
        delay_lay.addWidget(_pair("起始延迟 ms", self.sp_delay))
        self.chk_finish_group = QCheckBox("本组完成后停止")
        self.chk_finish_group.setChecked(True)
        self.chk_finish_group.setToolTip("适用于所有等回复连接。点击停止后等末条回复或超时，再次点击可立即中断。")
        delay_lay.addWidget(self.chk_finish_group)
        delay_lay.addStretch(1)

        g = c3.grid
        g.addWidget(top_row, 0, 0)
        g.addWidget(self._mode_row, 1, 0)
        g.addWidget(delay_row, 2, 0)

        # ── 卡片 4：异常模拟 / 超时 ──
        c4 = _Card("半包粘包与超时")
        self.sp_split = QSpinBox()
        self.sp_split.setRange(1, 64)
        self.sp_split.setSpecialValueText("关闭")
        self.sp_split_delay = QSpinBox()
        self.sp_split_delay.setRange(0, 10_000)
        self.sp_coalesce = QSpinBox()
        self.sp_coalesce.setRange(1, 64)
        self.sp_coalesce.setSpecialValueText("关闭")
        self.sp_timeout = QSpinBox()
        self.sp_timeout.setRange(100, 3_600_000)
        g = c4.grid
        g.addWidget(_field_label("拆块数(半包)"), 0, 0)
        g.addWidget(self.sp_split, 0, 1)
        g.addWidget(_field_label("块间隔 ms"), 0, 2)
        g.addWidget(self.sp_split_delay, 0, 3)
        g.addWidget(_field_label("合并帧(粘包)"), 1, 0)
        g.addWidget(self.sp_coalesce, 1, 1)
        g.addWidget(_field_label("回复超时 ms"), 1, 2)
        g.addWidget(self.sp_timeout, 1, 3)
        hint = QLabel("拆块 / 合并帧用于验证服务端空分隔符分帧行为")
        hint.setProperty("class", "hint")
        g.addWidget(hint, 2, 0, 1, 4)

        grid.addWidget(c1, 0, 0)
        grid.addWidget(c2, 0, 1)
        grid.addWidget(c3, 1, 0)
        grid.addWidget(c4, 1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        for card in (c1, c2, c3, c4):
            card.setMinimumHeight(190)
            card.grid.setColumnStretch(1, 1)
            card.grid.setColumnStretch(3, 1)
        panel.setMinimumHeight(400)
        for w in (self.cmb_format, self.cmb_tail, self.sp_port, self.sp_conns,
                  self.cmb_mode, self.sp_interval, self.sp_rmin, self.sp_rmax,
                  self.sp_burst, self.sp_burst_every, self.sp_total, self.sp_groups,
                  self.sp_delay, self.sp_group_delay, self.sp_split, self.sp_split_delay,
                  self.sp_coalesce, self.sp_timeout):
            w.setMaximumWidth(132)

        # 绑定变更信号
        self.ed_name.textChanged.connect(self._on_config_changed)
        self.ed_host.textChanged.connect(self._on_config_changed)
        self.sp_port.valueChanged.connect(self._on_config_changed)
        self.sp_conns.valueChanged.connect(self._on_config_changed)
        self.chk_reconnect.toggled.connect(self._on_config_changed)
        self.cmb_format.currentTextChanged.connect(self._on_config_changed)
        self.ed_templates.textChanged.connect(self._on_config_changed)
        self.cmb_tail.currentTextChanged.connect(self._on_config_changed)
        self.ed_custom_tail.textChanged.connect(self._on_config_changed)
        self.cmb_mode.currentTextChanged.connect(self._on_mode_changed)
        self.cmb_mode.currentTextChanged.connect(self._on_config_changed)
        for sp in (self.sp_groups, self.sp_group_delay, self.sp_interval, self.sp_rmin, self.sp_rmax, self.sp_burst,
                   self.sp_burst_every, self.sp_total, self.sp_delay,
                   self.sp_split, self.sp_split_delay, self.sp_coalesce,
                   self.sp_timeout):
            sp.valueChanged.connect(self._on_config_changed)
        return panel

    def _build_stats_card(self) -> QWidget:
        # 提示并入标题行：此前 hint 独占 grid 第 0 行，而 fill=True 的 stretch
        # 正加在第 0 行上，导致提示行被拉高、表格反被压缩（并排半宽时尤甚）。
        card = _Card("实时统计", fill=True, hint="500 ms 刷新 · 右键清空统计")
        card.grid.setColumnStretch(0, 1)

        self.stats_table = QTableWidget(0, 14)
        self.stats_table.setHorizontalHeaderLabels([
            "组", "连接", "状态", "已发", "结果", "BUSY", "FQF", "超时",
            "丢帧率", "avg(ms)", "P95", "P99", "max", "已完成组数"])
        self.stats_table.verticalHeader().setVisible(False)
        self.stats_table.setAlternatingRowColors(True)
        self.stats_table.setShowGrid(False)
        self.stats_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.stats_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.stats_table.verticalHeader().setDefaultSectionSize(26)
        header = self.stats_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.moveSection(13, 4)
        self.stats_table.setColumnWidth(13, 98)
        self.stats_table.horizontalHeaderItem(13).setToolTip("等回复模式：每组末条收到匹配回复计一次，BUSY/FQF、未知回复和超时不计")
        for i in range(self.stats_table.columnCount()):
            hi = self.stats_table.horizontalHeaderItem(i)
            if hi is None:
                continue
            if i == 2:
                hi.setTextAlignment(Qt.AlignCenter)
            else:
                hi.setTextAlignment(
                    (Qt.AlignRight if i >= 3 else Qt.AlignLeft) | Qt.AlignVCenter)
        self.stats_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.stats_table.customContextMenuRequested.connect(self._stats_menu)
        card.grid.addWidget(self.stats_table, 0, 0)
        # 冻结说明（默认隐藏）：停止后显示「已停止 · 起止时间 共多久」，避免误读为实时值
        self.lbl_stats_note = QLabel("")
        self.lbl_stats_note.setProperty("class", "hint")
        self.lbl_stats_note.setWordWrap(True)
        self.lbl_stats_note.setVisible(False)
        card.grid.addWidget(self.lbl_stats_note, 1, 0)
        self.timing = TestPanel(self, _APP_ROOT / "logs")
        self.btn_timing = QPushButton("长测与耗时")
        self.btn_timing.clicked.connect(self.timing.show)
        controls = QHBoxLayout()
        controls.addStretch()
        controls.addWidget(self.btn_timing)
        card.grid.addLayout(controls, 2, 0)
        # 默认并排：直接用窄列预设（隐藏「组」列，连接列已含组名前缀）
        self._apply_stats_column_layout(compact=True)
        return card

    # 统计表列宽两套预设：宽（全宽堆叠）/ 窄（并排半宽，隐藏组列——连接列已含组名前缀）
    _STATS_COLS_WIDE = {0: 96, 3: 64, 4: 64, 5: 58, 6: 52, 7: 52,
                        8: 70, 9: 70, 10: 56, 11: 56, 12: 56}
    _STATS_COLS_COMPACT = {3: 52, 4: 52, 5: 44, 6: 40, 7: 40,
                           8: 58, 9: 52, 10: 44, 11: 44, 12: 44}

    def _apply_stats_column_layout(self, compact: bool) -> None:
        """统计表列宽随布局切换：并排半宽时压缩列宽并隐藏「组」列。

        用户手动拖过的列宽会被预设覆盖（切换布局本身即重排），切回后可再拖。
        """
        self.stats_table.setColumnHidden(0, compact)
        self.stats_table.setColumnWidth(1, 110 if compact else 150)
        cols = self._STATS_COLS_COMPACT if compact else self._STATS_COLS_WIDE
        for col, width in cols.items():
            self.stats_table.setColumnWidth(col, width)

    def _toggle_bottom_layout(self, side_by_side: bool) -> None:
        """「统计·日志 并排」：下半区在左右并排（默认）/ 上下堆叠间切换。

        并排时日志卡与上方「报文模板」同宽、两卡共享下半区全部高度；
        分隔条可拖动调整占比，两种方向各自记忆尺寸，互不干扰。
        """
        if side_by_side:
            self._stack_bottom_sizes = self.bottom_splitter.sizes()
            self.bottom_splitter.setOrientation(Qt.Horizontal)
            self.bottom_splitter.setSizes(self._side_bottom_sizes)
            self._status_info("统计与日志已左右并排：两卡更高，可拖动中间分隔条调整占比")
        else:
            self._side_bottom_sizes = self.bottom_splitter.sizes()
            self.bottom_splitter.setOrientation(Qt.Vertical)
            self.bottom_splitter.setSizes(self._stack_bottom_sizes)
            self._status_info("统计与日志已恢复上下堆叠")
        self._apply_stats_column_layout(compact=side_by_side)

    def showEvent(self, event) -> None:  # noqa: ANN001, N802 - Qt 签名
        super().showEvent(event)
        # 首帧几何在 show() 之后才确定，这里排一次重算：
        # 默认并排时让「运行日志」与「报文模板」同宽。只做一次，之后由 resizeEvent 跟随。
        if not self._side_defaults_applied:
            self._side_defaults_applied = True
            self._schedule_side_alignment()

    def resizeEvent(self, event) -> None:  # noqa: ANN001, N802 - Qt 签名
        super().resizeEvent(event)
        # 没拖过分隔条时，窗口缩放后继续保持「运行日志 = 报文模板」的列对齐；
        # 一旦用户拖过分隔条，宽度完全归用户，不再自动改写。
        if self._side_defaults_applied and not self._side_user_adjusted:
            self._schedule_side_alignment()

    def _schedule_side_alignment(self) -> None:
        """合并同一轮事件里的多次缩放，布局稳定后再算宽度。"""
        if self._align_pending:
            return
        self._align_pending = True
        QTimer.singleShot(0, self._reapply_side_alignment)

    def _reapply_side_alignment(self) -> None:
        self._align_pending = False
        self._apply_default_side_widths()

    def _on_bottom_splitter_moved(self, pos: int, index: int) -> None:  # noqa: ARG002
        """用户拖动分隔条后交出宽度控制权（仅并排模式需要记）。"""
        if self.btn_side.isChecked():
            self._side_user_adjusted = True

    def _apply_default_side_widths(self) -> None:
        """默认并排：运行日志卡宽度对齐上方「报文模板」卡（左缘对齐）。

        取模板卡左边缘到下半区右边缘的距离作日志宽度，两卡左缘即成一条竖线；
        统计表因此拿到更宽的列（并排默认不再各占半宽）。用户未拖过分隔条时
        随窗口缩放重算，拖动后即停止，宽度完全以用户为准。
        """
        if not self.btn_side.isChecked() or not self.card_template.isVisible():
            return
        split = self.bottom_splitter
        avail = split.width() - split.handleWidth()
        if avail <= 0:
            return
        log_w = (split.mapTo(self, QPoint(split.width(), 0)).x()
                 - self.card_template.mapTo(self, QPoint(0, 0)).x())
        # 取「模板卡左缘 → 窗口右边界」与模板卡宽度中的较大者：正常窗口下两卡左缘
        # 对齐成一条竖线；窄窗口配置区横向溢出（模板卡被裁到窗口外）时退回等宽，
        # 免得日志被压得过窄。
        log_w = max(log_w, self.card_template.width())
        # 窄窗口下先保统计表至少 260 px，避免日志把统计挤到不可用
        log_w = max(200, min(log_w, avail - 260))
        self._side_bottom_sizes = [avail - log_w, log_w]
        split.setSizes(self._side_bottom_sizes)

    def _build_log_card(self) -> QWidget:
        card = _Card("运行日志", fill=True)
        card.grid.setColumnStretch(0, 1)

        # 过滤条：高频压测下 5000 行滚屏里找超时基本不可行，先按类型/关键字收敛。
        # 过滤只作用于「显示」，不丢事件缓冲——导出 CSV 仍是全量。
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.ed_log_filter = QLineEdit()
        self.ed_log_filter.setPlaceholderText("过滤：关键字 / 连接名 / 报文片段")
        self.ed_log_filter.setClearButtonEnabled(True)
        self.ed_log_filter.setMaximumWidth(240)
        self.cmb_log_filter = QComboBox()
        for label, key in (("全部", "all"), ("仅异常", "error"),
                           ("仅收发", "io"), ("仅状态", "state")):
            self.cmb_log_filter.addItem(label, key)
        self.cmb_log_filter.setMaximumWidth(90)
        self.lbl_log_filter = QLabel("")
        self.lbl_log_filter.setProperty("class", "hint")
        bar.addWidget(self.ed_log_filter)
        bar.addWidget(self.cmb_log_filter)
        bar.addWidget(self.lbl_log_filter, 1)
        card.grid.addLayout(bar, 0, 0)

        self.log_tabs = QTabWidget()
        self.event_log = _LogView()
        self.event_log.setObjectName("logView")
        self.event_log.setReadOnly(True)
        self.event_log.setMaximumBlockCount(_MAX_LOG_BLOCKS)
        self.event_log.clearRequested.connect(self._clear_all)
        self.raw_log = _LogView()
        self.raw_log.setObjectName("rawView")
        self.raw_log.setReadOnly(True)
        self.raw_log.setMaximumBlockCount(_MAX_LOG_BLOCKS)
        self.raw_log.clearRequested.connect(self._clear_all)
        self.log_tabs.addTab(self.event_log, "事件日志")
        self.log_tabs.addTab(self.raw_log, "收发原文")
        card.grid.addWidget(self.log_tabs, 1, 0)
        card.grid.setRowStretch(0, 0)
        card.grid.setRowStretch(1, 1)

        # 过滤条件变化后合并 200 ms 内的连续输入，避免每敲一个字全量重建
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(200)
        self._filter_timer.timeout.connect(self._rebuild_log_views)
        self.ed_log_filter.textChanged.connect(lambda _t: self._filter_timer.start())
        self.cmb_log_filter.currentIndexChanged.connect(
            lambda _i: self._filter_timer.start())
        return card

    # 日志过滤：类型分组 -> 允许显示的 kind 集合（None = 全部）
    _LOG_KIND_SETS = {
        "all": None,
        "error": ("busy", "fqf", "timeout", "error"),
        "io": ("send", "recv", "result", "ready"),
        "state": ("conn", "disconn", "info"),
    }

    def _log_filter_text(self) -> str:
        return self.ed_log_filter.text().strip().lower()

    def _kind_allowed(self, kind: str) -> bool:
        allowed = self._LOG_KIND_SETS.get(
            self.cmb_log_filter.currentData() or "all")
        return allowed is None or kind in allowed

    def _event_visible(self, ev: Event) -> bool:
        if not self._kind_allowed(ev.kind):
            return False
        text = self._log_filter_text()
        if not text:
            return True
        return text in ev.conn.lower() or text in ev.text.lower()

    def _raw_visible(self, ev: Event) -> bool:
        return self._event_visible(ev)

    def _rebuild_log_views(self) -> None:
        """按当前过滤条件重建两个日志视图（只回放最近 _MAX_LOG_BLOCKS 条）。

        事件缓冲（self._events）不动：过滤仅影响显示与导出无关。
        """
        self.event_log.clear()
        self.raw_log.clear()
        event_chunks: list[str] = []
        raw_chunks: list[str] = []
        for ev in islice(self._events, max(0, len(self._events) - _MAX_LOG_BLOCKS), None):
            if self._event_visible(ev):
                event_chunks.append(self._event_html(ev))
            if ev.kind in ("send", "recv", "result", "busy", "fqf", "ready") \
                    and self._raw_visible(ev):
                raw_chunks.append(self._raw_html(ev))
        self.event_log.append_batch(event_chunks)
        self.raw_log.append_batch(raw_chunks)
        active = bool(self._log_filter_text()) or \
            (self.cmb_log_filter.currentData() or "all") != "all"
        self.lbl_log_filter.setText("已过滤 · 仅显示匹配项" if active else "")
        if active:
            self._status_info(
                f"日志过滤已应用：最近 {min(len(self._events), _MAX_LOG_BLOCKS):,} 条中"
                f"匹配 {len(event_chunks):,} 条（导出 CSV 仍为全量）")

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.sb_msg = QLabel("就绪")
        self.sb_conns = QLabel("运行连接 0")
        self.sb_events = QLabel("事件 0")
        self.sb_uptime = QLabel("未运行")
        self.sb_targets = QLabel("")
        sb.addWidget(self.sb_msg, 1)
        sb.addPermanentWidget(self.sb_conns)
        sb.addPermanentWidget(self._vline())
        sb.addPermanentWidget(self.sb_events)
        sb.addPermanentWidget(self._vline())
        sb.addPermanentWidget(self.sb_uptime)
        sb.addPermanentWidget(self._vline())
        sb.addPermanentWidget(self.sb_targets)
        self._update_targets_label()

    def _update_targets_label(self) -> None:
        targets = sorted({f"{g.host}:{g.port}" for g in self.engine.groups()})
        self.sb_targets.setText("  ·  ".join(targets))

    # ------------------------------------------------------------ 组列表

    def _refresh_group_list(self) -> None:
        row = self.group_list.currentRow()
        self.group_list.blockSignals(True)
        self.group_list.clear()
        for i, g in enumerate(self.engine.groups()):
            state = self._group_state(i)
            item = QListWidgetItem()
            item.setData(Qt.UserRole, i)
            item.setSizeHint(QSize(0, 46))
            self.group_list.addItem(item)
            self.group_list.setItemWidget(item, self._make_group_widget(g, state))
        self.group_list.blockSignals(False)
        if row >= 0 and row < self.group_list.count():
            self.group_list.setCurrentRow(row)
        elif self.group_list.count() > 0:
            self.group_list.setCurrentRow(0)
        else:
            self._set_config_enabled(False)
        self._update_targets_label()
        self._last_group_sig = self._group_states_sig()
        self._update_run_controls()

    def _group_state(self, index: int) -> str:
        """组的三态：run 运行中 / done 已发满本轮 / stop 停止。"""
        if self.engine.is_group_running(index):
            return "done" if self.engine.is_group_done(index) else "run"
        return "stop"

    def _group_states_sig(self) -> tuple[str, ...]:
        """组状态签名：启用状态 + 运行三态。任一项变化都要重建列表。"""
        return tuple(
            ("1" if g.enabled else "0") + self._group_state(i)
            for i, g in enumerate(self.engine.groups()))

    def _make_group_widget(self, g: GroupConfig, state: str) -> QWidget:
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        # 让鼠标事件穿透到列表本身：既能在行任意位置拖动排序，也能正常点选/右键。
        # 行首方框因此只做视觉指示，点击切换由 itemClicked + 命中区域判断处理。
        w.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 5, 8, 5)
        lay.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(6)

        box = QLabel()
        box.setFixedSize(13, 13)
        box.setAlignment(Qt.AlignCenter)
        if g.enabled:
            box.setStyleSheet(
                "border: 1px solid #185FA5; border-radius: 3px;"
                "background: #185FA5; color: #FFFFFF; font-size: 10px;")
            box.setText("\u2713")
            box.setToolTip("已启用：参与「启动全部」\n点击方框可停用")
        else:
            box.setStyleSheet(
                "border: 1px solid #C4C9D1; border-radius: 3px; background: #FFFFFF;")
            box.setToolTip("未启用：不参与「启动全部」，仍可单组启动\n点击方框可启用")

        grip = QLabel("\u2261")
        grip.setStyleSheet("color: %s;" % ("#D3D1C7" if not g.enabled else "#C4C9D1"))
        grip.setFixedWidth(10)
        grip.setToolTip("拖动可调整顺序")

        dot = QLabel()
        dot.setFixedSize(6, 6)
        dot_colors = {"run": "#3B6D11", "done": "#185FA5", "stop": "#B4B2A9"}
        # 停用的组只要还在跑，状态点仍是绿色——灰掉会让人误以为连接已断
        if not g.enabled and state == "stop":
            dot_color = "#D3D1C7"
        else:
            dot_color = dot_colors.get(state, "#B4B2A9")
        dot.setStyleSheet("background: %s; border-radius: 3px;" % dot_color)
        dot.setToolTip({
            "run": "运行中",
            "done": "已发满本轮总量（只收不发），可「再次触发」或停止",
            "stop": "已停止",
        }.get(state, ""))

        name = QLabel(g.name)
        name.setObjectName("groupName")
        if not g.enabled:
            name.setStyleSheet("color: #9AA2AE;")
        top.addWidget(box)
        top.addWidget(grip)
        top.addWidget(dot)
        top.addWidget(name)
        top.addStretch(1)
        sub = QLabel(f"{g.host}:{g.port} · {g.connections} 连接"
                     + ("" if g.enabled else " · 未启用"))
        sub.setObjectName("groupSub")
        if not g.enabled:
            sub.setStyleSheet("color: #B4B2A9;")
        lay.addLayout(top)
        lay.addWidget(sub)
        return w

    def _on_groups_reordered(self, src: int, dst: int) -> None:
        """拖动结束：调整顺序并重建列表。

        原地放下（src == dst）也要重建——Qt 的拖拽收尾可能已改动视图内部状态，
        只靠「没变化就不刷新」会把源行留在异常显示状态。
        """
        groups = self.engine.groups()
        if not (0 <= src < len(groups)) or not (0 <= dst < len(groups)):
            self._refresh_group_list()
            return
        if src == dst:
            self._refresh_group_list()
            self.group_list.setCurrentRow(dst)
            return
        moved = groups[src]
        self.engine.move_group(src, dst)
        self._refresh_group_list()
        self.group_list.setCurrentRow(dst)
        self.sb_msg.setText(f"已把「{moved.name}」调整到第 {dst + 1} 位")

    def _on_group_clicked(self, item: QListWidgetItem) -> None:
        """点击行首方框切换启用状态；点其他区域仍是普通的选中。"""
        if item is None:
            return
        rect = self.group_list.visualItemRect(item)
        pos = self.group_list.viewport().mapFromGlobal(QCursor.pos())
        if not rect.contains(pos) or (pos.x() - rect.x()) > 26:
            return
        self._toggle_group_enabled(item.data(Qt.UserRole))

    def _toggle_group_enabled(self, row: int | None = None) -> None:
        if row is None:
            current = self._current_group()
            if current is None:
                return
            row = current[0]
        groups = self.engine.groups()
        if not (0 <= row < len(groups)):
            return
        g = groups[row]
        g.enabled = not g.enabled
        self._refresh_group_list()
        self._update_run_controls()
        active = sum(1 for x in groups if x.enabled)
        self.sb_msg.setText(
            f"「{g.name}」已{'启用' if g.enabled else '停用'}"
            f"（参与启动全部：{active}/{len(groups)} 组）")

    def _current_group(self) -> tuple[int, GroupConfig] | None:
        row = self.group_list.currentRow()
        if row < 0 or row >= len(self.engine.groups()):
            return None
        return row, self.engine.groups()[row]

    def _on_group_selected(self, row: int) -> None:
        self._fill_config_form()

    def _group_menu(self, pos) -> None:  # noqa: ANN001 - Qt 回调
        menu = QMenu(self)
        act_start = menu.addAction("启动组")
        act_stop = menu.addAction("停止组")
        act_restart = menu.addAction("再次触发")
        act_manual = menu.addAction("手动发一条")
        menu.addSeparator()
        current = self._current_group()
        act_toggle = menu.addAction(
            "停用组（不参与启动全部）" if (current and current[1].enabled)
            else "启用组（参与启动全部）")
        act_clone = menu.addAction("克隆组（参数复制一份）")
        act_del = menu.addAction("删除组")
        chosen = menu.exec(self.group_list.mapToGlobal(pos))
        if chosen is act_start:
            self._start_group()
        elif chosen is act_stop:
            self._stop_group()
        elif chosen is act_restart:
            self._restart_group()
        elif chosen is act_manual:
            self._manual_send()
        elif chosen is act_toggle:
            self._toggle_group_enabled()
        elif chosen is act_clone:
            self._clone_group()
        elif chosen is act_del:
            self._del_group()

    def _stats_menu(self, pos) -> None:  # noqa: ANN001 - Qt 回调
        """实时统计表右键菜单：导出统计 CSV / 清空统计与日志。"""
        menu = QMenu(self)
        act_export = menu.addAction("导出统计 CSV…")
        act_export.setEnabled(bool(self._stats_rows()))
        menu.addSeparator()
        alert_label = (f"设置丢帧率告警…（当前 {self._alert_limit:.1f}%）"
                       if self._alert_limit > 0 else "设置丢帧率告警…（未启用）")
        act_alert = menu.addAction(alert_label)
        menu.addSeparator()
        act_clear = menu.addAction("清空统计与日志")
        chosen = menu.exec(self.stats_table.viewport().mapToGlobal(pos))
        if chosen is act_export:
            self._export_stats_csv()
        elif chosen is act_alert:
            self._set_alert_limit()
        elif chosen is act_clear:
            self._clear_all()

    def _export_stats_csv(self) -> None:
        """导出当前统计表内容（含已停止组的冻结结果）。"""
        rows = self._stats_rows()
        if not rows:
            self._status_error("暂无统计可导出")
            return
        default = time.strftime("stats_%Y%m%d_%H%M%S.csv")
        path, _ = QFileDialog.getSaveFileName(
            self, "导出统计 CSV", default, "CSV 文件 (*.csv)")
        if not path:
            return
        try:
            count = export_stats_csv(rows, path)
        except OSError as exc:
            self._status_error(f"导出失败: {exc}")
            return
        self._status_info(f"已导出 {count} 行统计到 {path}")

    # ------------------------------------------------------------ 配置表单

    def _set_config_enabled(self, enabled: bool) -> None:
        if not enabled:
            self.chk_finish_group.hide()
        for w in (self.ed_name, self.ed_host, self.sp_port, self.sp_conns,
                  self.chk_reconnect, self.cmb_format, self.ed_templates, self.btn_vars, self.btn_steps,
                  self.cmb_tail, self.cmb_mode, self.sp_group_delay, self.sp_groups,
                  self.sp_interval, self.sp_rmin, self.sp_rmax, self.sp_burst,
                  self.sp_burst_every, self.sp_total, self.sp_delay,
                  self.sp_split, self.sp_split_delay, self.sp_coalesce,
                  self.sp_timeout):
            w.setEnabled(enabled)
        self.ed_custom_tail.setEnabled(
            enabled and self.cmb_tail.currentText() == FrameTail.CUSTOM.value)

    def _on_mode_changed(self, *_args) -> None:
        """模式下拉切换 → 立即重算节拍参数显隐（纯 UI，不受 _rebuilding 屏蔽）。"""
        self._update_mode_fields()

    def _update_mode_fields(self) -> None:
        """发送节拍参数按当前模式显隐，与 core 实际生效逻辑一一对应：

        - fixed   → 固定间隔
        - random  → 随机下限 / 上限
        - burst   → 突发条数 / 周期
        - lockstep→ 组间等待，组内由回复驱动
        - manual  → 无节拍参数、总量也不生效（手动发送不受 totalSend 限制），显示说明
        """
        mode = self.cmb_mode.currentData() or "fixed"
        visible = {
            "fixed": (self._pair_interval,),
            "lockstep": (self._pair_group_delay,),
            "random": (self._pair_rmin, self._pair_rmax),
            "burst": (self._pair_burst, self._pair_burst_every),
        }.get(mode, ())
        for pair in (self._pair_group_delay, self._pair_interval, self._pair_rmin, self._pair_rmax,
                     self._pair_burst, self._pair_burst_every):
            pair.setVisible(pair in visible)
        hints = {
            "lockstep": "一问一答，末条收到回复后开始组间等待",
            "manual": "不自动发送：启动组后点「手动发一条」逐条触发",
        }
        text = hints.get(mode, "")
        self._mode_hint.setText(text)
        self._mode_hint.setVisible(bool(text))
        self._pair_groups.setVisible(mode == "lockstep")
        self.chk_finish_group.setVisible(mode == "lockstep" and self._current_group() is not None)
        self.btn_steps.setVisible(mode == "lockstep")
        current = self._current_group()
        if mode == "lockstep" and current and current[1].send.periodMs:
            self._pair_group_delay.hide()
            self._mode_hint.setText(f"固定节拍 {current[1].send.periodMs} ms · 点指令设置调整")
        self._pair_total.setVisible(mode not in ("manual", "lockstep"))

    def _fill_config_form(self) -> None:
        current = self._current_group()
        if current is None:
            self._set_config_enabled(False)
            return
        _, g = current
        self._rebuilding = True
        try:
            self.ed_name.setText(g.name)
            self.ed_host.setText(g.host)
            self.sp_port.setValue(g.port)
            self.sp_conns.setValue(g.connections)
            self.chk_reconnect.setChecked(g.autoReconnect)
            self.cmb_format.setCurrentText(g.protocol.format.value)
            self.ed_templates.setPlainText("\n".join(g.protocol.templates))
            self.cmb_tail.setCurrentText(g.protocol.frameTail.value)
            self.ed_custom_tail.setText(g.protocol.customTail)
            self.ed_custom_tail.setEnabled(g.protocol.frameTail == FrameTail.CUSTOM)
            mode_index = self.cmb_mode.findData(g.send.mode)
            self.cmb_mode.setCurrentIndex(mode_index if mode_index >= 0 else 0)
            self.sp_interval.setValue(g.send.intervalMs)
            self.sp_rmin.setValue(g.send.randomMinMs)
            self.sp_rmax.setValue(g.send.randomMaxMs)
            self.sp_burst.setValue(g.send.burstCount)
            self.sp_burst_every.setValue(g.send.burstEveryMs)
            self.sp_total.setValue(g.send.totalSend)
            self.sp_groups.setValue(g.send.totalGroups)
            self.sp_delay.setValue(g.send.startDelayMs)
            self.sp_group_delay.setValue(g.send.groupDelayMs)
            self.sp_split.setValue(g.framing.splitChunks)
            self.sp_split_delay.setValue(g.framing.splitDelayMs)
            self.sp_coalesce.setValue(g.framing.coalesceN)
            self.sp_timeout.setValue(g.response.timeoutMs)
        finally:
            self._rebuilding = False
        self._set_config_enabled(True)
        # 模式没变时 currentTextChanged 不触发，显隐状态在这里兜底同步
        self._update_mode_fields()

    def _on_config_changed(self, *_args) -> None:
        if self._rebuilding:
            return
        current = self._current_group()
        if current is None:
            return
        index, g = current
        g.name = self.ed_name.text() or g.name
        g.host = self.ed_host.text().strip() or "127.0.0.1"
        g.port = self.sp_port.value()
        g.connections = self.sp_conns.value()
        g.autoReconnect = self.chk_reconnect.isChecked()
        try:
            g.protocol.format = ProtocolFormat(self.cmb_format.currentText())
        except ValueError:
            pass
        templates = [t.strip() for t in self.ed_templates.toPlainText().splitlines() if t.strip()]
        g.protocol.templates = templates or ["T2.1,{barcode}"]
        try:
            g.protocol.frameTail = FrameTail(self.cmb_tail.currentText())
        except ValueError:
            pass
        g.protocol.customTail = self.ed_custom_tail.text()
        self.ed_custom_tail.setEnabled(g.protocol.frameTail == FrameTail.CUSTOM)
        g.send.mode = self.cmb_mode.currentData() or "fixed"
        g.send.intervalMs = self.sp_interval.value()
        g.send.randomMinMs = self.sp_rmin.value()
        g.send.randomMaxMs = self.sp_rmax.value()
        g.send.burstCount = self.sp_burst.value()
        g.send.burstEveryMs = self.sp_burst_every.value()
        g.send.totalSend = self.sp_total.value()
        g.send.totalGroups = self.sp_groups.value()
        g.send.startDelayMs = self.sp_delay.value()
        g.send.groupDelayMs = self.sp_group_delay.value()
        g.framing.splitChunks = self.sp_split.value()
        g.framing.splitDelayMs = self.sp_split_delay.value()
        g.framing.coalesceN = self.sp_coalesce.value()
        g.response.timeoutMs = self.sp_timeout.value()
        # 列表卡片文字刷新（不重建避免选中丢失）
        item = self.group_list.item(index)
        if item is not None:
            self.group_list.setItemWidget(
                item, self._make_group_widget(g, self._group_state(index)))
        self._update_targets_label()

    # ------------------------------------------------------------ 启停

    def _update_run_controls(self) -> None:
        """启停类按钮按运行状态置灰：不可用的操作明确变灰，位置固定不跳动。

        - 启动全部：有启用的组、且并非这些组都在运行时可用
        - 停止全部 / 再次触发：有运行中（含已发满）的组时可用
        - 组级按钮随当前选中组的运行态

        「启动全部」只覆盖启用的组：未启用的组永远不跑，不能参与 all_running
        判断，否则该按钮会永远保持可用。停止全部仍按全部组统计，停用但还在
        跑的组也要能被一键停掉。
        """
        groups = self.engine.groups()
        n = len(groups)
        active = [i for i, g in enumerate(groups) if g.enabled]
        running_any = any(self.engine.is_group_running(i) for i in range(n))
        all_running = bool(active) and all(self.engine.is_group_running(i) for i in active)
        can_start = bool(active) and not all_running
        self.btn_start_all.setEnabled(can_start)
        self.btn_stop_all.setEnabled(running_any)
        independent = not self.timing.sync_mode.currentIndex()
        self.btn_restart.setEnabled(running_any and independent)
        self.btn_lite_start.setEnabled(can_start)
        self.btn_lite_stop.setEnabled(running_any)
        self.btn_lite_restart.setEnabled(running_any and independent)
        self.btn_start_all.setText(
            f"启动全部 ({len(active)}/{n})" if n else "启动全部")
        self.btn_lite_start.setText(
            f"启动 {len(active)}/{n}" if n else "启动全部")
        current = self._current_group()
        if current is None:
            self.btn_start_group.setEnabled(False)
            self.btn_stop_group.setEnabled(False)
            self.btn_manual.setEnabled(False)
        else:
            index, _g = current
            is_running = self.engine.is_group_running(index)
            self.btn_start_group.setEnabled(not is_running)
            self.btn_stop_group.setEnabled(is_running)
            self.btn_manual.setEnabled(is_running and independent)

    def _start_all(self) -> None:
        groups = self.engine.groups()
        targets = [i for i, g in enumerate(groups) if g.enabled]
        if not targets:
            self._status_error("没有启用的组：勾选左侧组名前的方框后再启动")
            return
        cohort = None
        sync = self.timing.sync_mode.currentIndex()
        if sync:
            if self.engine.running_workers() or any(groups[i].send.mode != "lockstep" for i in targets):
                self._status_error("同步仅用于全部停止后，从启动全部运行启用的等回复组")
                return
            if sync == 2 and len({groups[i].send.totalGroups for i in targets}) != 1:
                self._status_error("每组同步要求所有组的发送组数一致")
                return
            cohort = Cohort(sum(max(1, groups[i].connections) for i in targets),
                            sync == 2, self.timing.sync_timeout.value())
        self.timing.begin()
        for i in targets:
            self.engine.start_group(i, cohort)
        if self._run_epoch == 0.0:
            self._run_epoch = time.time()
        self._refresh_group_list()
        skipped = len(groups) - len(targets)
        self._status_info(
            f"已启动 {len(targets)} 组"
            + (f"（{skipped} 个未启用组已跳过）" if skipped else ""))

    def _stop_all(self) -> None:
        if self.chk_finish_group.isChecked() and any(
                g.send.mode == "lockstep" and self.engine.is_group_running(i)
                for i, g in enumerate(self.engine.groups())):
            self.engine.request_group_stop()
            self._status_info("正在停止，等回复连接将完成当前组。再次停止可立即中断")
            return
        self.engine.stop_all()
        self._run_epoch = 0.0
        self.timing.finish(self._stats_rows())
        self._refresh_group_list()
        self._status_info("已停止全部")

    def _restart_all(self) -> None:
        """再次触发：运行中（含发满总量）的组清零计数再发一轮，连接不断开。"""
        restarted = self.engine.restart_all()
        self._refresh_group_list()
        if restarted:
            self._status_info(
                f"已再次触发 {restarted} 组：计数清零、从头再发一轮，连接保持不断开")
        else:
            self._status_error("没有运行中的组可再次触发，请先启动")

    def _restart_group(self) -> None:
        current = self._current_group()
        if current is None:
            return
        index, g = current
        if self.engine.restart_group(index):
            self._refresh_group_list()
            self._status_info(f"组 [{g.name}] 已再次触发：计数清零，连接不断开")
        else:
            self._status_error(f"组 [{g.name}] 未在运行，无法再次触发")

    def _start_group(self) -> None:
        if self.timing.sync_mode.currentIndex():
            self._status_error("同步模式请使用启动全部，单组运行请切换为独立循环")
            return
        current = self._current_group()
        if current is None:
            return
        index, g = current
        try:
            self._validate_group(g)
        except ValueError as exc:
            self._status_error(str(exc))
            return
        self.timing.begin()
        self.engine.start_group(index)
        if self._run_epoch == 0.0:
            self._run_epoch = time.time()
        self._refresh_group_list()
        self._status_info(f"组 [{g.name}] 已启动")

    def _stop_group(self) -> None:
        current = self._current_group()
        if current is None:
            return
        index, g = current
        if g.send.mode == "lockstep" and self.chk_finish_group.isChecked():
            self.engine.request_group_stop(index)
            self._status_info(f"组 [{g.name}] 正在停止，再次停止可立即中断")
            return
        self.engine.stop_group(index)
        if self.engine.running_workers() == 0:
            self._run_epoch = 0.0
            self.timing.finish(self._stats_rows())
        self._refresh_group_list()
        self._status_info(f"组 [{g.name}] 已停止")

    def _manual_send(self) -> None:
        current = self._current_group()
        if current is None:
            return
        index, g = current
        if not self.engine.is_group_running(index):
            self._status_error(f"组 [{g.name}] 未运行，先启动组")
            return
        self.engine.manual_send_group(index)
        self._status_info(f"组 [{g.name}] 已请求各连接发送一条")

    def _add_group(self) -> None:
        base = GroupConfig(name=f"PLC-{len(self.engine.groups()) + 1}")
        self.engine.groups().append(base)
        self._refresh_group_list()
        self.group_list.setCurrentRow(len(self.engine.groups()) - 1)

    def _clone_group(self) -> None:
        """把当前组参数完整复制一份追加到列表末尾（只换名字，其余照搬）。"""
        current = self._current_group()
        if current is None:
            return
        _, g = current
        clone = copy.deepcopy(g)
        names = {x.name for x in self.engine.groups()}
        base = f"{g.name}-副本"
        clone.name = base
        n = 2
        while clone.name in names:
            clone.name = f"{base}{n}"
            n += 1
        index = self.engine.add_group(clone)
        self._refresh_group_list()
        self.group_list.setCurrentRow(index)
        self._status_info(
            f"已克隆组 [{g.name}] → [{clone.name}]（末位，参数相同，可改端口/模板后单组启动）")

    def _del_group(self) -> None:
        current = self._current_group()
        if current is None:
            return
        index, g = current
        self.engine.remove_group(index)
        self._refresh_group_list()
        self._status_info(f"组 [{g.name}] 已删除")

    def _validate_group(self, g: GroupConfig) -> None:
        if not g.host:
            raise ValueError("目标 IP 不能为空")
        if not g.protocol.templates:
            raise ValueError("报文模板不能为空")
        try:
            from .core.protocol import RenderContext, render_payload
            render_payload(g.protocol.templates[0], g.protocol.format,
                           g.protocol.frameTail, g.protocol.customTail,
                           RenderContext(conn_label="check"))
        except ValueError as exc:
            raise ValueError(f"模板渲染失败: {exc}") from exc

    # ------------------------------------------------------------ 场景/导出

    @staticmethod
    def _resolve_scenario_source(source: str | None) -> Path | None:
        """快照里记录的场景文件路径 → 绝对路径。

        早期快照可能存的是相对路径（启动参数为相对路径时），按**程序目录**解析，
        不能按当前工作目录——便携版从别处双击启动时 CWD 未必是程序目录。
        """
        if not source:
            return None
        path = Path(source)
        return path if path.is_absolute() else (_APP_ROOT / path).resolve()

    def _update_scenario_view(self) -> None:
        """同步顶栏场景标签与窗口标题：显示当前场景文件名。

        未关联文件且不是恢复态时显示「内置示例」；启动时从上次会话快照恢复、
        又没有关联文件则显示「上次会话」。文件名过长按中间省略保留扩展名，
        tooltip 与任务栏标题给完整信息。
        """
        restored = "\n（启动时已按上次退出前的状态恢复，可能含未保存的修改）"
        if self._scenario_path is None:
            if self._session_restored:
                self.lbl_scenario.setText("上次会话")
                self.lbl_scenario.setToolTip(
                    "已自动恢复上次退出前的场景（未关联文件）" + restored
                    + "\n右键可恢复内置示例")
                self.setWindowTitle("PLC TCP 并发模拟器 — 上次会话")
                return
            self.lbl_scenario.setText("内置示例")
            self.lbl_scenario.setToolTip(
                "当前为内置示例场景（未关联文件）\n加载或保存场景后此处显示文件名")
            self.setWindowTitle("PLC TCP 并发模拟器")
            return
        name = self._scenario_path.name
        metrics = self.lbl_scenario.fontMetrics()
        self.lbl_scenario.setText(metrics.elidedText(name, Qt.ElideMiddle, 216))
        self.lbl_scenario.setToolTip(
            f"当前场景文件：\n{self._scenario_path}"
            + (restored if self._session_restored else "")
            + "\n右键可恢复内置示例")
        self.setWindowTitle(f"PLC TCP 并发模拟器 — {name}")

    def _scenario_menu(self, pos) -> None:  # noqa: ANN001 - Qt 签名
        """场景标签右键菜单：提供「自动恢复」的退出通道。"""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        act_default = menu.addAction("恢复内置示例")
        act_default.setToolTip("清除上次会话快照，回到出厂示例场景（会停止运行中的组）")
        act_default.setEnabled(self._scenario_path is not None or self._session_restored)
        chosen = menu.exec(self.lbl_scenario.mapToGlobal(pos))
        if chosen is act_default:
            self._reset_to_default_scenario()

    def _stop_all_before_load(self):
        if self.timing.running:
            self.engine.stop_all()
            self.timing.finish(self._stats_rows())

    def _reset_to_default_scenario(self) -> None:
        """回到内置示例并删掉上次会话快照，避免下次启动又被恢复回来。"""
        self._stop_all_before_load()
        self.engine.load_scenario(default_scenario())
        self._scenario_path = None
        self._session_restored = False
        clear_session(_APP_ROOT)
        self._update_scenario_view()
        self._events.clear()
        self.event_log.clear()
        self.raw_log.clear()
        self._run_epoch = 0.0
        self._refresh_group_list()
        self._refresh_stats()
        self._status_info("已恢复内置示例，上次会话快照已清除")

    def _load_scenario_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "加载场景", str(_APP_ROOT / "scenarios"),
            "场景文件 (*.json)")
        if not path:
            return
        try:
            scenario = load_scenario(path)
        except Exception as exc:  # noqa: BLE001
            self._status_error(f"场景加载失败: {exc}")
            return
        self._stop_all_before_load()
        self.engine.load_scenario(scenario)
        self._scenario_path = Path(path)
        self._session_restored = False
        self._update_scenario_view()
        self._events.clear()
        self.event_log.clear()
        self.raw_log.clear()
        self._run_epoch = 0.0
        self._refresh_group_list()
        self._refresh_stats()
        self._status_info(
            f"场景 [{Path(path).name}] 已加载（{len(scenario.groups)} 组）")

    def _save_scenario_dialog(self) -> None:
        # 已关联场景文件时预填当前路径，保存即覆盖当前文件（仍可在对话框里另存）
        default = str(self._scenario_path) if self._scenario_path else "scenario.json"
        path, _ = QFileDialog.getSaveFileName(
            self, "保存场景", default, "场景文件 (*.json)")
        if not path:
            return
        scenario = Scenario(name=Path(path).stem, groups=list(self.engine.groups()))
        try:
            save_scenario(scenario, path)
        except Exception as exc:  # noqa: BLE001
            self._status_error(f"保存失败: {exc}")
            return
        self._scenario_path = Path(path)
        self._session_restored = False
        self._update_scenario_view()
        self._status_info(f"场景已保存: {path}")

    def _export_csv(self) -> None:
        if not self._events:
            self._status_error("暂无事件可导出")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出事件 CSV", "events.csv", "CSV 文件 (*.csv)")
        if not path:
            return
        count = export_events_csv(list(self._events), path)
        self._status_info(f"已导出 {count} 条事件到 {path}")

    def _clear_all(self) -> None:
        self._events.clear()
        self.event_log.clear()
        self.raw_log.clear()
        self.engine.clear_frozen_stats()  # 已停止组的冻结结果一并丢弃
        self._refresh_stats()
        self._status_info("已清空日志与统计快照（运行中的连接继续累计）")

    # ------------------------------------------------------------ 定时刷新

    def _drain_events(self) -> None:
        events: list[Event] = []
        drained = 0
        while drained < 3000:
            try:
                events.append(self.engine.events.get_nowait())
                drained += 1
            except Exception:  # queue.Empty
                break
        if not events:
            return
        self._events.extend(events)

        # 按 tick 拼一次 HTML 再追加，别逐条 appendHtml（高频事件下会卡 UI）。
        event_chunks: list[str] = []
        raw_chunks: list[str] = []
        for ev in events:
            if self._event_visible(ev):
                event_chunks.append(self._event_html(ev))
            if ev.kind in ("send", "recv", "result", "busy", "fqf", "ready"):
                if self._raw_visible(ev):
                    raw_chunks.append(self._raw_html(ev))
        self.event_log.append_batch(event_chunks)
        self.raw_log.append_batch(raw_chunks)

    @staticmethod
    def _stamp(ev: Event) -> str:
        ts = time.strftime("%H:%M:%S", time.localtime(ev.ts))
        return f"{ts}.{int(ev.ts * 1000) % 1000:03d}"

    def _event_html(self, ev: Event) -> str:
        color = _KIND_COLORS.get(ev.kind, "#3A4553")
        seq = (f' <span style="color:#8A95A3">seq={ev.seq}</span>'
               if ev.seq >= 0 else "")
        lat = (f' <span style="color:#6B7684">lat={ev.latency_ms:.0f}ms</span>'
               if ev.latency_ms >= 0 else "")
        return (
            f'<span style="color:#8A95A3">{self._stamp(ev)}</span>&nbsp;'
            f'<span style="color:#5F6B7A">{html.escape(ev.conn)}</span>&nbsp;'
            f'<span style="color:{color};font-weight:500">{ev.kind}</span>'
            f'{seq}{lat}&nbsp;&nbsp;'
            f'<span style="color:#3A4553">{html.escape(ev.text)}</span>')

    def _raw_html(self, ev: Event) -> str:
        is_send = ev.kind == "send"
        color = "#185FA5" if is_send else "#3B6D11"
        arrow = "&gt;&gt;" if is_send else "&lt;&lt;"
        return (
            f'<span style="color:#8A95A3">{self._stamp(ev)}</span>&nbsp;'
            f'<span style="color:#3A4553">{html.escape(ev.conn)}</span>&nbsp;'
            f'<span style="color:{color}">{arrow}</span>&nbsp;'
            f'<span style="color:#3A4553">{html.escape(ev.text)}</span>')

    def _stats_rows(self) -> list[tuple[str, str, dict]]:
        """当前统计行 (组名, 连接名, 快照)，含已停止组的冻结结果。"""
        snapshot = self.engine.stats_snapshot()
        rows: list[tuple[str, str, dict]] = []
        groups = self.engine.groups()
        for index, conn_snaps in sorted(snapshot.items()):
            if index >= len(groups):
                continue
            g = groups[index]
            for j, s in enumerate(conn_snaps):
                label = f"{g.name}#{j}"
                rows.append((g.name, label, s))
        return rows

    @staticmethod
    def _hms(seconds: float) -> str:
        sec = max(0, int(seconds))
        if sec >= 3600:
            return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"
        return f"{sec // 60:02d}:{sec % 60:02d}"

    def _refresh_stats(self) -> None:
        if self.engine.collect_stopped() and not self.engine.running_workers():
            self._run_epoch = 0.0
            self._status_info("已停止全部")
        stats_rows = self._stats_rows()
        self.timing.update_rows(stats_rows)
        rows: list[tuple[str, dict]] = [(label, s) for _g, label, s in stats_rows]

        table = self.stats_table
        table.setRowCount(len(rows) + (1 if rows else 0))
        mono = QFont("Consolas", 9)
        for c, (label, s) in enumerate(rows):
            done = bool(s.get("done"))
            stopped = bool(s.get("stopped"))
            if stopped:
                connected, state_color = "■ 已停止", "#8A95A3"
            elif s.get("stopping"):
                connected, state_color = "收尾中", "#854F0B"
            elif done:
                connected, state_color = "◆ 已完成", "#185FA5"
            elif s["connected"]:
                connected, state_color = "● 已连接", "#3B6D11"
            else:
                connected, state_color = "○ 未连接", "#8A95A3"
            values = [
                label.rsplit("#", 1)[0], label, connected,
                str(s["sent"]), str(s["results"]), str(s["busy_dropped"]),
                str(s["fqf_dropped"]), str(s["timeouts"]),
                f"{s['drop_rate']:.2f}%",
                f"{s['lat_avg']:.1f}", f"{s['lat_p95']:.1f}",
                f"{s['lat_p99']:.1f}", f"{s['lat_max']:.1f}",
                str(s["completed_groups"]),
            ]
            for i, v in enumerate(values):
                item = QTableWidgetItem(v)
                if i >= 3:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    item.setFont(mono)
                elif i == 2:
                    item.setTextAlignment(Qt.AlignCenter)
                else:
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                if i == 2:
                    item.setForeground(QColor(state_color))
                    if stopped:
                        item.setToolTip(
                            "已停止：显示停止那一刻的最终统计，重新启动后重新计时")
                    elif done:
                        item.setToolTip("已发满本轮总量（只收不发），可再次触发")
                if i == 4 and s["results"] > 0:
                    item.setForeground(QColor("#3B6D11"))
                if i == 5 and s["busy_dropped"] > 0:
                    item.setForeground(QColor("#854F0B"))
                if i in (6, 7) and (s["fqf_dropped"] > 0 or s["timeouts"] > 0):
                    item.setForeground(QColor("#A32D2D"))
                table.setItem(c, i, item)

        total_sent = sum(s["sent"] for _, s in rows)
        total_drop = sum(s["dropped"] for _, s in rows)
        total_rate = (total_drop / total_sent * 100.0) if total_sent else 0.0

        if rows:
            summary = ["总计", "", f"{sum(1 for _, s in rows if s['connected'])}/{len(rows)}",
                       str(total_sent), str(sum(s["results"] for _, s in rows)),
                       str(sum(s["busy_dropped"] for _, s in rows)),
                       str(sum(s["fqf_dropped"] for _, s in rows)),
                       str(sum(s["timeouts"] for _, s in rows)),
                       f"{total_rate:.2f}%", "", "", "", "",
                       str(sum(s["completed_groups"] for _, s in rows))]
            r = len(rows)
            for i, v in enumerate(summary):
                item = QTableWidgetItem(v)
                item.setBackground(QColor("#F7F8FA"))
                f = QFont(mono if i >= 3 else table.font())
                f.setBold(True)
                item.setFont(f)
                if i == 2:
                    item.setTextAlignment(Qt.AlignCenter)
                else:
                    item.setTextAlignment(
                        (Qt.AlignRight if i >= 3 else Qt.AlignLeft) | Qt.AlignVCenter)
                if i >= 3:
                    item.setForeground(QColor("#3A4553"))
                table.setItem(r, i, item)

        # 停止后表格保留最后一轮结果，用一行脚注说明「这是冻结值 + 跑了多久」，
        # 免得把历史数据当成实时数据看。
        frozen = [s for _label, s in rows if s.get("stopped")]
        if frozen:
            starts = [s["started_at"] for s in frozen if s.get("started_at")]
            stop = max((s["stopped_at"] for s in frozen), default=0.0)
            span = max((s["elapsed"] for s in frozen), default=0.0)
            if starts and stop:
                note = (f"已停止 · {time.strftime('%H:%M:%S', time.localtime(min(starts)))}"
                        f"–{time.strftime('%H:%M:%S', time.localtime(stop))}"
                        f" 共 {self._hms(span)} · 结果已冻结，重新启动后重新计时")
            else:
                note = "已停止 · 结果已冻结"
            self.lbl_stats_note.setText(note)
            self.lbl_stats_note.setVisible(True)
        else:
            self.lbl_stats_note.setVisible(False)

        running = self.engine.running_workers()
        # 组状态（含「发满」异步到达）与启停按钮可用性随 500ms 刷新同步；
        # 签名没变时只更新按钮置灰，不重建列表（避免打断拖动/选择）。
        sig = self._group_states_sig()
        if sig != self._last_group_sig:
            self._refresh_group_list()
        else:
            self._update_run_controls()
        self.lbl_m_conn.setText(f"运行 {running} 连接")
        self.lbl_m_events.setText(f"事件 {len(self._events):,}")
        if self.lite_bar.isVisible():
            self.lbl_lite_status.setText(
                f"运行连接 {running} · 事件 {len(self._events):,} · 丢帧 {total_rate:.1f}%")
        self.lbl_m_drop.setText(f"丢帧 {total_rate:.1f}%")
        self.lbl_m_drop.setStyleSheet(
            "color: %s; font-size: 11px;" % ("#A32D2D" if total_rate > 0 else "#3B6D11"))
        self._check_alert(total_rate, running)

        # 隐藏到托盘时用 tooltip 汇报进度，鼠标划过图标即可看到是否还在跑
        if self.tray is not None and self.tray.isVisible():
            self.tray.setToolTip(
                f"PLC TCP 并发模拟器\n运行连接 {running} · 事件 {len(self._events):,}"
                f" · 丢帧 {total_rate:.1f}%")

        self.sb_conns.setText(f"运行连接 {running}")
        self.sb_events.setText(f"事件 {len(self._events):,}")
        if self._run_epoch > 0 and running > 0:
            elapsed = int(time.time() - self._run_epoch)
            self.sb_uptime.setText(
                f"已运行 {elapsed // 3600:02d}:{elapsed % 3600 // 60:02d}:{elapsed % 60:02d}")
        elif running == 0 and frozen:
            self.sb_uptime.setText(
                f"已停止 · 上轮 {self._hms(max(s['elapsed'] for s in frozen))}")
        else:
            self.sb_uptime.setText("未运行")

    def _status_info(self, text: str) -> None:
        self.sb_msg.setStyleSheet("color: #6B7684; font-size: 11px;")
        self.sb_msg.setText(text)

    def _status_error(self, text: str) -> None:
        self.event_log.appendPlainText(f"[!] {text}")
        self.sb_msg.setStyleSheet("color: #A32D2D; font-size: 11px;")
        self.sb_msg.setText(text)

    # ------------------------------------------------------------ 退出

    def closeEvent(self, event) -> None:  # noqa: ANN001, N802 - Qt 签名
        # 勾选「关闭到托盘」时点 × 只隐藏窗口，模拟继续跑；真正退出走托盘菜单。
        # 托盘不可用（远程桌面/被禁用）时退回正常退出，避免窗口消失又关不掉。
        if not self._quitting and self.btn_tray.isChecked() and self._hide_to_tray():
            event.ignore()
            return
        self.engine.stop_all()
        self.timing.finish(self._stats_rows())
        self.timing.shutdown()
        self._save_last_session()
        super().closeEvent(event)

    def _save_last_session(self) -> None:
        """退出时把当前场景写入快照，供下次启动恢复（含未保存的修改）。

        只动程序目录下的 last_session.json，不覆盖用户已保存的场景文件；
        目录只读等写失败场景静默跳过——不能因为存不了状态而卡住退出。
        仍是出厂示例且没关联文件时不留快照，下次启动照旧显示「内置示例」。
        """
        groups = list(self.engine.groups())
        if self._scenario_path is None and groups == default_scenario().groups:
            clear_session(_APP_ROOT)
            return
        name = self._scenario_path.stem if self._scenario_path else "scenario"
        save_session(_APP_ROOT, Scenario(name=name, groups=groups), self._scenario_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="plc-simulator-gui")
    parser.add_argument("--scenario", "-s", help="启动时加载的场景文件")
    args = parser.parse_args(argv)

    # Windows 上给进程一个独立 AppUserModelID，任务栏才会用本程序的图标
    # 而不是 python.exe 的图标（非打包运行时默认会归到 python 名下）。
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "EbsVision.PLCSimulator")
        except Exception:  # noqa: BLE001 - 仅影响任务栏图标
            pass

    app = QApplication(sys.argv)
    app.setStyleSheet(THEME_QSS)
    app.setWindowIcon(_app_icon())

    # 单实例：已有窗口在跑时不再开第二个——把那个窗口提到前台，本进程直接退出。
    # 代价是重复启动时仍会短暂创建一次 QApplication（约 0.5 s），换来的是
    # 判重与激活都走同一套本地套接字，不必在批处理里做窗口枚举。
    guard = InstanceGuard()
    if not guard.acquire():
        return 0

    window = MainWindow(scenario_path=args.scenario)
    guard.activated.connect(window.activate_from_launcher)
    app.aboutToQuit.connect(guard.close)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
