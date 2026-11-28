# -*- coding: utf-8 -*-
"""单实例控制：同一台电脑只保留一个 GUI 窗口。

再次双击启动脚本时不新开窗口，而是把已经在跑的窗口提到前台，新进程随即退出。

实现分两层：

1. **判重**：主窗口进程用 ``QLocalServer`` 占用一个本地套接字（Windows 下即
   命名管道），名字按当前用户名隔离——同一台机器上多人同时登录（远程桌面、
   快速用户切换）时各自的窗口互不干扰。
2. **前置**：新进程连上后发一条 ``ACTIVATE``，已有实例收到即从最小化/托盘
   恢复到前台；新进程退出前再补一次 Win32 ``SetForegroundWindow``——
   Windows 的前台锁定会拒绝后台进程的激活请求，只靠 Qt 的
   ``activateWindow()`` 经常抢不过来（任务栏图标闪一下，窗口仍在后面）。

非 Windows 平台不做强制前置，保留 Qt 自身行为。
"""

from __future__ import annotations

import getpass
import sys
import time

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

# 新进程 -> 已有实例：把主窗口提到前台
_CMD_ACTIVATE = b"ACTIVATE"
_CONNECT_TIMEOUT_MS = 400
_IO_TIMEOUT_MS = 400
# 上一个实例异常退出时管道可能还没释放，listen 失败后短暂重试几次
_LISTEN_ATTEMPTS = 3
_LISTEN_RETRY_DELAY = 0.1

# Win32 ShowWindow 命令
_SW_SHOW = 5
_SW_RESTORE = 9


def instance_key(suffix: str = "") -> str:
    r"""本地套接字名（Windows 下映射为 ``\\.\pipe\<name>``）。

    ``suffix`` 仅供测试隔离，正式启动不要传。
    """
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001 - 取不到用户名时退回固定值
        user = "default"
    return f"EbsVision-PLCSimulator-{user or 'default'}{suffix}"


def notify_existing(key: str) -> bool:
    """请求已有实例前置窗口。

    返回 True 表示确实连上了一个在跑的实例（说明本进程应当直接退出）；
    返回 False 表示没有实例在监听，可以用 :class:`InstanceGuard` 占位。
    """
    socket = QLocalSocket()
    socket.connectToServer(key)
    if not socket.waitForConnected(_CONNECT_TIMEOUT_MS):
        return False
    socket.write(_CMD_ACTIVATE)
    socket.flush()
    # 管道写由独立写线程推进，必须让事件流转起来数据才真正离开本地缓冲区；
    # 只等 waitForBytesWritten，在「服务端与客户端同进程」（单测场景）时会一直等到超时，
    # 随后 disconnect 会把还没送出的命令丢掉。
    deadline = time.monotonic() + _IO_TIMEOUT_MS / 1000
    while socket.bytesToWrite() and time.monotonic() < deadline:
        if QCoreApplication.instance() is None:
            socket.waitForBytesWritten(50)
        else:
            QCoreApplication.processEvents(QEventLoop.AllEvents, 10)
        time.sleep(0.005)
    socket.disconnectFromServer()
    if socket.state() != QLocalSocket.LocalSocketState.UnconnectedState:
        socket.waitForDisconnected(_IO_TIMEOUT_MS)
    return True


