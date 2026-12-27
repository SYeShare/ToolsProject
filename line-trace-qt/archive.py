"""VisionFlowMaster 数据选择文件适配。此模块所有归档文件访问均为只读。"""
from __future__ import annotations

from collections import defaultdict
import csv
from datetime import date, datetime
import json
import os
from pathlib import Path, PureWindowsPath
import re
import time

from database import commit_records, connection
from domain import Health, Source

PATTERN = re.compile(r"数据选择_(.+)_(\d{4}-\d{2}-\d{2})(?:_(?:白班|夜班))?(?:_\d+)?\.csv", re.I)
BASE = ["周期ID", "检测时间", "最终判定"]
LIMIT = 4 * 1024 * 1024
csv.field_size_limit(LIMIT)


class Unfinished(Exception):
    pass


def catalog(src, since, stop=None):
    groups = defaultdict(list)
    with os.scandir(Path(src.folder) / "CSV") as files:
        for file in files:
            if stop is not None and stop.is_set():
                break
            match = PATTERN.fullmatch(file.name)
            if not match or match[2] < since or not file.is_file(follow_symlinks=False):
                continue
            stamp = file.stat(follow_symlinks=False)
            groups[match[1]].append((match[2], file.name, stamp.st_size, stamp.st_mtime_ns))
    for group in groups.values():
        group.sort(key=lambda f: (f[0], f[3], f[1]), reverse=True)
    return groups


def read_line(handle):
    line = handle.readline(LIMIT + 1)
    if len(line) > LIMIT:
        raise ValueError("单条记录过大，请检查文件格式")
    if not line.endswith(b"\n"):
        raise Unfinished()
    return line.decode("utf-8-sig")


def header(handle):
    line = read_line(handle)
    if line.startswith("检测总数,"):
        line = read_line(handle)
    names = next(csv.reader([line], strict=True))
    if names[:3] != BASE or len(names) < 4:
        raise ValueError("未找到数据选择 CSV 的固定表头和自选列")
    return names


def discover(src, since, groups=None, stop=None):
    """从最近的表头返回可选字段，不传输图片或检测值。"""
    found, errors = {}, []
    if groups is None:
        groups = catalog(src, since, stop)
    for flow, files in groups.items():
        if stop is not None and stop.is_set():
            break
        try:
            with (Path(src.folder) / "CSV" / files[0][1]).open("rb") as handle:
                found[flow] = header(handle)[3:]
        except (OSError, ValueError, csv.Error, Unfinished) as exc:
            errors.append(f"{files[0][1]} · {str(exc) or '文件尚未写完'}")
    return found, errors


def barcode_index(names, column):
    matches = [i for i, name in enumerate(names) if i >= 3 and name == column]
    if len(matches) != 1:
        raise ValueError(f"条码列「{column}」缺少或重名，请核对字段绑定")
    return matches[0]


def decode_row(row, names, index):
    if len(row) != len(names):
        raise ValueError("列数与表头不一致")
    cycle, timestamp, verdict = [x.strip() for x in row[:3]]
    code = row[index].strip()
    if not cycle or not code or code.upper() == "NO_CODE":
        raise ValueError("周期 ID 或条码为空")
    if verdict not in ("OK", "NG", "NA"):
        raise ValueError("判定不在 OK、NG、NA 范围")
    # Qt::ISODateWithMs 有时含偏移，有时是产线本地时间。
    at = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp()
    fields = json.dumps(list(zip(names[3:], row[3:])), ensure_ascii=False)
    return cycle, code, at, verdict, fields


def anchor(handle, start, pos):
    amount = min(96, pos - start)
    handle.seek(pos - amount)
    return handle.read(amount)


