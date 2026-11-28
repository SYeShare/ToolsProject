#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成 exe / 窗口用的 app.ico（多尺寸，PNG 压缩）。

界面里的窗口图标是运行时代码画的（ui/appicon.py），但 exe 文件本身的图标
必须在打包时塞进去，所以这里离线生成一份多尺寸 ico 给 PyInstaller 用。
用法：python make_icon.py
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

from PySide6.QtCore import QBuffer, QByteArray   # noqa: E402
from PySide6.QtGui import QGuiApplication        # noqa: E402

from ui.appicon import SIZES, _pixmap            # noqa: E402

OUT = BASE / "app.ico"


def png_bytes(size: int) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)                     # 必须让 QByteArray 活到用完，不能传临时对象
    buf.open(QBuffer.WriteOnly)
    try:
        if not _pixmap(size, False).save(buf, "PNG"):
            raise RuntimeError("PNG 编码失败：%d" % size)
    finally:
        buf.close()
    return bytes(ba)


def build_ico(sizes) -> bytes:
    images = [(s, png_bytes(s)) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))      # reserved / type=icon / count
    entries, blobs, offset = b"", b"", 6 + 16 * len(images)
    for size, data in images:
        entries += struct.pack(
            "<BBBBHHII",
            0 if size >= 256 else size,                  # width（256 记 0）
            0 if size >= 256 else size,                  # height
            0, 0, 1, 32, len(data), offset,              # 调色板/保留/色深/大小/偏移
        )
        blobs += data
        offset += len(data)
    return header + entries + blobs


def main() -> int:
    app = QGuiApplication(sys.argv)          # QPixmap 需要 GUI app
    data = build_ico(SIZES)
    OUT.write_bytes(data)
    print("生成 %s（%d 种尺寸，%.1f KB）" % (OUT.name, len(SIZES), len(data) / 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
