"""五台模拟机，每台两个流程，归档全放在调用方的临时目录内。"""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta
from io import StringIO
from pathlib import Path, PureWindowsPath
import struct
import zlib

from domain import Binding, Settings, Source, Station, pair

NAMES = ("盖板", "壳底焊前", "壳底焊后", "封口", "终检")
COLUMNS = ["周期ID", "检测时间", "最终判定", "工位会话.条码", "测量.宽度",
           "判定.描述", "相机.原图路径", "判定.结果图路径"]
DAY = date.today() - timedelta(days=1)


def png_fixture(rendered):
    # 两种可识别的 PNG 测试信号，供预览核对相机图、结果图没有串列。
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    bar = b"\x31\xbb\xa1" if rendered else b"\x99\x99\x99"
    edge = b"\x15\x24\x36"
    mid = b"\0" + edge * 48 + bar * 224 + edge * 48
    blank = b"\0" + edge * 320
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 320, 180, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(blank * 42 + mid * 96 + blank * 42)) + chunk(b"IEND", b""))


IMAGES = (png_fixture(False), png_fixture(True))


def encode(records):
    stream = StringIO(newline="")
    csv.writer(stream, lineterminator="\r\n").writerows(records)
    return stream.getvalue().encode("utf-8")


def rollup(records):
    results = [r[2] for r in records]
    ok, ng, na = (results.count(v) for v in ("OK", "NG", "NA"))
    ratio = f"{100 * ok / (ok + ng):.2f}%" if ok + ng else "--"
    return (f"检测总数,{len(records)},OK数,{ok},NG数,{ng},NA数,{na},良率,{ratio}"
            .encode("utf-8").ljust(160, b" "))


def included(part, flow):
    if part < 170:
        return True
    if part < 180:
        return flow < 2
    if part < 188:
        return flow not in (2, 3)
    if part < 194:
        return flow == 0
    return flow < 8


def code(part):
    return f"000072{part:04d}"


def sample(root, part, flow):
    # 前两份为白班，第三份横跨午夜，按夜班起始日分文件。
    if part < 140:
        stamp = datetime.combine(DAY, datetime.min.time()).replace(hour=9) + timedelta(seconds=part * 5 + flow)
    else:
        stamp = datetime.combine(DAY, datetime.min.time()).replace(hour=23, minute=50)
        stamp += timedelta(seconds=(part - 140) * 12 + flow)
    stamp += timedelta(milliseconds=125)
    verdict = ("NG" if (140 <= part < 160 and flow == 2) or (170 <= part < 180 and flow == 0)
               else "NA" if 160 <= part < 170 and flow == 9 else "OK")
    cycle = f"run-{part:04}-{flow:02}"
    folder = Path("Images") / stamp.date().isoformat() / f"流程_{flow:032x}" / verdict
    (root / folder).mkdir(parents=True, exist_ok=True)
    paths = []
    for k in (0, 1):
        rel = folder / f"{code(part)}_{cycle}_{k}.png"
        (root / rel).write_bytes(IMAGES[k])
        paths.append(str(PureWindowsPath("E:/ResultSave") / root.name / rel))
    return [cycle, stamp.isoformat(timespec="milliseconds"), verdict, code(part), "1.2300",
            '焊缝, "宽度"\n复核' if part == 7 else "正常" if verdict == "OK" else "异常", *paths]


def make_line(base):
    sources, stations = [], []
    for i, name in enumerate(NAMES):
        root = base / f"PC{i}" / "ResultSave" / f"工件_{i:08x}"
        folder = root / "CSV"
        folder.mkdir(parents=True)
        src = Source(f"src{i}", f"工控机 {i}" if i else "主控机", str(root))
        sources.append(src)
        bindings = []
        for j in range(2):
            index = 2 * i + j
            flow = f"{name}_{'尺寸' if j == 0 else '外观'}"
            bindings.append(Binding(src.id, flow, COLUMNS[3]))
            for part_range, suffix in ((range(80), "白班"), (range(80, 140), "白班_02"),
                                       (range(140, 200), "夜班")):
                records = [sample(root, part, index) for part in part_range if included(part, index)]
                names = COLUMNS[:]
                if suffix.endswith("_02"):
                    names.append("判定.分组")
                    for record in records:
                        record.append("B")
                # 原程序写 BOM，固定 160 字节统计，CRLF，表头，逐周期明细。
                file = folder / f"数据选择_{flow}_{DAY}_{suffix}.csv"
                file.write_bytes(b"\xef\xbb\xbf" + rollup(records) + b"\r\n" + encode([names, *records]))
        stations.append(Station(f"s{i}", name, bindings))
    return Settings(sources, stations, {pair(stations[0], stations[1]): 30},
                    infer=True, interval=2, since=DAY.isoformat())


def deliver_late(cfg, part=170):
    for i, src in enumerate(cfg.sources[1:], 1):
        for j, binding in enumerate(cfg.stations[i].bindings):
            path = Path(src.folder) / "CSV" / f"数据选择_{binding.flow}_{DAY}_夜班.csv"
            record = sample(Path(src.folder), part, i * 2 + j)
            with path.open("rb+") as handle:
                handle.seek(165)
                previous = list(csv.reader(StringIO(handle.read().decode("utf-8"), newline="")))[1:]
                handle.seek(162)
                handle.write(b"!")
                handle.seek(0, 2)
                handle.write(encode([record]))
                handle.seek(3)
                handle.write(rollup(previous + [record]))
