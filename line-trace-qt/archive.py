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
    if not cycle:
        raise ValueError("周期 ID 为空")
    if not code or code.upper() == "NO_CODE":
        code = ""  # 保留原样字段，但不构造工件条码。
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
    # 固定表头前可能还有一行统计区。csv.reader.line_num 可正确计算跨行字段。
    handle.seek(0)
    line_no = 1 if len(handle.readline(start)) == start else 2
    pos, issue = start, ""
    rejected, latest = 0, None
    # 首行统计区会反复原位更新，定位指纹只比较已经读完的明细末尾。
    if (previous and previous["line_no"] is not None and previous["header"] == schema
            and start < previous["offset"] <= size
            and size >= previous["size"]
            and not (size == previous["size"] and stamp != previous["stamp"])
            and anchor(handle, start, previous["offset"]) == previous["anchor"]):
        pos, issue = previous["offset"], previous["issue"]
        line_no = previous["line_no"]
        rejected, latest = previous["rejected"] or 0, previous["latest"]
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
    completed = 0
    while pos < end and len(batch) < 1000 and not stop.is_set():
        first_line = line_no + rows.line_num + 1
        try:
            row = next(rows)
        except Unfinished:
            problem = "等待完整记录"
            break
        try:
            record = decode_row(row, names, index)
            batch.append((*record, first_line))
            if not record[1]:
                rejected += 1
                issue = f"{filename} 第 {first_line} 行 · 条码为空或 NO_CODE，已保留无条码明细"
            at = record[2]
        except (ValueError, OverflowError, OSError) as exc:
            rejected += 1
            issue = f"{filename} 字节 {pos} · {exc}"
            # 无法关联条码的行也可能具有更晚的有效检测时间。
            try:
                at = datetime.fromisoformat(row[1].strip().replace("Z", "+00:00")).timestamp()
            except (IndexError, ValueError, OverflowError, OSError):
                at = None
        if at is not None and (latest is None or at > latest):
            latest = at
        pos = handle.tell()
        completed = rows.line_num
    if pos < size and not problem:
        problem = "正在补采"
    marker = anchor(handle, start, pos)
    return batch, (pos, stamp, size, schema, marker, issue), problem, rejected, latest, line_no + completed


def scan_flow(con, source, binding, files, stop, started):
    key = binding.key(source)
    if not files:
        return Health(started, "范围内无匹配文件，请检查起始日和流程名称", kind="无文件")
    stored = {row["filename"]: row for row in con.execute(
        """SELECT c.*,d.rejected,d.latest,m.line_no FROM cursor_state c
           LEFT JOIN file_diagnostics d USING(stream,filename,offset,stamp)
           LEFT JOIN scan_meta m USING(stream,filename,offset,stamp)
           WHERE c.stream=?""", (key,))}
    added = 0
    failures, warnings = [], []
    pending = ""
    changed = False
    remaining = 3000
    for _, filename, size, stamp in files:
        if stop.is_set():
            raise InterruptedError()
        previous = stored.get(filename)
        # 旧版只记最后一条异常，首次升级重读有异常的文件，已入库周期仍按 ID 去重。
        if previous and previous["issue"] and (previous["rejected"] is None or previous["line_no"] is None):
            previous = None
        if (previous and previous["size"] == previous["offset"] == size
                and previous["stamp"] == stamp):
            if previous["issue"]:
                warnings.append(previous["issue"])
            continue
        if remaining <= 0:
            pending = "正在补采"
            break
        try:
            with (Path(source.folder) / "CSV" / filename).open("rb") as handle:
                batch, cursor, problem, rejected, latest, line_no = read_chunk(
                    handle, filename, size, stamp, binding.barcode, previous, stop)
            accepted, conflict = commit_records(con, key, filename, batch, cursor, stop,
                                                rejected, latest, line_no)
            added += accepted
            changed |= not previous or previous["offset"] != cursor[0] or previous["stamp"] != stamp
            if conflict or cursor[-1]:
                warnings.append(conflict or cursor[-1])
            remaining -= len(batch)
            if problem:
                pending = problem
        except InterruptedError:
            raise
        except Unfinished:
            pending = f"{filename} · 等待完整表头"
        except (OSError, ValueError, csv.Error) as exc:
            kind = "列异常" if "条码列" in str(exc) else "读取失败"
            failures.append((kind, f"{filename} · {exc}"))
    if failures:
        kind, note = failures[0]
    elif pending:
        kind = "补采中" if pending == "正在补采" else "等待写入"
        note = pending
    else:
        if (date.today() - date.fromisoformat(files[0][0])).days not in (0, 1):
            warnings.append("仅有历史或未来日期文件，请核对系统日期")
        kind = "警告" if warnings else ""
        note = " / ".join(warnings[:2])
    return Health(started, note, added, files[0][1], kind, changed)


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
                status[b.key(source)] = Health(start, f"{type(exc).__name__} · {exc}", kind="读取失败")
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
