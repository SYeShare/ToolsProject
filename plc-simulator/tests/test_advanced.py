import unittest
from threading import Thread
from unittest.mock import patch, Mock

from plc_simulator.core.connection import ConnectionWorker
from plc_simulator.core.endurance import EventBus
from plc_simulator.core.scenario import group_from_dict, group_to_dict
from plc_simulator.core.sync import Cohort


class AdvancedTests(unittest.TestCase):
    def setUp(self):
        self.bus = EventBus()
        self.g = group_from_dict({"send": {"mode": "lockstep"}})
        self.g.protocol.templates = ["A", "B"]
        self.w = ConnectionWorker(self.g, 0, self.bus)
        self.w._sock = Mock()

    def test_settings(self):
        self.assertFalse(self.g.send.steps)
        self.assertFalse(self.g.send.periodMs)
        self.g.send.steps = [dict(timeout=75, delay=80, contains="PASS")]
        self.g.send.periodMs = 300
        restored = group_from_dict(group_to_dict(self.g))
        self.assertEqual(self.g.send, restored.send)

    @patch("plc_simulator.core.connection.time.monotonic")
    def test_rules_and_period(self, clock):
        self.g.send.steps = [dict(timeout=100, delay=100, contains="PASS")]
        self.g.send.periodMs = 500
        self.g.send.groupDelayMs = 9000
        clock.return_value = 1
        w = self.w
        w._pump_send()
        w._handle_frame(b"1,FAIL")
        self.assertEqual(w.stats.unmatched, 1)
        w._handle_frame(b"PASS")
        w._pump_send()
        self.assertEqual(w.stats.sent, 1)
        clock.return_value = 1.11
        w._pump_send()
        w._handle_frame(b"OK")
        clock.return_value = 1.49
        w._pump_send()
        self.assertEqual(w.stats.sent, 2)
        clock.return_value = 1.5
        w._pump_send()
        self.assertEqual(w.stats.sent, 3)
        clock.return_value = 1.61
        w._check_timeouts()
        self.assertEqual(w.stats.timeouts, 1)

    def test_fault_once(self):
        self.bus.fault_every = 1
        self.w._pump_send()
        self.w._handle_frame(b"OK")
        self.assertEqual(len(self.w._pending), 1)
        self.w._handle_frame(b"OK")
        self.assertFalse(self.w._pending)

    def test_cancel_sync(self):
        self.w.cohort = Cohort(2, True, 2)
        self.w.cohort.cancel()
        self.assertTrue(self.w._sync_cancelled())

    def test_barrier(self):
        cohort = Cohort(2, True, 2)
        passed = []
        worker = Thread(target=lambda: passed.append(cohort.release()))
        worker.start()
        self.assertTrue(cohort.release())
        worker.join(3)
        self.assertEqual(passed, [True])
        self.assertIsNone(cohort.first_deadline)

    def test_sync_timeout(self):
        self.w.cohort = Cohort(2, False, .01)
        self.w._pump_send()
        self.assertTrue(self.w._stop_event.is_set())
        self.assertEqual(self.w.stats.sent, 0)