class InstanceGuard(QObject):
    """单实例占位器：占住本地套接字，收到启动请求时发出 ``activated``。

    用法::

        guard = InstanceGuard()
        if not guard.acquire():
            return 0                      # 已有实例，已请求其前置窗口
        guard.activated.connect(window.activate_from_launcher)
    """

    activated = Signal()

    def __init__(self, key: str | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._key = key or instance_key()
        self._server: QLocalServer | None = None

    @property
    def key(self) -> str:
        return self._key

    def acquire(self) -> bool:
        """尝试成为唯一实例；已有实例时先请求其前置窗口，再返回 False。"""
        for attempt in range(_LISTEN_ATTEMPTS):
            if notify_existing(self._key):
                return False
            # 上次异常退出可能留下套接字文件（Unix）；Windows 的命名管道随进程释放，此行为空操作
            QLocalServer.removeServer(self._key)
            server = QLocalServer(self)
            # 只允许当前用户连接：其他账户无法伪造激活请求
            server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
            if server.listen(self._key):
                server.newConnection.connect(self._on_new_connection)
                self._server = server
                return True
            server.deleteLater()
            if attempt + 1 < _LISTEN_ATTEMPTS:
                # 启动阶段短暂阻塞可以接受（最坏 0.2 s），换来的是上一个实例退出瞬间的重试机会
                time.sleep(_LISTEN_RETRY_DELAY)
        return False

    def close(self) -> None:
        """停止监听并清理套接字文件（退出时调用，可重复调用）。"""
        if self._server is None:
            return
        self._server.close()
        QLocalServer.removeServer(self._key)
        self._server.deleteLater()
        self._server = None

    def _on_new_connection(self) -> None:
        server = self._server
        if server is None:
            return
        while server.hasPendingConnections():
            socket = server.nextPendingConnection()
            # 槽函数不闭包捕获 socket：句柄由 server 的父子关系持有，
            # 用 sender() 取回，避免 Python 包着一层已 deleteLater 的对象。
            socket.readyRead.connect(self._on_socket_readable)
            socket.disconnected.connect(self._on_socket_disconnected)
            # 请求方发完就断开，数据可能在信号连上之前就已到达
            self._on_ready_read(socket)

    def _on_socket_readable(self) -> None:
        socket = self.sender()
        if isinstance(socket, QLocalSocket):
            self._on_ready_read(socket)

    def _on_socket_disconnected(self) -> None:
        socket = self.sender()
        if isinstance(socket, QLocalSocket):
            # 先收尾读一次：断开瞬间管道里可能还有没被 readyRead 取走的命令
            self._on_ready_read(socket)
            socket.deleteLater()

    def _on_ready_read(self, socket: QLocalSocket) -> None:
        data = bytes(socket.readAll())
        if not data:
            return
        # 命令只有 8 字节，正常一次到齐；用动态属性兜住被拆包的极端情况
        buffered = bytes(socket.property("instanceBuffer") or b"") + data
        if _CMD_ACTIVATE in buffered:
            socket.setProperty("instanceBuffer", b"")
            self.activated.emit()
        else:
            socket.setProperty("instanceBuffer", buffered)


def force_foreground(window) -> None:  # noqa: ANN001 - QWidget，避免在此模块引入 QtWidgets
    """Windows 下把窗口压到最前。

    调用前应先执行 Qt 侧的 ``show()/raise_()/activateWindow()``；这里只补
    系统层面的强制前置，不负责显示/还原（那是窗口自己的事）。
    """
    if sys.platform != "win32":
        return
    try:
        handle = int(window.winId())
    except (RuntimeError, TypeError, ValueError):
        return
    if handle:
        _win_force_foreground(handle)


def _win_force_foreground(handle: int) -> None:
    """SetForegroundWindow 的可靠版本：抢不到就临时挂接前台线程的输入队列。"""
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:  # noqa: BLE001 - 非 Windows 或 ctypes 不可用，直接跳过
        return
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # 必须显式声明参数类型：默认按 c_int 传会把 64 位窗口句柄截断
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.SetFocus.argtypes = [wintypes.HWND]
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                    ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD

        if not user32.IsWindow(handle):
            return
        # 最小化要还原，托盘隐藏要显示：后面的前置动作需要一个能上前的窗口
        user32.ShowWindow(handle, _SW_RESTORE if user32.IsIconic(handle) else _SW_SHOW)
        if user32.SetForegroundWindow(handle):
            return

        foreground = user32.GetForegroundWindow()
        fg_thread = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
        my_thread = kernel32.GetCurrentThreadId()
        attached = False
        if fg_thread and fg_thread != my_thread:
            attached = bool(user32.AttachThreadInput(my_thread, fg_thread, True))
        try:
            user32.BringWindowToTop(handle)
            user32.SetForegroundWindow(handle)
            user32.SetFocus(handle)
        finally:
            if attached:
                user32.AttachThreadInput(my_thread, fg_thread, False)

        if user32.GetForegroundWindow() != handle:
            # 系统拒绝（锁屏、UAC 安全桌面、前台锁定）时至少闪任务栏，
            # 让用户知道窗口在哪；点任务栏图标后闪烁自动停止。
            _flash_taskbar(user32, handle)
    except Exception:  # noqa: BLE001 - 前置失败不影响窗口继续运行
        return


def _flash_taskbar(user32, handle: int) -> None:  # noqa: ANN001 - ctypes 句柄
    """任务栏按钮闪烁，直到窗口被激活（FLASHW_TIMERNOFG）。"""
    try:
        import ctypes
        from ctypes import wintypes

        class _Info(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("hwnd", wintypes.HWND),
                ("dwFlags", wintypes.DWORD),
                ("uCount", wintypes.UINT),
                ("dwTimeout", wintypes.DWORD),
            ]

        _FLASHW_ALL = 0x00000003
        _FLASHW_TIMERNOFG = 0x0000000C
        info = _Info(ctypes.sizeof(_Info), handle,
                     _FLASHW_ALL | _FLASHW_TIMERNOFG, 3, 0)
        user32.FlashWindowEx(ctypes.byref(info))
    except Exception:  # noqa: BLE001 - 仅是提示手段，失败可忽略
        return
