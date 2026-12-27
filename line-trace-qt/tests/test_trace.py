"""使用临时目录模拟归档。无现场配置、无网络、无窗口或登录项写入。"""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest

from archive import discover, image_file, image_field, poll
from database import connection, details, initialize, Query, report
from domain import Binding, Health, Settings, Source, Station, Seen, Stage, summarize, pair


def record(*fields):
    handle = StringIO(newline="")
    csv.writer(handle).writerow(fields)
    return handle.getvalue().encode("utf-8")


def summary(count):
    text = f"检测总数,{count},OK数,{count},NG数,0,NA数,0,良率,100.00%"
    return b"\xef\xbb\xbf" + text.encode("utf-8").ljust(160) + b"\r\n"


TITLE = record("周期ID", "检测时间", "最终判定", "会话.条码", "判断.宽度", "相机.原图路径")
LINE = summary(1) + TITLE
NOW = datetime.now().replace(microsecond=0)
TODAY = date.today().isoformat()
SINCE = (date.today() - timedelta(days=2)).isoformat()


def row(cycle="a", code="00091", result="OK", when=NOW):
    return record(cycle, when.isoformat(timespec="milliseconds"), result, code,
                  '带逗号,引号"及\n换行', r"D:\归档\工程_a1\Images\2026-12-27\OK\原图.png")


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "trace.sqlite3"
        initialize(self.db)
        self.stop = threading.Event()
        self.source = Source("pc", "主控", str(self.root / "项目"))
        self.csv = Path(self.source.folder) / "CSV"
        self.csv.mkdir(parents=True)
        self.flow = Binding("pc", "焊后_1", "会话.条码")
        self.file = self.csv / f"数据选择_焊后_1_{TODAY}_夜班_02.csv"
        self.key = self.flow.key(self.source)
        self.route = [Stage("焊后", (self.key,))]
        self.query = Query(0, 1e15)

    def read(self):
        return poll(self.db, self.source, [self.flow], SINCE, self.stop)[self.key]

    def test_header_multiline_rewrite_partial_then_resume(self):
        self.file.write_bytes(LINE + row())
        flows, errors = discover(self.source, SINCE)
        self.assertEqual([], errors)
        self.assertEqual(flows["焊后_1"][0], self.flow.barcode)
        self.assertEqual(self.read().added, 1)
        extra = row("b", "00092", "NG")
        split = extra.index(b"\n") + 1
        with self.file.open("r+b") as handle:
            handle.write(summary(2))
            handle.seek(0, 2)
            handle.write(extra[:split])
        self.assertIn("等待", self.read().problem)
        with self.file.open("ab") as handle:
            handle.write(extra[split:])
        snapshot = self.file.read_bytes()
        self.assertEqual(1, self.read().added)
        self.assertEqual(0, self.read().added)
        self.assertEqual(snapshot, self.file.read_bytes())
        items = report(self.db, self.route, {}, self.query)
        self.assertEqual(2, len(items.rows))
        self.assertEqual(1, items.counts["NG"])
        item = details(self.db, "00091", self.route)[0][2]
        self.assertIn("\n", json.loads(item["fields"])[1][1])

    def test_diagnostics_resume_upgrade_and_rewrite(self):
        from discovery import barcode_choice
        name = "工位结果会话.捕获/写入时为本槽条码"
        self.assertEqual(barcode_choice(["正极.判断", name]), 1)
        self.assertEqual(barcode_choice([name, "其他.条码"]), -1)
        self.file.write_bytes(LINE + row("a") + row("b", "") + row("c", "NO_CODE"))

        def totals():
            return report(self.db, self.route, {}, self.query).totals[self.key]

        first = self.read()
        self.assertEqual(first.kind, "警告")
        self.assertFalse(first.ready(first.scanned, 5))
        self.assertEqual((totals().valid, totals().rejected), (1, 2))
        self.assertFalse(self.read().changed)
        # 模拟旧版只有读取位置和最后一个错误，升级时按文件恢复异常行数。
        with connection(self.db) as con, con:
            con.execute("DROP TABLE file_diagnostics")
        initialize(self.db)
        migrated = self.read()
        self.assertTrue(migrated.changed)
        self.assertEqual(migrated.added, 0)
        self.assertEqual(totals().rejected, 2)
        later = NOW.replace(microsecond=0) + timedelta(seconds=10)
        with self.file.open("ab") as out:
            out.write(row("d", "", when=later))
        update = self.read()
        self.assertTrue(update.changed)
        self.assertEqual(update.added, 0)
        self.assertEqual(totals().rejected, 3)
        self.assertEqual(totals().latest, later.timestamp())
        self.file.write_bytes(LINE + row("a") + row("f", "00099"))
        self.assertEqual(self.read().added, 1)
        self.assertEqual((totals().valid, totals().rejected), (2, 0))
        self.assertFalse(self.read().problem)

    def test_empty_query_diagnosis(self):
        self.assertEqual(self.read().kind, "无文件")
        self.file.write_bytes(LINE.replace("会话.条码".encode(), b"other") + row())
        self.assertEqual(self.read().kind, "列异常")
        self.file.write_bytes(LINE + row(when=NOW - timedelta(days=2)) + row("b", "00092"))
        self.assertEqual(self.read().added, 2)
        middle = (NOW - timedelta(days=1)).timestamp()
        gap = report(self.db, self.route, {}, Query(middle - 60, middle + 60))
        self.assertFalse(gap.rows)
        self.assertTrue(gap.available_dates)
        empty = report(self.db, self.route, {}, Query(0, 1e15, search="missing"))
        self.assertFalse(empty.rows)
        self.assertIsNone(empty.available_dates)
        self.assertEqual(empty.totals[self.key].valid, 2)
        any_date = report(self.db, self.route, {}, Query(-1e15, 1e15, search="0092"))
        self.assertEqual([p.code for p in any_date.rows], ["00092"])

    def test_switch_files_and_replace(self):
        self.file.write_bytes(LINE + row() + row("b", "00092"))
        self.assertEqual(self.read().added, 2)
        self.file.write_bytes(LINE + row("z", "00093"))
        self.assertEqual(self.read().added, 1)
        (self.csv / f"数据选择_焊后_1_{TODAY}_白班.csv").write_bytes(TITLE + row())
        (self.csv / f"检测结果_{TODAY}.csv").write_bytes(LINE + row("other", "00094"))
        self.assertEqual(0, self.read().added)
        self.assertEqual(len(report(self.db, self.route, {}, self.query).rows), 3)

    def test_data_error_no_false_barcode(self):
        self.file.write_bytes(LINE + row("a", "") + row("b", "NO_CODE") + row("z", "0017"))
        h = self.read()
        self.assertEqual(1, h.added)
        self.assertTrue(h.problem)
        self.assertFalse(h.ready(h.scanned, 5))
        self.assertEqual(1, len(report(self.db, self.route, {}, self.query).rows))
        self.assertTrue(self.read().problem)
        self.file.write_bytes(LINE.replace("会话.条码".encode(), b"other") + row("x"))
        self.assertIn("条码列", self.read().problem)

    def test_offline_return_and_duplicate_cycle(self):
        self.file.write_bytes(LINE + row())
        self.read()
        hidden = self.csv.with_name("offline")
        self.csv.rename(hidden)
        with self.assertRaises(OSError):
            self.read()
        hidden.rename(self.csv)
        with self.file.open("ab") as handle:
            handle.write(row() + row("b", "00091", "NG"))
        self.assertEqual(self.read().added, 1)
        rows = report(self.db, self.route, {}, self.query).rows
        self.assertEqual(1, len(rows))
        self.assertTrue(rows[0].repeated)
        self.assertEqual("NG", rows[0].quality)
        with self.file.open("ab") as handle:
            handle.write(row("a", "00092") + row("c", "00093"))
        status = self.read()
        self.assertIn("矛盾", status.problem)
        self.assertEqual(status.added, 1)
        self.assertIn("矛盾", self.read().problem)
        self.assertEqual(1, len(details(self.db, "00093", self.route)))
        self.assertFalse(details(self.db, "00092", self.route))

    def test_five_sources_six_flows_delayed_cross_day(self):
        route, healthy = [], {}
        for i in range(5):
            src = Source(str(i), f"PC{i}", str(self.root / f"PC{i}"))
            folder = Path(src.folder) / "CSV"
            folder.mkdir(parents=True)
            bindings = [Binding(src.id, "测量", "会话.条码")]
            if i == 0:
                bindings.append(Binding(src.id, "补充", "会话.条码"))
            at = NOW - timedelta(days=1) if i == 0 else NOW
            for b in bindings:
                file = folder / f"数据选择_{b.flow}_{at.date()}.csv"
                file.write_bytes(LINE + row("a", "00022", "NG" if i == 1 else "OK", at))
            result = poll(self.db, src, bindings, SINCE, self.stop)
            healthy.update({k: h.scanned for k, h in result.items() if not h.problem})
            route.append(Stage(src.name, tuple(result), 20 if i < 4 else 0))
        found = report(self.db, route, healthy, Query(NOW.timestamp() - 1, NOW.timestamp() + 1, "002"))
        self.assertEqual(1, len(found.rows))
        self.assertEqual(("OK", "NG", "OK", "OK", "OK"), found.rows[0].cells)
        self.assertEqual("已到齐", found.rows[0].state)
        self.assertEqual(6, len(details(self.db, "00022", route)))
        self.assertEqual(1, found.stations[1]["NG"])

    def test_more_than_one_chunk_and_stop(self):
        self.file.write_bytes(LINE + b"".join(row(str(i), f"B{i}") for i in range(1010)))
        first = self.read()
        self.assertEqual("正在补采", first.problem)
        self.assertEqual(1010, first.added + self.read().added)
        self.stop.set()
        with self.assertRaises(InterruptedError):
            self.read()
        with connection(self.db) as con:
            self.assertEqual(1010, con.execute("SELECT count(*) FROM event").fetchone()[0])

    def test_only_mapped_images(self):
        target = self.csv.parent / "Images" / "工程" / "图.png"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"mock")
        self.assertTrue(image_field("相机.结果图路径[2]", str(target)))
        self.assertEqual(target.resolve(), image_file(self.source, r"X:\P\Images\工程\图.png"))
        for raw in (r"C:\Other\外部.txt", r"C:\Images\..\data\key.png", r"Images\disk:other.png"):
            with self.assertRaises(ValueError):
                image_file(self.source, raw)
        with self.assertRaises(FileNotFoundError):
            image_file(self.source, r"C:\Images\missing.png")

    def test_config_roundtrip(self):
        a = Station("a", "工位 A", [self.flow])
        b = Station("b", "工位 B", [Binding("pc", "另一流程", "会话.条码")])
        cfg = Settings([self.source], [a, b], {pair(a, b): 30}, infer=True)
        file = self.root / "settings.json"
        cfg.save(file)
        self.assertEqual(Settings.load(file), cfg)
        self.assertEqual(30, cfg.route()[0].seconds)
        cfg.stations.reverse()
        self.assertEqual(0, cfg.route()[0].seconds)
        b.enabled = False
        self.assertEqual(1, len(cfg.route()))
        b.enabled = True
        b.bindings = [self.flow]
        with self.assertRaises(ValueError):
            cfg.validate()


