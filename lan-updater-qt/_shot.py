#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""离线截图：启动主窗口，把四个页面各抓一张 PNG。

用法：python _shot.py [输出目录]
不依赖外部截图工具，直接 grab 窗口内容，改版后可以快速看效果。
"""
from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else BASE / "docs"
OUT.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(BASE))

from PySide6.QtCore import QTimer                       # noqa: E402
from PySide6.QtGui import QFont                         # noqa: E402
from PySide6.QtWidgets import QApplication              # noqa: E402

from ui.common import QSS                               # noqa: E402
from ui.main_window import MainWindow                   # noqa: E402

app = QApplication(sys.argv)
app.setStyle("Fusion")
app.setStyleSheet(QSS)
app.setFont(QFont("Microsoft YaHei", 9))

win = MainWindow()
win.resize(1180, 800)
win.show()

names = ["devices", "files", "run", "history"]
state = {"i": 0}


def snap():
    i = state["i"]
    if i > 0:
        win.grab().save(str(OUT / ("qt-%s.png" % names[i - 1])))
        print("saved", names[i - 1])
    if i >= len(names):
        app.quit()
        return
    win.steps.setCurrentRow(i)
    state["i"] = i + 1
    QTimer.singleShot(700, snap)


QTimer.singleShot(1500, snap)
sys.exit(app.exec())
