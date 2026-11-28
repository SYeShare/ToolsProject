"""提醒窗：右下角无边框卡片，不抢焦点、不出声、30 秒自隐。"""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from core import exercises as ex_mod

STYLE = """
#card { background:#FFFFFF; border:1px solid #70AD47; border-radius:12px; }
QLabel#title { font-size:15px; font-weight:500; color:#1A1A1A; }
QLabel#sub   { font-size:12px; color:#5F5E5A; }
QPushButton#quick {
    background:#E2EFDA; border:1px solid #70AD47; border-radius:8px;
    padding:9px 10px; font-size:13px; color:#1A1A1A; text-align:left;
}
QPushButton#quick:hover { background:#C6E0B4; }
QPushButton#ghost {
    background:transparent; border:none; color:#5F5E5A;
    font-size:12px; padding:6px 8px;
}
QPushButton#ghost:hover { color:#1A1A1A; }
"""


class ReminderPopup(QWidget):
    picked = Signal(str)
    later = Signal()
    skip = Signal()
    more = Signal()
    ignored = Signal()

    AUTO_HIDE_MS = 30_000

    def __init__(self, quick_codes, interval_min: int, snooze_min: int):
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.Tool
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedWidth(340)
        self.setStyleSheet(STYLE)
        self._done = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame(self)
        card.setObjectName("card")
        outer.addWidget(card)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(9)

        title = QLabel("该起身了")
        title.setObjectName("title")
        sub = QLabel(f"已连续 {interval_min} 分钟 · 起来动 30 秒")
        sub.setObjectName("sub")
        lay.addWidget(title)
        lay.addWidget(sub)

        for code in quick_codes:
            ex = ex_mod.by_code(code)
            if not ex:
                continue
            amt = ex_mod.default_amount(ex)
            text = ex_mod.amount_text(ex, amt["sets"], amt["reps"], amt["seconds"])
            btn = QPushButton(f"{ex.name}    {text}")
            btn.setObjectName("quick")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, c=code: self._pick(c))
            lay.addWidget(btn)

        row = QHBoxLayout()
        row.setSpacing(2)
        b_more = QPushButton("其他动作")
        b_later = QPushButton(f"稍后 {snooze_min} 分钟")
        b_skip = QPushButton("跳过")
        for b in (b_more, b_later, b_skip):
            b.setObjectName("ghost")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        b_more.clicked.connect(lambda: self._emit(self.more))
        b_later.clicked.connect(lambda: self._emit(self.later))
        b_skip.clicked.connect(lambda: self._emit(self.skip))
        row.addWidget(b_more)
        row.addStretch(1)
        row.addWidget(b_later)
        row.addWidget(b_skip)
        lay.addLayout(row)

        self._auto = QTimer(self)
        self._auto.setSingleShot(True)
        self._auto.timeout.connect(lambda: self._emit(self.ignored))
        self._auto.start(self.AUTO_HIDE_MS)

    # ---------- 行为 ----------
    def _emit(self, sig):
        if self._done:
            return
        self._done = True
        self._auto.stop()
        sig.emit()
        self.close()

    def _pick(self, code):
        if self._done:
            return
        self._done = True
        self._auto.stop()
        self.picked.emit(code)
        self.close()

    def place(self):
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.adjustSize()
        self.move(area.right() - self.width() - 16,
                  area.bottom() - self.height() - 16)
