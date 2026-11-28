#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""组装离线运行包：dist/LanUpdater.exe + 设备端脚本 + 现场工具 + 文档 -> release/ + zip

组装完成后调用 tools/toolver 给产物盖章（写 version.json + build-info.json），
再打 zip —— 这样现场拿到的离线包里就带着版本号与逐文件指纹，
可以直接用 tools/Check-ToolVersion.ps1 跟 U 盘里的新包做比对。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXE = ROOT / "dist" / "LanUpdater.exe"
AGENT = ROOT / "agent" / "pull.ps1"
PACKAGING = ROOT / "packaging"
README = ROOT / "README.md"
TOOLVER = ROOT.parent / "toolver" / "toolver.py"
OUT_NAME = "LanUpdater-离线包"
OUT_DIR = ROOT / "release" / OUT_NAME
ZIP_PATH = ROOT / "release" / (OUT_NAME + ".zip")


def _empty_dir(root: Path) -> None:
    """清理旧输出。失败时停止组装，避免把现场运行留下的数据带入新包。"""
    for item in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if item.is_symlink() or item.is_file():
            item.unlink()
        else:
            item.rmdir()


def _ignore_local_data(_dir: str, names: list[str]) -> set[str]:
    blocked = {"data", "logs", "devices.json", "config.json", "preset.json"}
    return {name for name in names
            if name.lower() in blocked
            or (name.lower().endswith(".tmp") and name.lower().startswith(("devices-", "config-", "preset-")))}


def stamp_release() -> bool:
    """调用 tools/toolver 生成 build-info.json（失败不阻断打包）。"""
    if not TOOLVER.exists():
        print("! 没找到 tools/toolver/toolver.py，跳过盖章（离线包将没有 build-info.json）")
        return False
    try:
        result = subprocess.run(
            [sys.executable, str(TOOLVER), "stamp", ROOT.name],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        out = (result.stdout or "").strip()
        err = (result.stderr or "").strip()
        if out:
            print(out)
        if result.returncode != 0:
            print("! 盖章失败：%s" % (err or out or "返回码 %d" % result.returncode))
            return False
        return True
    except Exception as e:
        print("! 盖章异常：%s" % e)
        return False


def main() -> int:
    if not EXE.exists():
        print("缺少 dist/LanUpdater.exe，请先执行 build.ps1 打包")
        return 1
    if not PACKAGING.exists():
        print("缺少 packaging 目录")
        return 1

    out_root = ROOT / "release"
    out_root.mkdir(parents=True, exist_ok=True)
    try:
        _empty_dir(out_root)
    except OSError as e:
        print("无法清理旧离线包，已停止组装（系统错误 %s）" % e.errno)
        return 1
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    shutil.copy2(EXE, OUT_DIR / EXE.name)
    if AGENT.exists():
        shutil.copy2(AGENT, OUT_DIR / AGENT.name)
    if README.exists():
        shutil.copy2(README, OUT_DIR / "README.md")
    for item in PACKAGING.iterdir():
        if _ignore_local_data("", [item.name]):
            continue
        target = OUT_DIR / item.name
        if item.is_dir():
            shutil.copytree(item, target, ignore=_ignore_local_data)
        else:
            shutil.copy2(item, target)

    stamp_release()

    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, _dirs, files in os.walk(OUT_DIR):
            for fn in files:
                full = Path(root) / fn
                arc = Path(OUT_NAME) / full.relative_to(OUT_DIR)
                z.write(full, arc.as_posix())

    total = sum(f.stat().st_size for f in OUT_DIR.rglob("*") if f.is_file())
    print("离线包目录 : %s" % OUT_DIR)
    print("压缩包     : %s (%.1f MB)" % (ZIP_PATH, ZIP_PATH.stat().st_size / 1024 / 1024))
    print("解压后大小 : %.1f MB" % (total / 1024 / 1024))
    print("\n内容：")
    for root, _dirs, files in os.walk(OUT_DIR):
        rel = Path(root).relative_to(OUT_DIR)
        for fn in sorted(files):
            p = Path(root) / fn
            print("  %-46s %8.1f KB" % (str(rel / fn), p.stat().st_size / 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
