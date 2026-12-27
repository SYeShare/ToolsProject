from __future__ import annotations

import gc
import json
import sys
from PySide6.QtCore import QLockFile
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox, QStyle

from common import STYLE
from database import initialize
from domain import Settings
from startup import ROOT, DATA, DB, SETTINGS
from window import Window
from workers import drain_background


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("产线工件追溯")
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(STYLE)
    app.setWindowIcon(app.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView))
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(DATA / "trace.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            QMessageBox.warning(None, "无法启动", "请查看系统托盘是否已有实例，或检查本地 data 目录权限。")
            return 1
        settings = Settings.load(SETTINGS)
        initialize(DB)
        version = json.loads((ROOT / "version.json").read_text(encoding="utf-8-sig"))["version"]
    except Exception as exc:
        QMessageBox.critical(None, "无法打开产线数据", f"请检查本机配置和数据目录，原文件将保留。\n{exc}")
        return 1
    win = Window(settings, version)
    app.aboutToQuit.connect(win.shutdown)
    # 在 Qt 处理最后一轮 DeferredDelete 时释放子控件，避免解释器收尾时跨层析构。
    app.aboutToQuit.connect(win.deleteLater)
    if "--login" not in sys.argv or not win.in_tray():
        win.show()
    result = app.exec()
    drain_background()
    del win
    gc.collect()
    return result


if __name__ == "__main__":
    sys.exit(main())