def read_chunk(handle, filename, size, stamp, column, previous, stop):
    names = header(handle)
    start = handle.tell()
    schema = json.dumps(names, ensure_ascii=False)
    pos, issue = start, ""
    # 首行统计区会反复原位更新，定位指纹只比较已经读完的明细末尾。
    if (previous and previous["header"] == schema
            and start < previous["offset"] <= size
            and size >= previous["size"]
            and not (size == previous["size"] and stamp != previous["stamp"])
            and anchor(handle, start, previous["offset"]) == previous["anchor"]):
        pos, issue = previous["offset"], previous["issue"]
    handle.seek(pos)
    index = barcode_index(names, column)
    batch = []
    problem = ""
    end = min(size, pos + 1024 * 1024)

    def lines():
        while True:
            if handle.tell() - pos > LIMIT:
                raise ValueError("多行字段超过读取限制")
            if handle.tell() >= size:
                raise Unfinished()
            line = read_line(handle)
            if handle.tell() > size:
                raise Unfinished()
            yield line

    rows = csv.reader(lines(), strict=True)
    while pos < end and len(batch) < 1000 and not stop.is_set():
        try:
            row = next(rows)
        except Unfinished:
            problem = "等待完整记录"
            break
        try:
            batch.append(decode_row(row, names, index))
        except (ValueError, OverflowError, OSError) as exc:
            issue = f"{filename} 字节 {pos} · {exc}"
        pos = handle.tell()
    if pos < size and not problem:
        problem = "正在补采"
    marker = anchor(handle, start, pos)
    return batch, (pos, stamp, size, schema, marker, issue), problem or issue


def scan_flow(con, source, binding, files, stop, started):
    key = binding.key(source)
    if not files:
        return Health(started, "范围内无匹配文件，请检查起始日和流程名称")
    stored = {row["filename"]: row for row in con.execute(
        "SELECT * FROM cursor_state WHERE stream=?", (key,))}
    added = 0
    issues = []
    remaining = 3000
    for _, filename, size, stamp in files:
        if stop.is_set():
            raise InterruptedError()
        previous = stored.get(filename)
        if (previous and previous["size"] == previous["offset"] == size
                and previous["stamp"] == stamp):
            if previous["issue"]:
                issues.append(previous["issue"])
            continue
        if remaining <= 0:
            issues.append("正在补采")
            break
        try:
            with (Path(source.folder) / "CSV" / filename).open("rb") as handle:
                batch, cursor, warning = read_chunk(
                    handle, filename, size, stamp, binding.barcode, previous, stop)
            accepted, conflict = commit_records(con, key, filename, batch, cursor, stop)
            added += accepted
            if conflict:
                issues.append(conflict)
            remaining -= len(batch)
            if warning:
                issues.append(warning)
        except Unfinished:
            issues.append(f"{filename} · 等待完整表头")
        except (OSError, ValueError, csv.Error) as exc:
            issues.append(f"{filename} · {exc}")
    if not issues and (date.today() - date.fromisoformat(files[0][0])).days not in (0, 1):
        issues.append("只有非当日及前一日文件，请核对日期。超时推断已暂停")
    return Health(started, " / ".join(issues[:2]), added, files[0][1])


def poll(db, source, bindings, since, stop):
    start = time.time()
    groups = catalog(source, since)
    status = {}
    with connection(db) as con:
        for b in bindings:
            if stop.is_set():
                raise InterruptedError()
            try:
                status[b.key(source)] = scan_flow(con, source, b, groups.get(b.flow), stop, start)
            except InterruptedError:
                raise
            except Exception as exc:
                # 单个流程数据异常不阻断同一台机器的其他流程。
                status[b.key(source)] = Health(start, f"{type(exc).__name__} · {exc}")
    return status


def image_field(label, value):
    return bool(value.strip()) and any(
        word in label for word in ("原图路径", "结果图路径", "渲染图路径", "效果图路径"))


def image_file(source: Source, value: str) -> Path:
    """不访问 CSV 指定的盘符或服务器，仅在已配置工程的 Images 子树内查找。"""
    raw = value.strip()
    parts = PureWindowsPath(raw).parts
    indexes = [i for i, part in enumerate(parts) if part.casefold() == "images"]
    if not indexes or ".." in parts:
        raise ValueError("图片路径不在 Images 归档内")
    rest = parts[indexes[-1] + 1:]
    if not rest or any(":" in p or p.rstrip(" .") != p or
                       PureWindowsPath(p).is_reserved() for p in rest):
        raise ValueError("图片名称无效")
    folder = Path(source.folder).resolve(strict=True)
    images = (folder / "Images").resolve(strict=True)
    if not images.is_relative_to(folder) or images == folder:
        raise ValueError("图片目录越界")
    target = images.joinpath(*rest).resolve(strict=True)
    if not target.is_relative_to(images) or not target.is_file():
        raise ValueError("图片越界或不存在")
    if target.suffix.lower() not in {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}:
        raise ValueError("不支持的图片格式")
    return target
