"""版本信息读取。

按 tools/toolver 的约定，版本号的唯一真源是 version.json，源码里不写死版本字符串。
查找顺序（先命中先用）：

1. 程序根目录的 build-info.json —— 现场离线包里的清单，含构建时间与文件指纹
2. 程序根目录的 version.json   —— 开发目录直接跑、或产物根目录同步过来的那份
3. 包内 version.json           —— PyInstaller 打进去的兜底，单独拷 exe 时也能显示
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict

from .utils import app_root, bundled_dir

_CACHE: Dict | None = None


def _read_json(path: Path) -> Dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def load(force: bool = False) -> Dict:
    global _CACHE
    if _CACHE is not None and not force:
        return dict(_CACHE)

    root = app_root()
    info = _read_json(root / "build-info.json")
    if info:
        _CACHE = {
            "version": str(info.get("version") or "dev"),
            "displayName": info.get("displayName") or "",
            "builtAt": info.get("builtAt") or "",
            "fileCount": info.get("fileCount", 0),
            "treeHash": info.get("treeHash") or "",
            "source": "build-info",
        }
        return dict(_CACHE)

    info = _read_json(root / "version.json")
    if info:
        _CACHE = {
            "version": str(info.get("version") or "dev"),
            "displayName": info.get("displayName") or "",
            "builtAt": "",
            "fileCount": 0,
            "treeHash": "",
            "source": "version.json",
        }
        return dict(_CACHE)

    info = _read_json(bundled_dir() / "version.json")
    if info:
        _CACHE = {
            "version": str(info.get("version") or "dev"),
            "displayName": info.get("displayName") or "",
            "builtAt": "",
            "fileCount": 0,
            "treeHash": "",
            "source": "bundled",
        }
        return dict(_CACHE)

    _CACHE = {"version": "dev", "displayName": "", "builtAt": "",
              "fileCount": 0, "treeHash": "", "source": "none"}
    return dict(_CACHE)


def version() -> str:
    return load().get("version") or "dev"
