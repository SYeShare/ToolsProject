import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest

from archive import discover, poll, image_file
from database import connection, details, initialize, Query, report
from line072 import code, make_line, deliver_late, IMAGES


def fingerprint(base):
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in base.rglob("*.csv")}


class Line072(unittest.TestCase):
    def test_full_route_and_delayed_data(self):
        with TemporaryDirectory(prefix="072-line-") as home:
            base = Path(home)
            cfg = make_line(base)
            cfg.validate()
            db = base / "test.db"
            initialize(db)
            hashes = fingerprint(base)
            self.assertEqual(30, len(hashes))
            self.assertEqual(5, len(cfg.sources))
            self.assertEqual(10, len(cfg.streams()))
            for src in cfg.sources:
                flows, errors = discover(src, cfg.since)
                self.assertEqual(2, len(flows))
                self.assertEqual([], errors)

            def sync(expected):
                health = {}
                for src, station in zip(cfg.sources, cfg.stations):
                    health.update(poll(db, src, station.bindings, cfg.since, threading.Event()))
                self.assertFalse([h.problem for h in health.values() if h.problem])
                self.assertEqual(expected, sum(h.added for h in health.values()))
                return {k: h.scanned for k, h in health.items()}

            good = sync(1838)
            data = report(db, cfg.route(), good, Query(0, 1e15))
            self.assertEqual(200, len(data.rows))
            self.assertEqual({"OK": 140, "NG": 30, "NA": 10, "待定": 20, "已到齐": 170,
                              "缺站记录": 8, "疑似剔除": 10, "工位未齐": 6, "流转中": 6}, dict(data.counts))
            self.assertEqual(20, data.stations[1]["NG"])
            self.assertEqual(10, data.stations[-1]["NA"])
            self.assertEqual(code(7), report(db, cfg.route(), good, Query(0, 1e15, code(7))).rows[0].code)
            image_rows = details(db, code(7), cfg.route())
            self.assertEqual(10, len(image_rows))
            import json
            fields = dict(json.loads(image_rows[0][2]["fields"]))
            self.assertEqual('焊缝, "宽度"\n复核', fields["判定.描述"])
            for i, label in enumerate(["相机.原图路径", "判定.结果图路径"]):
                self.assertEqual(IMAGES[i], image_file(cfg.sources[0], fields[label]).read_bytes())
            sync(0)
            self.assertEqual(hashes, fingerprint(base))
            self.assertFalse(report(db, cfg.route(), {}, Query(0, 1e15, status="疑似剔除")).rows)
            deliver_late(cfg)
            good = sync(8)
            sync(0)
            data = report(db, cfg.route(), good, Query(0, 1e15))
            self.assertEqual(9, data.counts["疑似剔除"])
            self.assertEqual(171, data.counts["已到齐"])
            part = next(r for r in data.rows if r.code == code(170))
            self.assertEqual(("已到齐", "NG"), (part.state, part.quality))
            with connection(db) as con:
                self.assertEqual(1846, con.execute("SELECT count(*) FROM event").fetchone()[0])
                self.assertEqual(30, con.execute("SELECT count(*) FROM cursor_state").fetchone()[0])
