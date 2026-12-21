import unittest
from queue import Queue
from unittest.mock import Mock, patch

from plc_simulator.core.connection import ConnectionWorker
from plc_simulator.core.scenario import GroupConfig, group_from_dict, group_to_dict


class LockstepTests(unittest.TestCase):
    def setUp(self):
        self.group = GroupConfig()
        self.group.protocol.templates = ["A", "B"]
        self.group.send.mode = "lockstep"
        self.group.send.groupDelayMs = 3000
        self.worker = ConnectionWorker(self.group, 1, Queue())
        self.worker._sock = Mock()

    @patch("plc_simulator.core.connection.time.monotonic")
    def test_delay_from_last_reply(self, clock):
        w = self.worker
        clock.return_value = 10
        w._pump_send()
        w._handle_frame(b"OK")
        w._pump_send()
        self.assertEqual(w.stats.sent, 2)
        clock.return_value = 15
        w._pump_send()
        self.assertEqual(w.stats.sent, 2)
        w._handle_frame(b"OK")
        clock.return_value = 17.99
        w._handle_frame(b"OK")  # unsolicited frame must not reset the timer
        w._pump_send()
        self.assertEqual(w.stats.sent, 2)
        clock.return_value = 18
        w._pump_send()
        self.assertEqual(w.stats.sent, 3)

    def test_legacy_and_round_trip(self):
        g = group_from_dict({"send": {"mode": "lockstep", "startDelayMs": 25}})
        self.assertEqual(g.send.groupDelayMs, 0)
        g.send.groupDelayMs = 3000
        restored = group_from_dict(group_to_dict(g))
        self.assertEqual(restored.send.groupDelayMs, 3000)
        self.assertEqual(restored.send.startDelayMs, 25)

    def test_group_limit(self):
        self.group.send.totalSend = 1
        self.group.send.totalGroups = 2
        self.group.send.groupDelayMs = 0
        restored = group_from_dict(group_to_dict(self.group))
        self.assertEqual(restored.send.totalGroups, 2)
        for _ in range(4):
            self.assertFalse(self.worker.round_done())
            self.worker._pump_send()
            self.worker._handle_frame(b"OK")
        self.assertTrue(self.worker.round_done())
        self.worker._pump_send()
        self.assertEqual(self.worker.stats.sent, 4)

    def test_zero_groups_ignores_legacy_limit(self):
        self.group.send = group_from_dict({"send": {"mode": "lockstep", "totalSend": 1}}).send
        for _ in range(6):
            self.worker._pump_send()
            self.worker._handle_frame(b"OK")
            self.assertFalse(self.worker.round_done())
        self.assertEqual(self.worker.stats.sent, 6)

    def test_fixed_uses_message_limit(self):
        self.group.send.totalSend = 1
        self.worker._pump_send()
        self.group.send.totalGroups = 5
        self.group.send.mode = "fixed"
        self.assertTrue(self.worker.round_done())

    def test_zero_delay(self):
        self.group.protocol.templates = ["A"]
        self.group.send.groupDelayMs = 0
        self.worker._pump_send()
        self.worker._handle_frame(b"OK")
        self.worker._pump_send()
        self.assertEqual(self.worker.stats.sent, 2)

    @patch("plc_simulator.core.connection.time.monotonic")
    def test_timeout_does_not_start_delay(self, clock):
        self.group.protocol.templates = ["A"]
        self.group.response.timeoutMs = 1000
        clock.return_value = 10
        self.worker._pump_send()
        clock.return_value = 11
        self.worker._check_timeouts()
        self.worker._pump_send()
        self.assertEqual(self.worker.stats.sent, 2)
