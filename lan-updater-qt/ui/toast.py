"""右下角轻提示（对应 Web 版的 toast）。

现场用下来，模态消息框的问题是「每次都要点一下」，批量操作时非常烦；
而完全不提示又会让人怀疑「刚才点到了吗」。这里做成 Web 版那样的浮层：
右下角堆叠、按类型带左侧色条、几秒后自己消失、点一下也能关掉。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel

# 类型 →（左侧色条, 内底色）
KINDS = {
    "info": ("#2563eb", "#f7faff"),
    "ok": ("#12855f", "#f4fbf8"),
    "warn": ("#b45309", "#fffbf3"),
    "err": ("#c2261d", "#fdf5f4"),
}


class Toast(QFrame):
    def __init__(self, text: str, kind: str, parent):
        super().__init__(parent)
        accent, bg = KINDS.get(kind, KINDS["info"])
        self.setObjectName("Toast")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            "QFrame#Toast { background:%s; border:1px solid #e3e8ef;"
            " border-left:3px solid %s; border-radius:7px; }" % (bg, accent))

        h = QHBoxLayout(self)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(8)
        dot = QLabel("●")
        dot.setStyleSheet("color:%s; font-size:10px; background:transparent;" % accent)
        h.addWidget(dot, 0, Qt.AlignTop)

        lb = QLabel(text)
        lb.setWordWrap(True)
        lb.setStyleSheet("color:#1c2430; font-size:12px; background:transparent;")
        fm = lb.fontMetrics()
        width = min(330, max(110, fm.horizontalAdvance(text) + 8))
        lb.setFixedWidth(width)
        lb.setMinimumHeight(max(fm.height(), lb.heightForWidth(width)))
        h.addWidget(lb, 1)
        self.adjustSize()


class ToastHost:
    """挂在主窗口上的浮层管理器，最多同时显示 4 条。"""

    MAX = 4

    def __init__(self, window):
        self.win = window
        self.items: list[Toast] = []

    def show(self, text: str, kind: str = "info", msec: int = 4200) -> None:
        if not text:
            return
        t = Toast(text, kind, self.win)
        t.mousePressEvent = lambda _ev: self.dismiss(t)   # 点一下立刻关
        t.show()
        t.raise_()
        self.items.append(t)
        if len(self.items) > self.MAX:
            self.dismiss(self.items[0])
        self.layout()
        QTimer.singleShot(msec, lambda: self.dismiss(t))

    def dismiss(self, t: Toast) -> None:
        if t in self.items:
            self.items.remove(t)
        try:
            t.hide()
            t.deleteLater()
        except RuntimeError:
            pass
        self.layout()

    def layout(self) -> None:
        # 从下往上排，留出状态栏的高度
        y = self.win.height() - 34
        for t in reversed(self.items):
            y -= t.height() + 8
            t.move(max(12, self.win.width() - t.width() - 26), max(8, y))

    def reposition(self) -> None:
        self.layout()
