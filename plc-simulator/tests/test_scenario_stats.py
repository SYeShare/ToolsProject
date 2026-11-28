# -*- coding: utf-8 -*-
"""场景数据与统计窗口单测。"""

import json
import tempfile
import unittest
from pathlib import Path

from plc_simulator.core import (ConnStats, LAT_WINDOW, export_stats_csv,
                                load_scenario, save_scenario,
                                scenario_from_dict, scenario_to_dict)
from plc_simulator.core.scenario import default_scenario


class ScenarioTest(unittest.TestCase):
    def test_default_scenario_valid(self):
        sc = default_scenario()
        self.assertTrue(sc.groups)
        for g in sc.groups:
            self.assertTrue(g.name)
            self.assertTrue(g.protocol.templates)
            self.assertGreater(g.connections, 0)

    def test_dict_round_trip(self):
        sc = default_scenario()
        back = scenario_from_dict(scenario_to_dict(sc))
        self.assertEqual(back.name, sc.name)
        self.assertEqual(len(back.groups), len(sc.groups))
        for a, b in zip(sc.groups, back.groups):
            self.assertEqual((a.name, a.host, a.port, a.connections),
                             (b.name, b.host, b.port, b.connections))
            self.assertEqual(a.protocol.templates, b.protocol.templates)
            self.assertEqual(a.send.mode, b.send.mode)
            self.assertEqual(a.framing.coalesceN, b.framing.coalesceN)
            self.assertEqual(a.response.timeoutMs, b.response.timeoutMs)

    def test_file_round_trip(self):
        sc = default_scenario()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.json"
            save_scenario(sc, path)
            back = load_scenario(path)
        self.assertEqual(len(back.groups), len(sc.groups))

    def test_unsupported_version_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.json"
            path.write_text(json.dumps({"version": 999, "groups": []}),
                            encoding="utf-8")
            with self.assertRaises(ValueError):
                load_scenario(path)


class StatsTest(unittest.TestCase):
    def test_drop_rate(self):
        st = ConnStats()
        st.sent, st.results = 10, 6
        st.busy_dropped, st.fqf_dropped, st.timeouts = 2, 1, 1
        snap = st.snapshot()
        self.assertEqual(snap["dropped"], 4)
        self.assertAlmostEqual(snap["drop_rate"], 40.0)

    def test_empty_latency(self):
        snap = ConnStats().snapshot()
        self.assertEqual(snap["lat_count"], 0)
        self.assertEqual(snap["lat_p95"], 0.0)

    def test_latency_window_drops_oldest(self):
        cap = 100
        st = ConnStats(lat_window=cap)
        for i in range(cap * 3):
            st.record_latency(float(i))
        snap = st.snapshot()
        self.assertEqual(snap["lat_count"], cap)
        self.assertEqual(snap["lat_min"], float(cap * 2))   # 只剩最后 100 条
        self.assertEqual(snap["lat_max"], float(cap * 3 - 1))

    def test_percentiles_match_brute_force(self):
        values = [((i * 37) % 500) + 0.5 for i in range(500)]
        st = ConnStats(lat_window=120)
        for v in values:
            st.record_latency(v)
        tail = sorted(values[-120:])
        snap = st.snapshot()
        n = len(tail)
        self.assertAlmostEqual(snap["lat_p50"], tail[int(n * 0.50)])
        self.assertAlmostEqual(snap["lat_p95"], tail[min(n - 1, int(n * 0.95))])
        self.assertAlmostEqual(snap["lat_p99"], tail[min(n - 1, int(n * 0.99))])
        self.assertAlmostEqual(snap["lat_avg"], sum(tail) / n)

    def test_default_window_is_bounded(self):
        st = ConnStats()
        for _ in range(LAT_WINDOW + 10):
            st.record_latency(1.0)
        self.assertEqual(st.snapshot()["lat_count"], LAT_WINDOW)


class ExportStatsTest(unittest.TestCase):
    def test_export_rows(self):
        st = ConnStats()
        st.sent, st.results, st.timeouts = 5, 4, 1
        st.record_latency(2.0)
        rows = [("PLC-A", "PLC-A#0", st.snapshot())]
        rows[0][2]["stopped"] = True
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.csv"
            count = export_stats_csv(rows, path)
            text = path.read_text(encoding="utf-8-sig")
        self.assertEqual(count, 1)
        lines = text.strip().splitlines()
        self.assertTrue(lines[0].startswith("group,conn,state"))
        self.assertIn("stopped", lines[1])
        self.assertIn("PLC-A#0", lines[1])


if __name__ == "__main__":
    unittest.main()
