#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""LAN Updater Qt 版入口：python main.py"""
from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from PySide6.QtCore import QLockFile
from PySide6.QtGui import QFont                    # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox         # noqa: E402

from ui.appicon import app_icon                   # noqa: E402
from ui.common import QSS                          # noqa: E402
from ui.main_window import MainWindow              # noqa: E402


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("LAN Updater Qt")
    app.setStyle("Fusion")          # 让 QSS 在各版本 Windows 上表现一致
    app.setStyleSheet(QSS)
    app.setFont(QFont("Microsoft YaHei", 9))
    app.setWindowIcon(app_icon())   # 任务栏 / Alt-Tab 用同一个图标（有结果时窗口会换成带红点的）

    from app.utils import app_root
    root = app_root()
    lock = QLockFile(str(root.parent / (root.name + ".lanupd.lock")))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        QMessageBox.warning(None, "工具正在运行", "另一个实例或发布更新正在使用此目录。请先退出后重试。")
        return 1
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
