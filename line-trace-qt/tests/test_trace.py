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

    def test_no_code_replay_and_upgrade(self):
        from database import finding_details
        self.file.write_bytes(LINE + row("a", "", "OK") + row("b", "NO_CODE", "NG")
                              + row("c", "", "NA") + row("d", "x"))
        self.assertEqual(self.read().added, 1)
        with connection(self.db) as con, con:
            # 旧版保存了诊断和游标，没有无条码原始周期。
            con.execute("DROP TABLE scan_meta")
            con.execute("DROP TABLE unidentified")
        initialize(self.db)
        self.assertEqual(self.read().added, 0)
        extra = row("e", "", "NG")
        split = extra.index(b"\n") + 1
        with self.file.open("ab") as f:
            f.write(extra[:split])
        self.assertEqual(self.read().kind, "等待写入")
        with self.file.open("ab") as f:
            f.write(extra[split:])
        self.read()
        self.read()
        other = self.csv / f"数据选择_焊后_1_{TODAY}_白班.csv"
        other.write_bytes(TITLE + extra)
        self.read()
        result = report(self.db, self.route, {}, self.query)
        self.assertEqual([p.code for p in result.rows], ["x"])
        self.assertEqual(result.trace.counts["检测次数"], 5)
        self.assertEqual(result.trace.counts["无条码"], 4)
        self.assertEqual(result.trace.counts["无条码 NG"], 2)
        self.assertEqual(result.trace.counts["NG 检测"], 2)
        item = next(x for x in result.trace.items if x.cycles == ("e",))
        record = finding_details(self.db, item, self.route)[0][2]
        self.assertEqual(record["line_no"], 11)
        self.assertIn("换行", record["fields"])
        self.assertEqual(record["filename"], self.file.name)

    def test_repeat_boundary_and_pair_details(self):
        from database import finding_details
        midnight = NOW.replace(hour=0, minute=0, second=0)
        data = [(-1000, "A", "OK"), (1000, "A", "NG"), (2000, "A", "NG"),
                (4001, "A", "OK"), (4100, "", "NG"), (4200, "B", "OK"),
                (4300, "", "NG"), (5100, "", "NG")]
        self.file.write_bytes(LINE + b"".join(
            row(str(i), code, verdict, midnight + timedelta(milliseconds=t))
            for i, (t, code, verdict) in enumerate(data)))
        self.read()
        query = Query(midnight.timestamp(), midnight.timestamp() + 60)
        def trace(ms):
            return report(self.db, self.route, {}, query, ms).trace
        found = trace(2000)
        pairs = [item for item in found.items if len(item.cycles) == 2]
        self.assertEqual({p.cycles for p in pairs}, {("0", "1"), ("1", "2"), ("6", "7")})
        self.assertEqual(sum(x.matches("判定冲突") for x in pairs), 1)
        for pair_item in pairs:
            raw = finding_details(self.db, pair_item, self.route)
            self.assertEqual(tuple(r["cycle"] for _, _, r in raw), pair_item.cycles)
        self.assertEqual(found.counts["检测次数"], 7)
        self.assertEqual(trace(999).counts["疑似重复触发"], 1)
        self.assertEqual(trace(0).counts["疑似重复触发"], 0)
        self.assertEqual(trace(0).counts["检测次数"], 7)

    def test_multiple_gaps_sync_and_late_arrival(self):
        flows = [Binding(self.source.id, x, "会话.条码") for x in ("进料", "前检", "后检", "读码", "出料")]
        keys = [b.key(self.source) for b in flows]
        route = [Stage("进料", (keys[0],)), Stage("检查", tuple(keys[1:3])),
                 Stage("读码", (keys[3],)), Stage("出料", (keys[4],))]
        files = [self.csv / f"数据选择_{b.flow}_{TODAY}.csv" for b in flows]
        for i, path in enumerate(files):
            path.write_bytes(LINE + (row("cycle") if i in (1, 4) else b""))
        def read(synced):
            poll(self.db, self.source, flows, SINCE, self.stop)
            return report(self.db, route, {}, self.query, synced=synced)
        pending = read(set())
        self.assertEqual(pending.rows[0].state, "待同步")
        self.assertEqual(pending.trace.counts["缺站工件"], 0)
        result = read(set(keys))
        self.assertEqual(result.trace.counts["缺站工件"], 1)
        self.assertEqual(result.trace.counts["缺站"], 3)
        self.assertEqual(result.rows[0].gaps, (0, 1, 2))
        self.assertEqual(result.rows[0].quality, "待定")
        self.assertEqual(next(x.streams for x in result.trace.items if x.station == "检查"), (keys[2],))
        for i in (0, 2, 3):
            with files[i].open("ab") as f:
                f.write(row("cycle"))
        recovered = read(set(keys))
        self.assertEqual(recovered.trace.counts["缺站工件"], 0)
        self.assertEqual(recovered.rows[0].state, "已到齐")

    def test_config_roundtrip(self):
        a = Station("a", "工位 A", [self.flow])
        b = Station("b", "工位 B", [Binding("pc", "另一流程", "会话.条码")])
        cfg = Settings([self.source], [a, b], {pair(a, b): 30}, infer=True)
        file = self.root / "settings.json"
        cfg.save(file)
        self.assertEqual(Settings.load(file), cfg)
        legacy = json.loads(file.read_text(encoding="utf-8"))
        legacy.pop("repeat_ms")
        file.write_text(json.dumps(legacy), encoding="utf-8")
        self.assertEqual(Settings.load(file).repeat_ms, 2000)
        cfg.repeat_ms = 850
        cfg.save(file)
        self.assertEqual(Settings.load(file).repeat_ms, 850)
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
