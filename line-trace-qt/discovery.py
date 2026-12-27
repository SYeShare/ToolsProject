"""产线配置辅助。只读取用户选定的更新工具配置、共享目录和数据选择表头。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import ntpath
import os
from pathlib import Path
import re
import stat
import subprocess

from archive import catalog, discover
from domain import Binding, Source, Station, new_id, project_root


@dataclass(frozen=True)
class Location:
    name: str
    folder: str
    host: str = ""
    enabled: bool = True


@dataclass(frozen=True)
class Project:
    source: Source
    columns: dict[str, list[str]]
    files: int
    modified: str
    images: bool
    issues: list[str]


def path_key(path):
    return ntpath.normcase(ntpath.normpath(path)).rstrip("\\")


def barcode_choice(names):
    candidates = [i for i, name in enumerate(names)
                  if name.rsplit(".", 1)[-1].lower() in
                  ("工位条码", "条码", "codeinfo", "barcode", "产品条码", "工件条码",
                   "捕获/写入时为本槽条码")]
    return candidates[0] if len(candidates) == 1 else -1


def valid_host(host):
    return bool(re.fullmatch(r"[\w-]+(?:\.[\w-]+)*", host))


def remote_path(host, target, share):
    """与 lan-updater-qt 的 effective_share、build_unc 保持一致。"""
    target = target.strip().replace("/", "\\")
    share = share.strip()
    if not valid_host(host) or target.startswith("\\\\"):
        raise ValueError("请手动指定共享路径")
    drive = re.match(r"^([a-zA-Z]):\\?(.*)$", target)
    if drive:
        if not share or re.fullmatch(r"[A-Za-z]\$", share):
            share = drive[1].upper() + "$"
        target = drive[2]
    if not target.strip() and not share:
        return ""
    share = share or "C$"
    if (re.search(r'[\\/:*?"<>|]', share) or share in (".", "..")
            or re.search(r'[:*?"<>|]', target) or ".." in target.split("\\")):
        raise ValueError("共享名或目标目录无效")
    return ntpath.normpath(f"\\\\{host}\\{share}\\" + target.strip("\\"))


def read_updater(folder):
    """只返回可供用户核对的搜索位置，不透传配置字典或身份信息。"""
    folder = Path(folder)
    if not (folder / "devices.json").is_file():
        folder = folder / "data"
    warnings = []

    def read(name, kind):
        try:
            with (folder / name).open("r", encoding="utf-8-sig") as handle:
                obj = json.load(handle)
            if isinstance(obj, kind):
                return obj
            raise ValueError()
        except FileNotFoundError:
            if kind is list:
                raise ValueError("未找到 devices.json，请选择更新工具目录或其 data 目录") from None
        except (OSError, ValueError):
            if kind is list:
                raise ValueError("无法读取 devices.json，请检查文件格式和权限") from None
            warnings.append(name + " 无法读取，已忽略")
        return {}

    def field(obj, name):
        value = obj.get(name)
        return value.strip() if isinstance(value, str) else ""

    devices = read("devices.json", list)
    config = read("config.json", dict)
    session = read("session.json", dict)
    local = field(session, "source_dir") or field(config, "source_dir")
    items = []
    if local:
        name = "下发源" if local.replace("/", "\\").startswith("\\\\") else "主控机"
        items.append(Location(name, local))
    for index, device in enumerate(devices, 1):
        host = field(device, "ip") if isinstance(device, dict) else ""
        if not valid_host(host):
            warnings.append(f"第 {index} 台地址无效，已跳过")
            continue
        target = field(device, "target_root") or field(config, "default_target")
        try:
            path = remote_path(host, target, field(device, "smb_share"))
        except ValueError:
            path = ""
        if not path:
            warnings.append(f"{host} 请另选共享目录")
        items.append(Location(field(device, "name") or host, path, host,
                              device.get("enabled") is not False))
    return items, warnings


def network_hosts():
    """只列 Windows 网络中可见的电脑，未选择前不访问其目录。"""
    if os.name != "nt":
        raise ValueError("请手动添加共享目录")
    net = Path(os.environ["SystemRoot"]) / "System32" / "net.exe"
    try:
        result = subprocess.run([str(net), "view"], capture_output=True, timeout=8,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("无法取得 Windows 网络列表，请直接填写共享路径") from None
    hosts = set()
    if result.returncode == 0:
        for line in result.stdout.decode("oem", errors="replace").splitlines():
            if line.strip().startswith("\\\\"):
                host = line.split()[0][2:]
                if valid_host(host):
                    hosts.add(host)
    if not hosts:
        raise ValueError("Windows 未列出电脑，请导入更新工具配置或手动填写共享路径")
    return sorted(hosts)


def checked_root(item):
    raw = item.folder.strip().strip('"')
    if not raw or not os.path.isabs(raw):
        raise ValueError("请填写绝对路径或完整共享路径")
    if os.name == "nt" or item.host:
        drive, tail = ntpath.splitdrive(raw.replace("/", "\\"))
        if item.host and not drive.lower().startswith("\\\\" + item.host.lower() + "\\"):
            raise ValueError("请选择该电脑的共享目录，不能填远端盘符路径")
        if drive.startswith("\\\\"):
            if not re.fullmatch(r"\\\\[\w.-]+\\[^\\/:*?\"<>|]+", drive) or drive.startswith("\\\\.\\"):
                raise ValueError("请指定共享名，例如 " + r"\\工控机1\检测结果")
        elif not re.fullmatch("[a-zA-Z]:", drive) or not tail.startswith("\\"):
            raise ValueError("请使用本地绝对路径或共享路径")
        if ".." in tail.split("\\"):
            raise ValueError("请使用完整目录，不要包含上级目录符号")
    return Path(project_root(raw))


def check_connection(item):
    with os.scandir(checked_root(item)) as entries:
        next(entries, None)
    return "位置可列出，尚未核对 CSV"


def _directory(entry):
    if not entry.is_dir(follow_symlinks=False):
        return False
    if os.name == "nt":
        attrs = entry.stat(follow_symlinks=False).st_file_attributes
        if attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return False
    return True


def find_projects(item, since, stop):
    """从指定位置及其 ResultSave 中检查直属工程，禁止递归遍历。"""
    root = checked_root(item)
    projects, warnings = [], []

    def inspect(folder, allow_children=False):
        children = []
        csv_dir = images = False
        default = None
        truncated = False
        with os.scandir(folder) as entries:
            for entry in entries:
                if stop.is_set():
                    return
                key = entry.name.casefold()
                if not allow_children and key not in ("csv", "images"):
                    continue
                if not _directory(entry):
                    continue
                if key == "csv":
                    csv_dir = True
                elif key == "images":
                    images = True
                elif key == "resultsave" and folder == root:
                    default = Path(entry.path)
                elif len(children) < 256:
                    children.append(Path(entry.path))
                else:
                    truncated = True
        if csv_dir:
            src = Source(new_id(), f"{item.name} · {folder.name}" if folder.name else item.name,
                         str(folder))
            groups = catalog(src, since, stop)
            columns, errors = discover(src, since, groups, stop)
            stamp = max((f[3] for group in groups.values() for f in group), default=None)
            modified = datetime.fromtimestamp(stamp / 1e9).strftime("%Y-%m-%d %H:%M") if stamp else "—"
            if not groups:
                errors.append(f"从 {since} 起无数据选择文件，请核对起始日")
            projects.append(Project(src, columns, sum(map(len, groups.values())), modified,
                                    images, errors))
        if not allow_children:
            return
        if default:
            visit(default, True)
        if not csv_dir:
            if truncated:
                warnings.append(f"{folder} 仅查看前 256 个子目录，请缩小搜索范围")
            for child in children:
                if stop.is_set():
                    break
                visit(child, False)

    def visit(folder, allow_children):
        if not stop.is_set():
            try:
                inspect(folder, allow_children)
            except OSError as exc:
                warnings.append(f"{folder.name} · {exc}")

    if root == root.parent and (not root.drive.startswith("\\\\")
                                or re.search(r"\\[a-zA-Z]\$$", root.drive)):
        raise ValueError("请指定应用或结果目录，不搜索整盘")
    if not stop.is_set():
        inspect(root, True)
    return projects, warnings


def plan_import(sources, stations, selected):
    """仅生成增量，重复导入不改变已有源 ID、停用状态、顺序或绑定。"""
    by_path = {path_key(s.folder): s for s in sources}
    used = {(b.source, b.flow) for station in stations for b in station.bindings}
    source_names = {s.name for s in sources}
    station_names = {s.name for s in stations}
    added, stages = [], []

    def unique(name, names):
        value = name
        suffix = 2
        while value in names:
            value = f"{name} ({suffix})"
            suffix += 1
        names.add(value)
        return value

    for project, bindings in selected:
        candidate = project.source
        key = path_key(candidate.folder)
        if key not in by_path:
            src = Source(candidate.id, unique(candidate.name, source_names), candidate.folder)
            added.append(src)
            by_path[key] = src
        source = by_path[key]
        for flow, column in bindings:
            if (source.id, flow) in used:
                continue
            if not column.strip() or project.columns.get(flow, []).count(column) != 1:
                raise ValueError(f"{source.name} / {flow} 请选择唯一的条码列")
            used.add((source.id, flow))
            name = flow if flow not in station_names else f"{source.name} · {flow}"
            stages.append(Station(new_id(), unique(name, station_names),
                                  [Binding(source.id, flow, column)]))
    return added, stages
