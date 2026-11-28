# -*- coding: utf-8 -*-
"""PLC TCP Simulator - 多线程并发压测与协议行为验证工具。

用于模拟多台 PLC 客户端连接 VisionFlowMaster（TCP Server），
测量多流程并发场景下的丢帧率、触发-回复延迟与 BUSY 行为。

详见 README.md。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

# 版本号的唯一真源是工具根目录的 version.json（与本包同级），打包时由
# tools/toolver 连同 build-info.json 一起写进产物目录。源码里不再手写版本字符串：
# 手写的那份一定会和实际打包内容脱节。
_ROOT = Path(__file__).resolve().parent.parent


def _load_meta() -> dict:
    meta: dict = {}
    for name in ("version.json", "build-info.json"):
        try:
            meta.update(json.loads((_ROOT / name).read_text(encoding="utf-8")))
        except Exception:
            continue
    return meta


_META = _load_meta()

__version__ = str(_META.get("version") or "dev")
BUILT_AT = str(_META.get("builtAt") or "")
TREE_HASH = str(_META.get("treeHash") or "")


def _built_at_text() -> str:
    if not BUILT_AT:
        return ""
    try:
        return datetime.fromisoformat(BUILT_AT).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return BUILT_AT


def version_text(short: bool = False) -> str:
    """一行可读版本：`v2026.11.20.1 · 2026-11-20 14:45`。

    未打包（源码目录跑）时没有 builtAt，只显示版本号并标注 dev。
    """
    built = _built_at_text()
    if short or not built:
        return "v" + __version__
    return f"v{__version__} · {built}"
