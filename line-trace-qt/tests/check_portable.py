"""只启动本次解压的 EXE。隔离测试目录、Qt 与 Python 环境，按进程核对窗口并正常退出。"""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from line072 import make_line, deliver_late

user32 = ct.WinDLL("user32", use_last_error=True)
VISITOR = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [VISITOR, wt.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ct.c_int]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]


def frames(pid):
    visible = []

    @VISITOR
    def visit(hwnd, _):
        owner = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ct.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            name = ct.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, name, 512)
            visible.append((hwnd, name.value))
        return True

    user32.EnumWindows(visit, 0)
    return visible


def totals(db):
    if not db.exists():
        return None
    con = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1.0)
    try:
        return con.execute("SELECT count(*),count(DISTINCT code),count(DISTINCT stream) FROM event").fetchone()
    finally:
        con.close()


def launch(folder, expected):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV", "QT_", "QML", "_PYI"))}
    system = os.environ["SYSTEMROOT"]
    env["PATH"] = os.pathsep.join([os.path.join(system, "System32"), system])
    db = folder / "data" / "trace.sqlite3"
    start = time.monotonic()
    proc = subprocess.Popen([str(folder / "LineTraceQt.exe")], cwd=folder.parent, env=env)
    ready = False
    try:
        while time.monotonic() - start < 32:
            if proc.poll() is not None:
                raise RuntimeError(f"EXE 提前退出 {proc.returncode}")
            visible = frames(proc.pid)
            if any(t == "产线工件追溯" for h, t in visible):
                if totals(db) == expected:
                    time.sleep(1.8)
                    assert totals(db) == expected
                    assert [t for h, t in frames(proc.pid) if t] == ["产线工件追溯"], frames(proc.pid)
                    print("READY", expected, round(time.monotonic() - start, 2), "seconds", flush=True)
                    ready = True
                    break
            time.sleep(0.2)
        if not ready:
            raise AssertionError((frames(proc.pid), totals(db)))
    finally:
        # 只对本进程新建的测试实例操作。
        if proc.poll() is None:
            for hwnd, _ in frames(proc.pid):
                user32.PostMessageW(hwnd, 0x0010, 0, 0)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=10)
                raise
    assert proc.returncode == 0
    assert not (folder / "data" / "trace.lock").exists()


def check():
    v = json.loads((ROOT / "version.json").read_text(encoding="utf-8"))["version"]
    archive = ROOT / "release" / f"LineTraceQt-{v}-win64.zip"
    with TemporaryDirectory(prefix="072 便携验证 ") as tmp:
        base = Path(tmp)
        with ZipFile(archive) as z:
            assert all(i.filename.startswith("LineTraceQt/") and ".." not in Path(i.filename).parts
                       for i in z.infolist())
            z.extractall(base)
        folder = base / "LineTraceQt"
        info = json.loads((folder / "build-info.json").read_text(encoding="utf-8"))
        assert info["version"] == v and all(k not in info for k in ("host", "source", "builtBy"))
        assert info["fileCount"] == len(info["files"])
        assert not (folder / "data").exists()
        for entry in info["files"]:
            path = folder / entry["path"]
            assert path.is_file() and sha256(path.read_bytes()).hexdigest() == entry["sha256"], path
        print("Verified extracted files", info["fileCount"], v, info["treeHash"], flush=True)
        launch(folder, (0, 0, 0))
        settings = folder / "data" / "settings.json"
        assert not settings.exists()
        cfg = make_line(base / "五机模拟")
        cfg.save(settings)
        launch(folder, (1838, 200, 10))
        deliver_late(cfg)
        launch(folder, (1846, 200, 10))
        con = sqlite3.connect(folder / "data" / "trace.sqlite3")
        try:
            assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert con.execute("SELECT COUNT(*) FROM cursor_state").fetchone()[0] == 30
        finally:
            con.close()
        print("Portable cold start / simulated startup / offline replay OK", flush=True)


if __name__ == "__main__":
    check()
