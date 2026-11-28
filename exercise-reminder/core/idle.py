"""空闲检测：键盘鼠标无输入超过阈值就停止计时。"""
import ctypes
import sys
from ctypes import wintypes


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_seconds() -> float:
    if not sys.platform.startswith("win"):
        return 0.0
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
    ok = ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
    if not ok:
        return 0.0
    # GetTickCount 为 32 位，按无符号回绕计算
    now = ctypes.windll.kernel32.GetTickCount()
    delta = (now - info.dwTime) & 0xFFFFFFFF
    return delta / 1000.0
