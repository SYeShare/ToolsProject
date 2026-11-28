#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""组装 Qt 版离线包：dist/LanUpdaterQt.exe + 设备端脚本 + 现场工具 + 文档 -> release/ + zip

组装完成后调用 tools/toolver 盖章（写 version.json + build-info.json），再打 zip。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CORE = ROOT.parent / "lan-updater"
sys.path.insert(0, str(CORE))
from app.config import preset_values
EXE = ROOT / "dist" / "LanUpdaterQt.exe"
TOOLVER = ROOT.parent / "toolver" / "toolver.py"
OUT_NAME = "LanUpdaterQt-离线包"
OUT_DIR = ROOT / "release" / OUT_NAME
ZIP_PATH = ROOT / "release" / (OUT_NAME + ".zip")


def _ignore_local_data(_dir: str, names: list[str]) -> set[str]:
    blocked = {"data", "logs", "devices.json", "config.json", "preset.json"}
    return {name for name in names
            if name.lower() in blocked
            or (name.lower().endswith(".tmp") and name.lower().startswith(("devices-", "config-", "preset-")))}


def main() -> int:
    parser = argparse.ArgumentParser(description="组装或更新 Qt 离线包")
    parser.add_argument("--update-existing", action="store_true", help="更新现有发布目录，保留运行数据")
    parser.add_argument("--include-preset-password", action="store_true", help="显式允许 ZIP 携带明文预设密码")
    args = parser.parse_args()
    if not EXE.is_file() or not (CORE / "agent" / "pull.ps1").is_file() or not TOOLVER.is_file():
        print("缺少 EXE、pull.ps1 或版本清单工具，已停止组装")
        return 1
    if args.update_existing and not OUT_DIR.is_dir():
        print("发布目录不存在，请先完整组装")
        return 1

    from PySide6.QtCore import QLockFile
    import uuid
    out_root = OUT_DIR.parent
    out_root.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(out_root / (OUT_DIR.name + ".lanupd.lock")))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        print("发布目录正在使用，请先退出工具")
        return 1
    archive = out_root / (OUT_NAME + ".previous-" + uuid.uuid4().hex[:12])
    old_zip = archive.with_name(archive.name + ".zip")
    moved_old = moved_zip = installed = False
    try:
        with tempfile.TemporaryDirectory(prefix=".lanupd-stage-", dir=out_root) as tmp:
            stage = Path(tmp) / OUT_NAME
            stage.mkdir()
            stage_zip = Path(tmp) / ZIP_PATH.name
            _copy_release_files(shutil.copy2, stage)
            if not _copy_preset(stage, args.include_preset_password):
                return 1
            sys.path.insert(0, str(TOOLVER.parent))
            import toolver
            info = toolver.load_version(ROOT)
            toolver.write_build_info(stage, ROOT, info)
            if not toolver.verify(stage, info).get("ok"):
                raise OSError("发布清单校验失败")
            for name in ("LanUpdaterQt.exe", "pull.ps1", "README.md", "现场部署说明.md", "version.json", "build-info.json"):
                if not (stage / name).is_file():
                    raise OSError("发布缺少必要文件：" + name)
            _write_zip(stage, stage_zip)
            # ZIP 仅包含新发布文件，不包含本机运行数据。
            if OUT_DIR.exists():
                for name in ("data", "logs", "preset.json"):
                    source, target = OUT_DIR / name, stage / name
                    if source.is_dir():
                        shutil.copytree(source, target, dirs_exist_ok=True, symlinks=True)
                    elif source.is_file():
                        shutil.copy2(source, target)
                OUT_DIR.rename(archive)
                moved_old = True
            if ZIP_PATH.exists():
                ZIP_PATH.rename(old_zip)
                moved_zip = True
            stage.rename(OUT_DIR)
            installed = True
            stage_zip.rename(ZIP_PATH)
        print("已更新发布目录及 ZIP：" + str(OUT_DIR))
        if moved_old:
            print("旧发布及其数据保留于：" + str(archive))
        return 0
    except Exception as exc:
        print("发布失败：%s" % exc)
        try:
            if installed:
                OUT_DIR.rename(out_root / (OUT_NAME + ".failed-" + uuid.uuid4().hex[:12]))
            if moved_old:
                archive.rename(OUT_DIR)
            if moved_zip and not ZIP_PATH.exists():
                old_zip.rename(ZIP_PATH)
        except OSError as rollback:
            print("自动恢复失败，请保留并检查旧发布路径 %s：%s" % (archive, rollback))
        return 1
    finally:
        lock.unlock()


def _copy_release_files(copy_file, out_dir: Path) -> None:
    copy_file(EXE, out_dir / EXE.name)

    # 设备端脚本与现场工具复用 lan-updater 的那一份，避免两处维护
    pull = CORE / "agent" / "pull.ps1"
    if pull.exists():
        copy_file(pull, out_dir / pull.name)
    packaging = CORE / "packaging"
    if packaging.exists():
        for item in packaging.iterdir():
            if _ignore_local_data("", [item.name]):
                continue
            target = out_dir / item.name
            if item.is_dir():
                shutil.copytree(item, target, dirs_exist_ok=True, ignore=_ignore_local_data,
                                copy_function=copy_file)
            else:
                copy_file(item, target)
    # Qt 版自己的现场文档覆盖 Web 版那份（部署步骤不一样：没有浏览器、没有控制台窗口）
    own_packaging = ROOT / "packaging"
    if own_packaging.exists():
        for item in own_packaging.iterdir():
            if _ignore_local_data("", [item.name]):
                continue
            target = out_dir / item.name
            if item.is_dir():
                shutil.copytree(item, target, dirs_exist_ok=True, ignore=_ignore_local_data,
                                copy_function=copy_file)
            else:
                copy_file(item, target)
    readme = ROOT / "README.md"
    if readme.exists():
        copy_file(readme, out_dir / "README.md")


def _copy_preset(out_dir: Path, include_password: bool = False) -> bool:
    # 预设配置（可选）：放在工具根目录就一起打进包，现场机器首次运行即带上默认凭据/目录
    preset = ROOT / "preset.json"
    if preset.exists():
        try:
            data = preset_values(json.loads(preset.read_text(encoding="utf-8-sig")))
        except (OSError, ValueError):
            print("无法读取全局预设，已停止组装")
            return False
        if not include_password:
            data.pop("smb_password", None)
        (out_dir / "preset.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print("已带上预设配置 preset.json")

    return True


def _write_zip(out_dir: Path, zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, _dirs, files in os.walk(out_dir):
            for fn in files:
                full = Path(root) / fn
                z.write(full, (Path(OUT_NAME) / full.relative_to(out_dir)).as_posix())

    total = sum(f.stat().st_size for f in out_dir.rglob("*") if f.is_file())
    print("离线包目录 : %s" % out_dir)
    print("压缩包     : %s (%.1f MB)" % (zip_path, zip_path.stat().st_size / 1024 / 1024))
    print("解压后大小 : %.1f MB" % (total / 1024 / 1024))
    print("\n内容：")
    for root, _dirs, files in os.walk(out_dir):
        rel = Path(root).relative_to(out_dir)
        for fn in sorted(files):
            p = Path(root) / fn
            print("  %-46s %8.1f KB" % (str(rel / fn), p.stat().st_size / 1024))


if __name__ == "__main__":
    sys.exit(main())
