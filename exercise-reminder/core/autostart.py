"""开机自启：写用户级 Run 键，免管理员权限。"""
import sys
from pathlib import Path

from .paths import ROOT

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_KEY_NAME = "DeskMove"
ENTRY = ROOT / "main.py"


def command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --silent'
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    if pythonw.exists():
        exe = pythonw
    return f'"{exe}" "{ENTRY}" --silent'


def is_enabled() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, APP_KEY_NAME)
            return True
    except (ImportError, FileNotFoundError, OSError):
        return False


def set_enabled(flag: bool) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                        winreg.KEY_SET_VALUE) as key:
        if flag:
            winreg.SetValueEx(key, APP_KEY_NAME, 0, winreg.REG_SZ, command())
        else:
            try:
                winreg.DeleteValue(key, APP_KEY_NAME)
            except FileNotFoundError:
                pass
