import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from plc_simulator.core.connection import ConnectionWorker
from plc_simulator.core.endurance import EventBus, Archive
from plc_simulator.core.scenario import GroupConfig
from plc_simulator.core.stats import Event


class EnduranceTests(unittest.TestCase):
    def setUp(self):
        self.bus = EventBus(2)
        group = GroupConfig()
        group.send.mode = "lockstep"
        group.protocol.templates = ["{groupSeq},{stepSeq},{groupBarcode}"] * 2
        self.w = ConnectionWorker(group, 0, self.bus)
        self.w._sock = Mock()

    @patch("plc_simulator.core.connection.time.monotonic")
    def test_clock(self, now):
        w = self.w
        for i in range(3):
            now.return_value = 10 + i
            w._pump_send()
            now.return_value += .25
            w._handle_frame(b'OK')
        a, b, c = [call.args[0].strip().split(b",") for call in w._sock.sendall.call_args_list]
        self.assertEqual(a[2], b[2])
        self.assertEqual(c[:2], [b'2', b'1'])
        stats = w.stats.snapshot()["timings"]
        self.assertEqual(stats["整组"][4], 1250)
        self.assertEqual(stats["实际节拍"][4], 2000)
        self.assertEqual(stats["指令 2"][4], 250)
        self.assertGreater(self.bus.lost, 0)

    def test_unmatched(self):
        w = self.w
        self.bus.strict = True
        w._pump_send()
        for frame in (b'?', b'{"seq":0}', b'{"busy":0}'):
            w._handle_frame(frame)
        self.assertEqual(len(w._pending), 1)
        w._handle_frame(b'{"seq":1}')
        w._pump_send()
        w._handle_frame(b'{"seq":1}')
        self.assertEqual(w.stats.completed_groups, 0)
        w._handle_frame(b'{"seq":2}')
        self.assertEqual(w.stats.completed_groups, 1)

    def test_rejected(self):
        w = self.w
        for frame in (b'{"busy":1}', b'{"busy":1,"message":"FRAME_QUEUE_FULL"}'):
            w._pump_send()
            w._handle_frame(b'OK')
            w._pump_send()
            w._handle_frame(b'?')
            w._handle_frame(frame)
        self.assertEqual(w.stats.completed_groups, 0)
        self.assertEqual(w.stats.unmatched, 2)
        self.assertEqual(w.stats.snapshot()["timings"]["整组"][3], 2)

    def test_hourly_archive(self):
        with tempfile.TemporaryDirectory() as root:
            log = Archive(root, 100)
            log.start()
            for ts, kind in [(1, "send"), (2, "result"), (3, "send"), (3601, "disconn")]:
                log.submit(Event(ts, "g", "g#0", kind, 1, 150, 2, "停止"))
            log.close_run([])
            log.join(5)
            self.assertFalse(log.is_alive())
            self.assertFalse(log.error)
            self.assertTrue((log.path / "报告.html").exists())
            self.assertEqual(len(list(log.path.glob("通信-*.csv"))), 2)
            self.assertEqual(len(list(log.path.glob("异常-*.csv"))), 1)
            with next(log.path.glob("上下文-*.csv")).open(encoding="utf-8-sig") as f:
                self.assertEqual(len(list(csv.reader(f))), 4)
