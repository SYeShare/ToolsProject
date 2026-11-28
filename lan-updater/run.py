#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""启动入口：python run.py [--port 8787] [--bind 0.0.0.0] [--no-browser]"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

from app.config import Config          # noqa: E402
from app.server import serve           # noqa: E402


def main() -> int:
    cfg = Config()
    ap = argparse.ArgumentParser(description="LAN Updater - 局域网设备更新工具")
    ap.add_argument("--bind", default=None, help="监听地址，默认 0.0.0.0（允许局域网访问）")
    ap.add_argument("--port", type=int, default=None, help="监听端口，默认 8787")
    ap.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = ap.parse_args()

    patch = {}
    if args.bind:
        patch["bind"] = args.bind
    if args.port:
        patch["port"] = args.port
    if patch:
        cfg.update(patch)

    bind = args.bind or cfg.get("bind") or "0.0.0.0"
    port = args.port or int(cfg.get("port") or 8787)

    try:
        serve(bind=bind, port=port, open_browser=not args.no_browser)
    except RuntimeError as e:
        print("启动失败：%s" % e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
