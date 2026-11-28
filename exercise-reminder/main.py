"""程序入口：单实例 + 托盘常驻 + 崩溃落盘。

启动策略：
  手动双击          → 直接把主界面显示出来（不用再去右下角找图标）
  开机自启 --silent → 只驻留托盘，不弹窗打扰
  已有实例在跑      → 通知它把窗口顶到前面，自己退出
"""
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QSharedMemory
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from ui.icon import make_icon
from ui.tray import TrayApp

IPC_NAME = "DeskMove-IPC"
_guard = None


def _crash_log(title: str, detail: str) -> None:
    """pythonw 没有控制台，异常必须落盘，否则双击后无声无息。"""
    try:
        from core.paths import data_dir
        (data_dir() / "crash.log").write_text(f"{title}\n\n{detail}", encoding="utf-8")
    except Exception:
        pass
    try:
        QMessageBox.critical(None, "工位微动启动失败",
                             f"{title}\n\n日志：%APPDATA%\\DeskMove\\crash.log\n\n{detail[-800:]}")
    except Exception:
        pass


def _raise_existing() -> bool:
    """把「显示窗口」的请求发给已在运行的实例。"""
    sock = QLocalSocket()
    sock.connectToServer(IPC_NAME)
    if not sock.waitForConnected(400):
        return False
    sock.write(b"show")
    sock.flush()
    sock.waitForBytesWritten(400)
    sock.disconnectFromServer()
    return True


def _dump_exercises() -> int:
    """命令行自查：打印动作库清单，用来核对新增动作是否生效。"""
    from core import exercises as ex
    for i, e in enumerate(ex.EXERCISES, 1):
        print(f"{i:2d}. {e.name:<12}{e.code:<20}"
              f"目标 {ex.default_target(e.code):>4} {ex.goal_unit(e.code):<3}"
              f"{'' if e.metric == 'other' else '报表列→' + e.metric}")
    print(f"共 {len(ex.EXERCISES)} 条")
    return 0


def main() -> int:
    global _guard
    if "--dump-exercises" in sys.argv:
        return _dump_exercises()
    silent = "--silent" in sys.argv

    app = QApplication(sys.argv)
    app.setApplicationName("DeskMove")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(make_icon())

    # 手动启动时，如果已经有实例，就让它把界面顶上来
    if not silent and _raise_existing():
        return 0

    _guard = QSharedMemory("DeskMove-SingleInstance")
    if not _guard.create(1):
        return 0                     # 已有实例，上面已经尝试唤起过

    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(None, "无法启动", "当前系统没有可用的通知区域（托盘）。")
        return 1

    try:
        tray = TrayApp(app, show_window=not silent)
    except Exception:
        _crash_log("启动时发生异常", traceback.format_exc())
        return 1

    # 监听第二次启动的「显示窗口」请求
    QLocalServer.removeServer(IPC_NAME)
    server = QLocalServer()
    server.newConnection.connect(tray.open_panel)
    server.listen(IPC_NAME)
    tray.ipc_server = server

    def _hook(exc_type, exc, tb):
        _crash_log("运行时发生异常",
                   "".join(traceback.format_exception(exc_type, exc, tb)))

    sys.excepthook = _hook
    keep = tray  # 保持引用，避免被回收
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
