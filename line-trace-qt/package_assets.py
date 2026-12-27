"""为新生成的便携目录准备说明和许可，只分发已校验文件。"""
from __future__ import annotations

from hashlib import sha256
import importlib.metadata as metadata
import json
from pathlib import Path
import shutil
import sys
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
PKG = ROOT / "release" / "LineTraceQt"


def prepare():
    import PyInstaller
    import PySide6
    from PySide6.QtCore import qVersion

    target = PKG / "_internal" / "licenses"
    copying = next(p.locate() for p in metadata.files("pyinstaller")
                   if p.name.lower() == "copying.txt")
    if not (PKG / "LineTraceQt.exe").is_file() or (PKG / "data").exists():
        raise ValueError("请使用全新构建的便携目录")
    shutil.copytree(ROOT / "licenses", target)
    shutil.copyfile(ROOT / "README.md", PKG / "README.md")
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", target / "Python.txt")
    shutil.copyfile(copying, target / "PyInstaller.txt")
    modules = sorted(p.name for p in (PKG / "_internal" / "PySide6").glob("Qt6*.dll"))
    (target / "components.txt").write_text(
        f"Python {sys.version.split()[0]}\nPyInstaller {PyInstaller.__version__}\n"
        f"PySide6 {PySide6.__version__}\nShiboken6 {metadata.version('shiboken6')}\n"
        f"Qt {qVersion()}\n" + "\n".join(modules) + "\n", encoding="utf-8")
    print("Prepared", len(modules), "Qt modules and notices")


def archive():
    source = json.loads((ROOT / "version.json").read_text(encoding="utf-8"))
    version = source["version"]
    info = json.loads((PKG / "build-info.json").read_text(encoding="utf-8"))
    if source != json.loads((PKG / "version.json").read_text(encoding="utf-8")) or info["version"] != version:
        raise ValueError("打包版本不一致")
    output = PKG.with_name(f"LineTraceQt-{version}-win64.zip")
    entries = {f["path"]: f["sha256"] for f in info["files"]}
    actual = {p.relative_to(PKG).as_posix() for p in PKG.rglob("*") if p.is_file()}
    if actual != set(entries) | {"build-info.json"}:
        raise ValueError("目录含额外文件或清单不完整")
    for rel, expected in entries.items():
        path = PKG / rel
        if (".." in Path(rel).parts or path.is_symlink()
                or not path.resolve().is_relative_to(PKG.resolve())
                or not (rel.startswith("_internal/") or rel in ("README.md", "version.json", "LineTraceQt.exe"))
                or path.suffix.lower() in (".db", ".csv", ".log", ".sqlite3")
                or path.name.lower() == "settings.json"):
            raise ValueError(f"不应发布 {rel}")
        if sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"文件校验失败 {rel}")
    # 不分发构建机的用户名、机器名和源路径。
    for key in ("builtBy", "host", "source"):
        info.pop(key, None)
    with ZipFile(output, "x", compression=ZIP_DEFLATED, compresslevel=6) as z:
        for rel in sorted(entries):
            z.write(PKG / rel, PKG.name + "/" + rel)
        z.writestr(PKG.name + "/build-info.json", json.dumps(info, ensure_ascii=False, indent=2) + "\n")
    with ZipFile(output) as z:
        if z.testzip() is not None:
            raise ValueError("压缩包 CRC 失败")
    print(output, output.stat().st_size, "bytes", len(entries), "verified files")
    print("SHA256", sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    {"prepare": prepare, "zip": archive}[sys.argv[1]]()
