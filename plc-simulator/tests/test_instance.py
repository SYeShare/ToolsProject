# -*- coding: utf-8 -*-
"""单实例守卫单测：判重、激活通知、关闭后可重启。

用离屏平台跑，不弹真实窗口；缺 PySide6 时整体跳过，不影响其余纯标准库用例。
"""

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtNetwork import QLocalServer

    from plc_simulator.instance import (InstanceGuard, instance_key,
                                        notify_existing)
    _IMPORT_ERROR = ""
except Exception as exc:  # noqa: BLE001 - 缺依赖时只跳过本组用例
    _IMPORT_ERROR = str(exc)


@unittest.skipIf(_IMPORT_ERROR, f"需要 PySide6：{_IMPORT_ERROR}")
class InstanceGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        # 每个用例独占套接字名，重复运行或残留实例都不会互相干扰
        self.key = instance_key(suffix=f"-test-{os.getpid()}-{id(self)}")
        self.guards: list[InstanceGuard] = []

    def tearDown(self):
        for guard in self.guards:
            guard.close()
        # 清掉 deleteLater 排队的 socket，避免残留句柄影响下一个用例
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()
        QLocalServer.removeServer(self.key)

    def _guard(self) -> InstanceGuard:
        guard = InstanceGuard(self.key)
        self.guards.append(guard)
        return guard

    def _pump(self, predicate, rounds: int = 60) -> bool:
        """转事件循环等异步管道消息到达（最多约 300 ms）。"""
        for _ in range(rounds):
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.005)
        return False

    def test_first_acquire_succeeds(self):
        self.assertTrue(self._guard().acquire())

    def test_second_instance_is_rejected(self):
        self.assertTrue(self._guard().acquire())
        self.assertFalse(self._guard().acquire())
        # 原实例仍在监听，没有被第二个进程抢走
        self.assertTrue(notify_existing(self.key))

    def test_activate_request_notifies_running_instance(self):
        guard = self._guard()
        self.assertTrue(guard.acquire())
        hits: list[int] = []
        guard.activated.connect(lambda: hits.append(1))
        self.assertTrue(notify_existing(self.key))
        self.assertTrue(self._pump(lambda: bool(hits)), "已有实例未收到激活请求")

    def test_close_allows_restart(self):
        guard = self._guard()
        self.assertTrue(guard.acquire())
        guard.close()
        self.assertFalse(notify_existing(self.key))
        self.assertTrue(self._guard().acquire())

    def test_key_is_stable_and_user_scoped(self):
        self.assertEqual(instance_key(), instance_key(suffix=""))
        self.assertTrue(instance_key().startswith("EbsVision-PLCSimulator-"))


if __name__ == "__main__":
    unittest.main()
