"""登录启动只有勾选并保存时才登记。"""
import os
from pathlib import Path
import subprocess
import sys

FROZEN = bool(getattr(sys, "frozen", False))
ROOT = (Path(sys.executable) if FROZEN else Path(__file__)).resolve().parent
DATA = ROOT / "data"
SETTINGS = DATA / "settings.json"
DB = DATA / "trace.sqlite3"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "VisionLineTraceQt"


def command():
    exe = Path(sys.executable)
    if FROZEN:
        args = [str(exe)]
    else:
        gui = exe.with_name("pythonw.exe")
        args = [str(gui if gui.is_file() else exe), str(ROOT / "main.py")]
    return subprocess.list2cmdline([*args, "--login"])


def change_login(enabled):
    if os.name != "nt":
        if enabled:
            raise ValueError("登录自启仅支持 Windows")
        return
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
        try:
            current, _ = winreg.QueryValueEx(key, RUN_NAME)
        except FileNotFoundError:
            current = None
        if current and current != command():
            raise ValueError("另一安装目录已设置本工具的登录启动，请先在原目录取消。")
        if enabled:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, command())
        elif current is not None:
            winreg.DeleteValue(key, RUN_NAME)


def persist(before, after):
    after.validate()
    changed = before.autorun != after.autorun
    if changed:
        change_login(after.autorun)
    try:
        after.save(SETTINGS)
    except OSError:
        if changed:
            change_login(before.autorun)
        raise
