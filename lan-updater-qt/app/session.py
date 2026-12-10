"""会话状态：记住上一次的下发组合，下次打开直接恢复。"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict

from .utils import data_dir, fmt_ts, now_ts


def _norm_path(v: Any) -> str:
    s = str(v or "").strip()
    if os.name == "nt" and s:
        s = s.replace("/", "\\")
    return s

DEFAULT: Dict[str, Any] = {
    "source_dir": "",
    "files": [],
    "device_ids": [],
    "channel": "smb",
    "target": "",
    "skip_same": True,
    "backup": True,
    "updated": "",
    "updated_ts": 0,
}


class SessionStore:
    def __init__(self, path: Path | None = None):
        self._path = path or (data_dir() / "session.json")
        self._lock = threading.RLock()
        self._data: Dict[str, Any] = dict(DEFAULT)
        self.load()

    def load(self) -> Dict[str, Any]:
        with self._lock:
            if self._path.exists():
                try:
                    raw = json.loads(self._path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        for k in DEFAULT:
                            if k in raw:
                                self._data[k] = raw[k]
                except Exception:
                    pass
            return dict(self._data)

    def get(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def save(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            for k in ("source_dir", "target"):
                if k in patch and patch[k] is not None:
                    self._data[k] = _norm_path(patch[k])
            if "channel" in patch and patch["channel"] in ("smb", "http"):
                self._data["channel"] = patch["channel"]
            for k in ("skip_same", "backup"):
                if k in patch and patch[k] is not None:
                    self._data[k] = bool(patch[k])
            if "files" in patch and isinstance(patch["files"], list):
                # 最多记 5 万条，防止异常数据把文件撑爆
                self._data["files"] = [str(x) for x in patch["files"]][:50000]
            if "device_ids" in patch and isinstance(patch["device_ids"], list):
                self._data["device_ids"] = [str(x) for x in patch["device_ids"]][:2000]
            self._data["updated"] = fmt_ts()
            self._data["updated_ts"] = now_ts()
            try:
                self._path.write_text(
                    json.dumps(self._data, ensure_ascii=False, indent=1), encoding="utf-8"
                )
            except Exception:
                pass
            return dict(self._data)

    def clear(self) -> None:
        with self._lock:
            self._data = dict(DEFAULT)
            try:
                self._path.unlink(missing_ok=True)
            except Exception:
                pass
