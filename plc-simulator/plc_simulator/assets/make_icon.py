# -*- coding: utf-8 -*-
"""由源图生成应用图标（多尺寸 ICO + 256px 预览）。

用法：
    python plc_simulator/assets/make_icon.py

输入：app-source.png（1024x1024，深蓝底 + PLC 模块 + 青色信号波形，带透明圆角）
产出：app.ico（16/20/24/32/40/48/64/128/256）、app.png（256px 预览）

源图是最终视觉稿，脚本只负责重采样与打包，但小尺寸需要单独取景：
源稿构图是"宽幅内容条"——模块+引脚+走线约占宽 90%、却只占高 47%，
上下各约 26% 是深色渐变底（渐变右下端 #051423 近黑）。整幅等比缩到
小尺寸时，深色底在视觉上成为一圈黑边，主体反而缩成中间一条。
因此 SMALL_SIZES 以下走「主体取景」：以 PLC 模块为中心裁
CHIP_CROP_SIDE 见方（模块约占 97% 宽、含引脚约 80% 高），重打圆角
遮罩，让模块撑满小图标。接线走线在 <=64px 下细于 1px，裁掉不损失信息。
"""

from __future__ import annotations

import struct
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QBuffer, QRectF, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter, QPainterPath

SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
SMALL_SIZES = 64          # <= 该尺寸使用主体取景
# 主体（PLC 模块 + 顶部引脚）在 1024 源图中的实测范围：
#   x[220-804]（模块宽 584）、y[266-747]（含引脚高 481），中心约 (512, 506)。
# 600 = 模块宽 584 + 左右各 8px 余量，模块占满宽度方向。
CHIP_CENTER = (512.0, 506.0)
CHIP_CROP_SIDE = 600
CORNER_RATIO = 0.22       # 圆角半径 / 边长，与源稿一致
ASSETS = Path(__file__).resolve().parent
SOURCE = ASSETS / "app-source.png"


def load_source() -> QImage:
    img = QImage(str(SOURCE))
    if img.isNull():
        raise SystemExit(f"源图读取失败: {SOURCE}")
    # 调色板图直接缩放会丢 alpha 平滑，先转真彩
    if img.format() != QImage.Format_ARGB32_Premultiplied:
        img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    return img


def _round_mask(img: QImage, ratio: float = CORNER_RATIO) -> QImage:
    """按圆角矩形裁剪 alpha，裁切放大后重新贴合图标外形。"""
    out = QImage(img.size(), QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing, True)
    r = img.width() * ratio
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, img.width(), img.height()), r, r)
    p.setClipPath(path)
    p.drawImage(0, 0, img)
    p.end()
    return out


def render(source: QImage, size: int) -> QImage:
    if size > SMALL_SIZES:
        return source.scaled(size, size, Qt.KeepAspectRatio,
                             Qt.SmoothTransformation)
    # 主体取景：以 PLC 模块为中心裁方形，去掉上下各约 26% 的深色背景留白，
    # 让模块主体撑满小尺寸图标（走线在 <=64px 下细于 1px，裁掉不损失信息）
    off_x = int(CHIP_CENTER[0] - CHIP_CROP_SIDE / 2)
    off_y = int(CHIP_CENTER[1] - CHIP_CROP_SIDE / 2)
    sub = source.copy(off_x, off_y, CHIP_CROP_SIDE, CHIP_CROP_SIDE)
    scaled = sub.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return _round_mask(scaled)


def write_ico(path: Path, images: list[tuple[int, QImage]]) -> None:
    """写多尺寸 ICO（PNG 负载，Vista 及以上支持）。"""
    payloads: list[tuple[int, bytes]] = []
    for size, img in images:
        buf = QBuffer()
        buf.open(QBuffer.WriteOnly)
        img.save(buf, "PNG")
        payloads.append((size, bytes(buf.data())))
        buf.close()
    header = struct.pack("<HHH", 0, 1, len(payloads))
    offset = 6 + 16 * len(payloads)
    entries = b""
    for size, data in payloads:
        dim = 0 if size >= 256 else size  # 0 表示 256
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32,
                               len(data), offset)
        offset += len(data)
    with open(path, "wb") as fh:
        fh.write(header + entries + b"".join(d for _, d in payloads))


def main() -> int:
    app = QGuiApplication(sys.argv)
    source = load_source()
    images = [(s, render(source, s)) for s in SIZES]
    write_ico(ASSETS / "app.ico", images)
    render(source, 256).save(str(ASSETS / "app.png"))
    # 16px 放大 12 倍，便于目视检查小尺寸可读性
    zoom = Path(tempfile.gettempdir()) / "plc_icon_16_zoom.png"
    render(source, 16).scaled(192, 192, Qt.IgnoreAspectRatio,
                              Qt.FastTransformation).save(str(zoom))
    print("icon written:", ASSETS / "app.ico", "| sizes:", [s for s, _ in images])
    print("16px zoom  :", zoom)
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
