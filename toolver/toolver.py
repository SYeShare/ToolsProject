# -*- coding: utf-8 -*-
"""工具版本标识（tools 全目录共用）。

设计要点见 doc/工具版本标识/README.md，这里只记三条硬约束：

1. **版本号的唯一真源是各工具根目录的 `version.json`**。源码里不再手写版本字符串，
   运行时读文件、打包时读文件，任何一处都不复制数字。
2. **打包产物根目录的 `build-info.json` 由本模块生成**，记录 version / builtAt /
   fileCount / treeHash 与逐文件 SHA256。现场判断「是不是同一份」靠 treeHash，
   定位差异靠 files 数组。
3. **清单里的路径是相对产物根目录的 POSIX 路径**，所以同一份清单既能校验源码目录，
   也能校验被拷到别处的部署副本（如 site-console 的 `runtime\\` 与现场 `scripts\\`）。

命令行用法（在任意目录执行，路径按工具名解析）：

    python toolver/toolver.py show  plc-simulator
    python toolver/toolver.py bump  plc-simulator      # 日期式版本号 +1
    python toolver/toolver.py stamp --all              # 重建 build-info.json
    python toolver/toolver.py verify plc-simulator
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import socket
import sys
from datetime import datetime, timedelta
from pathlib import Path

SCHEMA_VERSION = 1
VERSION_FILE = "version.json"
BUILD_INFO_FILE = "build-info.json"

# 任何工具都不该进清单的东西：字节码缓存、日志、会话快照、IDE 目录。
SKIP_DIR_PARTS = {
    "__pycache__", ".git", ".idea", ".vs", ".vscode",
    "_logs", "logs", "state", "tmp", "temp",
}
SKIP_SUFFIXES = (".pyc", ".pyo", ".log", ".tmp", ".bak", ".swp")
SKIP_NAMES = {
    BUILD_INFO_FILE, VERSION_FILE + ".bak", "last_session.json",
    "result.csv", "thumbs.db", ".ds_store", "desktop.ini",
}

TOOLS_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- 版本元数据

def version_path(tool_dir: Path) -> Path:
    return Path(tool_dir) / VERSION_FILE


def load_version(tool_dir: Path) -> dict:
    """读 version.json；缺失或损坏时返回最小可用结构，不抛异常。

    工具可能被单独拷走（只剩程序目录、没有 version.json），此时宁可显示 dev，
    也不要因为读不到文件而起不来。
    """
    path = version_path(tool_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"schemaVersion": SCHEMA_VERSION, "product": Path(tool_dir).name,
                "version": "dev", "packageRoot": "."}
    data.setdefault("schemaVersion", SCHEMA_VERSION)
    data.setdefault("product", Path(tool_dir).name)
    data.setdefault("version", "dev")
    data.setdefault("packageRoot", ".")
    return data


def save_version(tool_dir: Path, data: dict) -> Path:
    path = version_path(tool_dir)
    ordered = {key: data[key] for key in
               ("schemaVersion", "product", "displayName", "version",
                "packageRoot", "include", "exclude", "notes")
               if key in data}
    for key, value in data.items():
        ordered.setdefault(key, value)
    path.write_text(json.dumps(ordered, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return path


def package_root(tool_dir: Path, data: dict | None = None) -> Path:
    """产物根目录（清单与 build-info.json 的落点）。"""
    info = data if data is not None else load_version(tool_dir)
    rel = info.get("packageRoot") or "."
    return (Path(tool_dir) / rel).resolve()


# ---------------------------------------------------------------- 文件清单

def _rel_posix(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _is_included(rel: str, include: list[str]) -> bool:
    """include 为空 / '.' / '*' 表示整棵树；否则按前缀段匹配（文件或目录）。

    version.json 是必带的元数据，无论 include 怎么写都要进清单——否则包里有版本
    文件却不受指纹保护，改了版本号指纹还不变。
    """
    if rel == VERSION_FILE:
        return True
    if not include:
        return True
    for item in include:
        item = str(item).strip().replace("\\", "/")
        if item in ("", ".", "*", "**"):
            return True
        if rel == item or rel.startswith(item + "/"):
            return True
    return False


def _is_excluded(rel: str, exclude: list[str]) -> bool:
    parts = rel.split("/")
    if any(part in SKIP_DIR_PARTS for part in parts):
        return True
    name = parts[-1]
    if name.lower() in SKIP_NAMES:
        return True
    if name.lower().endswith(SKIP_SUFFIXES):
        return True
    for pattern in exclude:
        pattern = str(pattern).strip().replace("\\", "/")
        if not pattern:
            continue
        if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(name, pattern):
            return True
    return False


def iter_files(root: Path, include: list[str] | None = None,
               exclude: list[str] | None = None) -> list[Path]:
    root = Path(root).resolve()
    include = list(include or [])
    exclude = list(exclude or [])
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dir_names = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIR_PARTS)
        for name in sorted(filenames):
            path = dir_names / name
            rel = _rel_posix(path, root)
            if not _is_included(rel, include):
                continue
            if _is_excluded(rel, exclude):
                continue
            if path.is_symlink() or not path.is_file():
                continue
            found.append(path)
    return found


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _tree_hash(entries: list[dict]) -> str:
    digest = hashlib.sha256()
    for entry in entries:
        digest.update(f"{entry['path']}\x00{entry['sha256']}\n".encode("utf-8"))
    return digest.hexdigest()


# ---------------------------------------------------------------- 构建清单

def build_info(root: Path, tool_dir: Path | None = None,
               data: dict | None = None) -> dict:
    """扫描 root 生成 build-info 结构（不落盘）。"""
    root = Path(root).resolve()
    tool_dir = Path(tool_dir).resolve() if tool_dir else root
    info = data if data is not None else load_version(tool_dir)
    include = info.get("include") or []
    exclude = info.get("exclude") or []

    files = iter_files(root, include, exclude)
    entries = []
    total = 0
    for path in files:
        size = path.stat().st_size
        total += size
        entries.append({
            "path": _rel_posix(path, root),
            "size": size,
            "sha256": file_sha256(path),
        })
    entries.sort(key=lambda item: item["path"])

    return {
        "schemaVersion": SCHEMA_VERSION,
        "product": info.get("product") or tool_dir.name,
        "displayName": info.get("displayName") or info.get("product") or tool_dir.name,
        "version": info.get("version") or "dev",
        "builtAt": datetime.now().astimezone().isoformat(timespec="seconds"),
        "builtBy": os.environ.get("USERNAME") or os.environ.get("USER") or "",
        "host": socket.gethostname(),
        "source": str(tool_dir),
        "fileCount": len(entries),
        "totalBytes": total,
        "treeHash": _tree_hash(entries),
        "files": entries,
    }


def _version_marker_warning(root: Path, info: dict) -> str:
    """单文件工具（如 index.html）只能把版本写死在页面里，盖章时校验一次。

    version.json 里声明 `"assertVersionIn": "index.html"`，页面须带
    `data-app-version="<version>"`。不一致说明 bump 后忘了同步页面。
    """
    rel = info.get("assertVersionIn")
    if not rel:
        return ""
    path = Path(root) / rel
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return f"版本标记检查跳过：{rel} 读不到"
    if f'data-app-version="{info.get("version")}"' in text:
        return ""
    return (f"{rel} 里的 data-app-version 与 version.json 不一致："
            f"页面显示的不是 {info.get('version')}")


def write_build_info(root: Path, tool_dir: Path | None = None,
                     data: dict | None = None) -> dict:
    """生成 <root>/build-info.json，并返回写入的结构。

    先把 version.json 同步到产物根目录（Python 工具的开发目录与产物目录分离，
    不拷过去的话现场读不到版本），再做哈希，保证清单里含 version.json 本身。
    """
    root = Path(root).resolve()
    tool_dir = Path(tool_dir).resolve() if tool_dir else root
    info = data if data is not None else load_version(tool_dir)

    src_version = version_path(tool_dir)
    dst_version = root / VERSION_FILE
    if src_version.exists() and src_version.resolve() != dst_version.resolve():
        root.mkdir(parents=True, exist_ok=True)
        dst_version.write_text(src_version.read_text(encoding="utf-8"),
                               encoding="utf-8")

    payload = build_info(root, tool_dir, info)
    warning = _version_marker_warning(root, info)
    if warning:
        payload["warnings"] = [warning]
    (root / BUILD_INFO_FILE).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def read_build_info(root: Path) -> dict | None:
    path = Path(root) / BUILD_INFO_FILE
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


# ---------------------------------------------------------------- 校验与比对

def verify(root: Path, info: dict | None = None) -> dict:
    """目录内容 vs 自身 build-info.json。返回差异结构。

    info 传入工具的 version.json 结构，扫描时套用同一份 include/exclude，
    否则工具自定义排除的目录会被误报成「多余文件」。
    """
    root = Path(root).resolve()
    manifest = read_build_info(root)
    if manifest is None:
        return {"ok": False, "reason": "missing-manifest", "changed": [],
                "missing": [], "extra": []}

    expected = {item["path"]: item for item in manifest.get("files", [])}

    include = (info or {}).get("include") or []
    exclude = (info or {}).get("exclude") or []
    actual = {_rel_posix(path, root): path
              for path in iter_files(root, include, exclude)}

    changed, missing = [], []
    for rel, item in sorted(expected.items()):
        path = actual.get(rel)
        if path is None:
            missing.append(rel)
        elif file_sha256(path) != item["sha256"]:
            changed.append(rel)
    extra = sorted(set(actual) - set(expected))
    ok = not changed and not missing and not extra
    return {"ok": ok, "reason": "" if ok else "differs", "changed": changed,
            "missing": missing, "extra": extra}


def compare(target: Path, reference: Path) -> dict:
    """目标目录 vs 参考包清单。目标没有清单也能比（按参考清单逐个哈希）。"""
    target = Path(target).resolve()
    reference = Path(reference).resolve()
    ref_manifest = read_build_info(reference)
    if ref_manifest is None:
        return {"ok": False, "reason": "missing-reference", "changed": [],
                "missing": [], "extra": []}
    tgt_manifest = read_build_info(target)

    fast = bool(tgt_manifest) and \
        tgt_manifest.get("treeHash") == ref_manifest.get("treeHash")
    if fast:
        return {"ok": True, "reason": "same-tree", "changed": [], "missing": [],
                "extra": [], "reference": ref_manifest, "target": tgt_manifest}

    changed, missing = [], []
    for item in ref_manifest.get("files", []):
        path = target / item["path"]
        if not path.is_file():
            missing.append(item["path"])
        elif file_sha256(path) != item["sha256"]:
            changed.append(item["path"])
    extra = []
    if tgt_manifest:
        ref_paths = {item["path"] for item in ref_manifest.get("files", [])}
        extra = sorted({item["path"] for item in tgt_manifest.get("files", [])}
                       - ref_paths)
    ok = not changed and not missing and not extra
    return {"ok": ok, "reason": "same-files" if ok else "differs",
            "changed": changed, "missing": missing, "extra": extra,
            "reference": ref_manifest, "target": tgt_manifest}


# ---------------------------------------------------------------- 命令

def _tool_dir(name: str) -> Path:
    candidate = Path(name)
    if candidate.is_dir():
        return candidate.resolve()
    resolved = TOOLS_ROOT / name
    if not resolved.is_dir():
        raise SystemExit(f"找不到工具目录: {name}")
    return resolved


def _label(info: dict | None) -> str:
    if not info:
        return "（无 build-info.json）"
    return "v{0} · {1} · {2} 文件 · {3}".format(
        info.get("version", "?"),
        _fmt_time(info.get("builtAt", "")),
        info.get("fileCount", 0),
        (info.get("treeHash") or "")[:12])


def _fmt_time(value: str) -> str:
    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return value or "-"


def _stamp_tool(tool_dir: Path) -> dict:
    data = load_version(tool_dir)
    root = package_root(tool_dir, data)
    if not root.is_dir():
        raise SystemExit(f"产物目录不存在: {root}（先打包，再盖章）")
    return write_build_info(root, tool_dir, data)


def cmd_show(args) -> int:
    for name in args.tool:
        tool_dir = _tool_dir(name)
        data = load_version(tool_dir)
        root = package_root(tool_dir, data)
        print(f"{data.get('product')}  源码 v{data.get('version')}")
        print(f"  产物根目录 : {root}")
        print(f"  产物清单   : {_label(read_build_info(root))}")
        if args.detail:
            print(f"  入口文件   : {VERSION_FILE} ({version_path(tool_dir)})")
    return 0


def cmd_bump(args) -> int:
    for name in args.tool:
        tool_dir = _tool_dir(name)
        data = load_version(tool_dir)
        old = str(data.get("version") or "")
        stamp = datetime.now().strftime("%Y.%m.%d")
        if args.version:
            new = args.version
        elif old.startswith(stamp + "."):
            try:
                tail = int(old.rsplit(".", 1)[1]) + 1
            except Exception:
                tail = 1
            new = f"{stamp}.{tail}"
        else:
            new = f"{stamp}.1"
        data["version"] = new
        save_version(tool_dir, data)
        print(f"{data.get('product')}: {old or '-'} -> {new}")
    print("下一步：重新打包/同步（会重写 build-info.json）")
    return 0


def cmd_stamp(args) -> int:
    names = args.tool or ([path.name for path in sorted(TOOLS_ROOT.iterdir())
                           if (path / VERSION_FILE).exists()] if args.all else [])
    if not names:
        raise SystemExit("需要工具名或 --all")
    for name in names:
        info = _stamp_tool(_tool_dir(name))
        print(f"{info['product']:<20} {_label(info)}")
        for warning in info.get("warnings", []):
            print(f"  ! {warning}")
    return 0


def cmd_verify(args) -> int:
    tool_dir = _tool_dir(args.tool)
    data = load_version(tool_dir)
    result = verify(package_root(tool_dir, data), data)
    if result["ok"]:
        print(f"{tool_dir.name}: 一致")
        return 0
    if result["reason"] == "missing-manifest":
        print(f"{tool_dir.name}: 产物目录没有 build-info.json，先 stamp")
        return 2
    print(f"{tool_dir.name}: 差异 改 {len(result['changed'])} / 缺 "
          f"{len(result['missing'])} / 多 {len(result['extra'])}")
    for label, items in (("改", result["changed"]), ("缺", result["missing"]),
                         ("多", result["extra"])):
        for rel in items[:args.max_files]:
            print(f"  {label} {rel}")
        if len(items) > args.max_files:
            print(f"  {label} …… 另有 {len(items) - args.max_files} 项")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="toolver", description="tools 目录统一的版本标识与构建清单工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p_show = sub.add_parser("show", help="显示版本与产物清单摘要")
    p_show.add_argument("tool", nargs="+")
    p_show.add_argument("--detail", action="store_true")
    p_show.set_defaults(func=cmd_show)

    p_bump = sub.add_parser("bump", help="递增日期式版本号（YYYY.MM.DD.N）")
    p_bump.add_argument("tool", nargs="+")
    p_bump.add_argument("--version", help="直接指定版本号")
    p_bump.set_defaults(func=cmd_bump)

    p_stamp = sub.add_parser("stamp", help="生成产物目录的 build-info.json")
    p_stamp.add_argument("tool", nargs="*")
    p_stamp.add_argument("--all", action="store_true")
    p_stamp.set_defaults(func=cmd_stamp)

    p_verify = sub.add_parser("verify", help="产物目录与自身清单比对")
    p_verify.add_argument("tool")
    p_verify.add_argument("--max-files", type=int, default=20)
    p_verify.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
