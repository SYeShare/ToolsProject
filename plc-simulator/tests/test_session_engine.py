# -*- coding: utf-8 -*-
"""会话快照与引擎冻结统计单测。"""

import json
import tempfile
import unittest
from pathlib import Path

from plc_simulator.core import (ConnStats, SimEngine, clear_session,
                                default_scenario, load_session, save_session)
from plc_simulator.core.session import SESSION_FILE, SESSION_VERSION


class SessionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_round_trip(self):
        sc = default_scenario()
        path = save_session(self.root, sc, "D:/x/scene.json")
        self.assertTrue(path.exists())
        restored, source = load_session(self.root)
        self.assertEqual(source, "D:/x/scene.json")
        self.assertEqual(len(restored.groups), len(sc.groups))

    def test_no_source_path(self):
        save_session(self.root, default_scenario(), None)
        _scenario, source = load_session(self.root)
        self.assertIsNone(source)

    def test_missing_file(self):
        self.assertIsNone(load_session(self.root))

    def test_corrupt_json(self):
        (self.root / SESSION_FILE).write_text("{ not json", encoding="utf-8")
        self.assertIsNone(load_session(self.root))

    def test_wrong_version(self):
        (self.root / SESSION_FILE).write_text(
            json.dumps({"version": SESSION_VERSION + 1, "scenario": {"groups": []}}),
            encoding="utf-8")
        self.assertIsNone(load_session(self.root))

    def test_missing_groups_key(self):
        (self.root / SESSION_FILE).write_text(
            json.dumps({"version": SESSION_VERSION, "scenario": {"name": "x"}}),
            encoding="utf-8")
        self.assertIsNone(load_session(self.root))

    def test_empty_group_list_is_valid(self):
        """用户把组删光后关窗，重启应恢复「0 组」而不是回退示例。"""
        (self.root / SESSION_FILE).write_text(
            json.dumps({"version": SESSION_VERSION,
                        "scenario": {"name": "empty", "groups": []}}),
            encoding="utf-8")
        scenario, _source = load_session(self.root)
        self.assertEqual(scenario.groups, [])

    def test_clear_session(self):
        save_session(self.root, default_scenario(), None)
        clear_session(self.root)
        self.assertIsNone(load_session(self.root))
        clear_session(self.root)  # 重复删除不报错


class _FakeWorker:
    """替代真实线程：只提供冻结统计需要的接口。"""

    def __init__(self, name: str, sent: int = 0):
        self.name = name
        self.conn_label = name
        self.group = None
        self.stats = ConnStats()
        self.stats.sent = sent

    def is_alive(self):
        return False

    def round_done(self):
        return False

    def stop(self):
        pass

    def join(self, timeout=None):
        pass


class EngineFreezeTest(unittest.TestCase):
    def _engine(self):
        engine = SimEngine()
        engine.load_scenario(default_scenario())
        return engine

    def test_stop_keeps_last_snapshot(self):
        engine = self._engine()
        engine._workers[0] = [_FakeWorker("PLC-T1#0", sent=12),
                              _FakeWorker("PLC-T1#1", sent=7)]
        engine._started_at[0] = 1000.0
        engine.stop_all()
        snap = engine.stats_snapshot()
        self.assertIn(0, snap)
        self.assertEqual([s["sent"] for s in snap[0]], [12, 7])
        self.assertTrue(all(s["stopped"] for s in snap[0]))
        self.assertGreater(snap[0][0]["elapsed"], 0)

    def test_clear_frozen(self):
        engine = self._engine()
        engine._workers[0] = [_FakeWorker("PLC-T1#0", sent=1)]
        engine.stop_all()
        self.assertTrue(engine.stats_snapshot())
        engine.clear_frozen_stats()
        self.assertEqual(engine.stats_snapshot(), {})

    def test_load_scenario_drops_frozen(self):
        engine = self._engine()
        engine._workers[0] = [_FakeWorker("PLC-T1#0", sent=1)]
        engine.stop_all()
        engine.load_scenario(default_scenario())
        self.assertEqual(engine.stats_snapshot(), {})

    def test_remove_group_shifts_frozen_indexes(self):
        engine = self._engine()
        engine._workers[0] = [_FakeWorker("PLC-T1#0", sent=3)]
        engine._workers[1] = [_FakeWorker("PLC-T2#0", sent=9)]
        engine.stop_all()
        engine.remove_group(0)
        rows = engine.stats_snapshot()
        # 原 1 号组上移到 0 号，冻结统计必须跟着组走，不能留在原下标
        self.assertEqual(list(rows), [0])
        self.assertEqual(rows[0][0]["sent"], 9)


if __name__ == "__main__":
    unittest.main()
