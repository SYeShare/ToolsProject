# -*- coding: utf-8 -*-
"""打包便携版：把源码 + Python 运行时 + PySide6 组装成可直接拷贝使用的目录。

用法（在开发机上执行，目标机无需联网、无需装 Python）：
    python 打包便携版.py               # 完整打包（首次或换 Python/PySide6 版本时）
    python 打包便携版.py --sync-only   # 只同步源码/场景/启动脚本/离线说明，不重建 runtime

**改完源码要交付离线包时，跑 --sync-only 即可**（秒级完成）：runtime 只在
Python/PySide6 版本变化时才需要重建，日常功能改动只是 3 个源码包 + 说明文档。

产出：
    dist/plc-simulator/
      run_gui.bat / run_cli.bat / _find_python.bat
      plc_simulator\\          程序源码与图标资源
      scenarios\\             场景文件
      runtime\\               裁剪后的 Python + PySide6
      离线使用说明.md

实现要点：**只复制需要的文件**，不做「先全量复制再删除」的裁剪，
因此脚本本身不产生批量删除动作，重复执行更新程序文件，场景只补缺失文件。
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# 版本盖章器与 tools/ 下其它工具共用（tools/toolver）：读 version.json 写
# build-info.json，清单里的路径相对产物根目录，现场可直接逐文件比对。
sys.path.insert(0, str(HERE.parent / "toolver"))
try:
    import toolver
except ImportError as exc:
    raise SystemExit(f"无法加载 toolver，已取消打包：{exc}") from exc

DIST = HERE / "dist" / "plc-simulator"

# Python 根目录下直接需要的文件（其余 .dll/.exe 不复制）
PY_ROOT_FILES = (
    "python.exe",
    "pythonw.exe",
    "python3.dll",
    "python313.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "LICENSE.txt",
)

# 标准库里不参与运行的目录
LIB_SKIP = {
    "site-packages", "test", "idlelib", "tkinter", "turtledemo",
    "ensurepip", "lib2to3", "pydoc_data", "__pycache__",
}

# site-packages 中仅保留这两个包
SITE_KEEP = ("PySide6", "shiboken6")

# PySide6 内剔除的目录（体积大头，QtWidgets 程序用不到）
PYSIDE_SKIP_DIRS = {
    "resources", "translations", "qml", "metatypes",
    "include", "typesystems", "libs",
}

# PySide6 内剔除的文件前缀（WebEngine / QML / 设计器 / 多媒体等）
PYSIDE_SKIP_PREFIX = (
    "Qt6WebEngine", "QtWebEngine", "Qt6Qml", "Qt6Quick", "QtQuick",
    "Qt6Pdf", "QtPdf", "Qt6Designer", "Qt6ShaderTools",
    "Qt6Multimedia", "Qt6Charts", "Qt6DataVisualization",
    "avcodec-", "avformat-", "avutil-", "swresample-", "swscale-",
    "Qt6Positioning", "Qt6Sensors", "Qt6SerialPort", "Qt6Bluetooth",
    "Qt6Nfc", "Qt6Test", "Qt6Sql", "Qt6Xml", "Qt6WebChannel",
    "Qt6WebSockets",
)


def _skip_pyside(dirname: str, names: list[str]) -> list[str]:
    """PySide6 目录的复制过滤器。"""
    out = []
    for n in names:
        if n in PYSIDE_SKIP_DIRS:
            out.append(n)
        elif any(n.startswith(p) for p in PYSIDE_SKIP_PREFIX):
            out.append(n)
        elif n == "__pycache__":
            out.append(n)
    return out


def _skip_lib(dirname: str, names: list[str]) -> list[str]:
    """标准库复制过滤器（仅在最上层跳过 site-packages 等）。"""
    base = Path(dirname)
    if base.name != "Lib":
        return [n for n in names if n == "__pycache__"]
    return [n for n in names if n in LIB_SKIP]


def dir_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _copy_new_scenario(src, dst):
    """独占创建，已有现场配置即使与开发目录同名也不会被覆盖。"""
    try:
        target = open(dst, "xb")
    except FileExistsError:
        return dst
    try:
        with target, open(src, "rb") as source:
            shutil.copyfileobj(source, target)
    except OSError:
        Path(dst).unlink(missing_ok=True)
        raise
    return dst


def sync_sources() -> None:
    """同步源码/场景/启动脚本/离线说明到 dist（不触碰 runtime）。

    源码侧 ignore __pycache__/*.pyc，同时清掉目标包内的陈旧字节码缓存，
    保证离线包内容与开发目录一致（旧 .pyc 虽会因 mtime 失效，但留着不干净）。
    """
    DIST.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    package = DIST / "plc_simulator"
    shutil.copytree(HERE / "plc_simulator", package, dirs_exist_ok=True, ignore=ignore)
    for cache in package.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    shutil.copytree(HERE / "scenarios", DIST / "scenarios", dirs_exist_ok=True,
                    ignore=ignore, copy_function=_copy_new_scenario)
    for name in ("run_gui.bat", "run_cli.bat", "_find_python.bat",
                 "requirements.txt", "README.md"):
        src = HERE / name
        if src.exists():
            shutil.copy2(src, DIST / name)
    (DIST / "离线使用说明.md").write_text(OFFLINE_README, encoding="utf-8")


def stamp_version() -> None:
    """两种打包入口在文件复制成功后统一升版一次，失败还原版本元数据。"""
    markers = [HERE / "version.json", DIST / "version.json", DIST / "build-info.json"]
    previous = {p: p.read_bytes() if p.exists() else None for p in markers}
    try:
        if toolver.main(["bump", str(HERE)]) != 0:
            raise RuntimeError("版本递增失败")
        version = toolver.load_version(HERE)["version"]
        toolver.write_build_info(DIST, HERE)
        info = toolver.read_build_info(DIST)
        if (not info or info.get("version") != version or not info.get("builtAt")
                or toolver.load_version(DIST)["version"] != version
                or not toolver.verify(DIST, toolver.load_version(HERE))["ok"]):
            raise RuntimeError("版本或文件清单校验失败，请重新打包")
    except BaseException:
        for path, data in previous.items():
            if data is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(data)
        raise
    print(f"构建时间：{info['builtAt']}")
    print(f"版本盖章：v{info['version']} · {info['fileCount']} 个文件 · "
          f"fingerprint {info['treeHash'][:12]}")
    for warning in info.get("warnings", []):
        print(f"  ! {warning}")


def build() -> None:
    py_root = Path(sys.base_prefix).resolve()
    if not (py_root / "python.exe").exists():
        raise SystemExit(f"找不到 Python 运行时: {py_root}")

    print(f"[1/4] 复制程序源码 -> {DIST}")
    sync_sources()

    print(f"[2/4] 复制解释器（源: {py_root}）")
    runtime = DIST / "runtime"
    runtime.mkdir(exist_ok=True)
    for name in PY_ROOT_FILES:
        src = py_root / name
        if src.exists():
            shutil.copy2(src, runtime / name)
    if (py_root / "DLLs").exists():
        shutil.copytree(py_root / "DLLs", runtime / "DLLs", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    print("[3/4] 复制标准库与 PySide6（按白名单筛选，不做事后删除）")
    shutil.copytree(py_root / "Lib", runtime / "Lib", dirs_exist_ok=True,
                    ignore=_skip_lib)

    for pkg in SITE_KEEP:
        src = py_root / "Lib" / "site-packages" / pkg
        if not src.exists():
            raise SystemExit(f"缺少依赖包: {src}")
        dst = runtime / "Lib" / "site-packages" / pkg
        shutil.copytree(src, dst, dirs_exist_ok=True,
                        ignore=_skip_pyside if pkg == "PySide6"
                        else shutil.ignore_patterns("__pycache__"))

    print("[4/4] 离线说明已在第 1 步随源码同步写入")

    size = dir_size(DIST) / (1024 * 1024)
    print(f"完成：{DIST}")
    print(f"总体积：{size:.0f} MB（含 Python 运行时与 PySide6）")


OFFLINE_README = """# PLC TCP 并发模拟器 · 离线使用说明

本目录是**免安装**的便携版：目标电脑不需要装 Python、不需要联网、不需要装任何依赖。

## 使用

1. 把整个 `plc-simulator` 目录拷到目标电脑（U 盘、共享盘均可，建议放在非系统盘的固定位置）。
2. 双击 `run_gui.bat` 启动图形界面；命令行模式双击 `run_cli.bat`。
3. 场景文件在 `scenarios\\`，界面里可加载/保存。

## 环境要求

| 项目 | 要求 |
|---|---|
| 操作系统 | Windows 10 / 11，**64 位**（x64） |
| Python | **不需要**，已内置在 `runtime\\` |
| 第三方库 | **不需要**，PySide6 已内置 |
| VC++ 运行库 | **不需要**单独安装，`runtime\\` 内已带 `vcruntime140.dll` |
| 网络 | **不需要** |

> 32 位系统、ARM 版 Windows 不能用这一包（运行时是 x64 构建）。

## 原理

`run_gui.bat` 调用 `_find_python.bat` 探测解释器，优先级：

1. `runtime\\python.exe`（本目录自带）—— 便携版走这条；
2. PATH 上的 `python`（自动跳过 Windows 应用商店的 0 字节别名存根）；
3. `py` 启动器；
4. 开发机上 WorkBuddy 自带的便携 Python。

同一套脚本在开发机与离线机器上都能用，不需要改配置。

## 常见问题

- **双击闪一下就没了**：在目录内打开命令提示符，执行
  `runtime\\python.exe -m plc_simulator.gui --scenario scenarios\\example.json`，
  错误信息会直接打印出来。
- **重复双击没有出现第二个窗口**：图形界面是**单实例**的，第二次双击只会把已经在跑的
  窗口提到前台（锁屏等系统不允许切前台时任务栏会闪）。要换场景请在界面里加载，
  或先关掉现有窗口再启动。
- **目录里多出 `last_session.json`**：上次退出时的场景快照（含未保存的修改），用于启动自动恢复；
  想回到出厂示例，右键界面顶部的场景名 →「恢复内置示例」，或直接删掉该文件。
- **被杀毒软件拦截**：便携版把解释器与 Qt 运行库打包在一起，部分杀软会误报，
  需把整个目录加入白名单。
- **图标/字体异常**：确认 `runtime\\Lib\\site-packages\\PySide6\\plugins\\` 未被删除。
- **换机器继续用**：整个目录拷走即可，场景与配置都在目录内。

## 体积说明

打包时只复制 QtCore / QtGui / QtWidgets 及其插件、platforms、imageformats，
已排除 WebEngine、QML、翻译、开发头文件等未使用组件。
如需保留某个 Qt 模块，调整 `打包便携版.py` 顶部的剔除列表后重新打包。
"""


if __name__ == "__main__":
    if "--sync-only" in sys.argv[1:]:
        print(f"仅同步源码（保留 runtime）-> {DIST}")
        sync_sources()
    else:
        build()
    stamp_version()
    print(f"版本与清单校验通过：{DIST}")
