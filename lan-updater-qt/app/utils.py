"""通用工具：路径、哈希、格式化、日志缓冲。"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def app_root() -> Path:
    """程序根目录。打包成 exe 后取 exe 所在目录，避免写进临时解包目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def bundled_dir() -> Path:
    """只读资源根目录（PyInstaller onefile 解包在 _MEIPASS）。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", app_root()))
    return app_root()


def web_dir() -> Path:
    """优先用 exe 旁边的 web 目录（方便现场改界面），否则用打包进去的。"""
    local = app_root() / "web"
    if (local / "index.html").exists():
        return local
    return bundled_dir() / "web"


def ensure_dir(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_json_atomic(path: Path, value) -> None:
    stream = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=path.stem + "-", suffix=".tmp", delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def data_dir() -> Path:
    return ensure_dir(app_root() / "data")


def logs_dir() -> Path:
    return ensure_dir(app_root() / "logs")


def human_size(n: float) -> str:
    if n is None:
        return "-"
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    v = float(n)
    while v >= 1024 and i < len(units) - 1:
        v /= 1024.0
        i += 1
    return ("%.0f %s" % (v, units[i])) if i == 0 else ("%.1f %s" % (v, units[i]))


def safe_rel(rel: str) -> str:
    """规范化相对路径，拒绝目录穿越。返回 a/b/c 形式。"""
    if rel is None:
        raise ValueError("路径为空")
    s = str(rel).replace("\\", "/").strip()
    while s.startswith("./"):
        s = s[2:]
    while s.startswith("/"):
        s = s[1:]
    parts = [p for p in s.split("/") if p not in ("", ".")]
    if not parts:
        raise ValueError("路径为空")
    if any(p == ".." for p in parts):
        raise ValueError("非法路径: %s" % rel)
    return "/".join(parts)


def to_os_path(rel: str) -> str:
    return safe_rel(rel).replace("/", os.sep)


def sha256_file(path, chunk: int = 1024 * 1024, stop_flag=None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            if stop_flag is not None and stop_flag():
                raise InterruptedError("已取消")
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def norm_ip(ip: str) -> str:
    return str(ip or "").strip()


def now_ts() -> float:
    return time.time()


def fmt_ts(ts=None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts or time.time()))


class LogBuffer:
    """线程安全的滚动日志缓冲，同时落盘。重启后从磁盘回读历史。"""

    def __init__(self, name: str, max_lines: int = 2000):
        self.name = name
        self.max_lines = max_lines
        self._lines = collections.deque(maxlen=max_lines)
        self._lock = threading.Lock()
        self._path = logs_dir() / ("%s.log" % name)
        self._fh = None
        self._preload()

    def _preload(self) -> None:
        try:
            if not self._path.exists():
                return
            with open(self._path, "r", encoding="utf-8", errors="replace") as f:
                tail = f.readlines()[-self.max_lines:]
            for line in tail:
                self._lines.append(line.rstrip("\r\n"))
        except Exception:
            pass

    def add(self, msg: str, level: str = "info") -> None:
        line = "%s [%s] %s" % (fmt_ts(), level.upper(), msg)
        with self._lock:
            self._lines.append(line)
            try:
                if self._fh is None:
                    self._fh = open(self._path, "a", encoding="utf-8", errors="replace")
                self._fh.write(line + "\n")
                self._fh.flush()
            except Exception:
                pass

    def tail(self, n: int = 400) -> list:
        with self._lock:
            return list(self._lines)[-n:]