class FlowTest(unittest.TestCase):
    def test_optional_timeout_no_plc_and_recovery(self):
        route = [Stage("A", ("a",), 10), Stage("B", ("b",)), Stage("C", ("c",))]
        facts = {"a": Seen("NG", 100)}
        for ready, state in (({}, "待同步"), ({"b": 109}, "流转中"), ({"b": 110}, "疑似剔除")):
            self.assertEqual(state, summarize("001", facts, route, ready).state)
        no_timer = [Stage("A", ("a",)), *route[1:]]
        self.assertEqual("流转中", summarize("001", facts, no_timer, {"b": 800}).state)
        facts["c"] = Seen("OK", 125)
        self.assertEqual("缺站记录", summarize("001", facts, route, {}).state)
        facts["b"] = Seen("OK", 120)
        p = summarize("001", facts, route, {})
        self.assertEqual(("已到齐", "NG"), (p.state, p.quality))

    def test_partial_stage_and_health(self):
        route = [Stage("A", ("a", "b"), 10), Stage("B", ("c",))]
        p = summarize("1", {"a": Seen("NG", 10)}, route, {"c": 120})
        self.assertEqual(("部分NG", "工位未齐"), (p.cells[0], p.state))
        self.assertFalse(Health(100, "").ready(150, 5))
        self.assertTrue(Health(100, "").ready(101, 5))
        self.assertFalse(Health(100, "补采中").ready(101, 5))


if __name__ == "__main__":
    unittest.main()
