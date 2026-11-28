"""运行时生成的应用图标（带「有新结果」红点）。

不额外塞 .ico 文件：按 16/24/32/48/64/128/256 画一组「LU」圆角方块，
任务结束而窗口不在前台时换成带红点的版本，任务栏和窗口左上角都能看到变化。
（Qt6 没有 QtWinExtras，任务栏覆盖角标需要自己调 ITaskbarList3，这里用窗口图标
+ 标题前缀 + QApplication.alert 闪任务栏，效果够用且不依赖 COM。）
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPen, QPixmap

SIZES = (16, 24, 32, 48, 64, 128, 256)


def _pixmap(size: int, badge: bool) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)

    box = QRectF(size * 0.06, size * 0.06, size * 0.88, size * 0.88)
    grad = QLinearGradient(box.topLeft(), box.bottomRight())
    grad.setColorAt(0.0, QColor("#3b82f6"))
    grad.setColorAt(1.0, QColor("#1e40af"))
    p.setPen(Qt.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(box, size * 0.22, size * 0.22)

    f = QFont("Arial")
    f.setBold(True)
    f.setPixelSize(max(7, int(size * 0.36)))
    p.setFont(f)
    p.setPen(QColor("#ffffff"))
    p.drawText(box, Qt.AlignCenter, "LU" if size >= 24 else "L")

    if badge:
        d = size * 0.30
        dot = QRectF(size - d - size * 0.03, size - d - size * 0.03, d, d)
        p.setBrush(QColor("#ef4444"))
        p.setPen(QPen(QColor("#ffffff"), max(1.0, size * 0.05)))
        p.drawEllipse(dot)
    p.end()
    return pm


def app_icon(badge: bool = False) -> QIcon:
    icon = QIcon()
    for size in SIZES:
        icon.addPixmap(_pixmap(size, badge))
    return icon
