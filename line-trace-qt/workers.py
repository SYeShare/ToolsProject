"""每个工程独立轮询。阻塞的远程调用不能独占 GUI 或其他源的线程。"""
from __future__ import annotations

from queue import SimpleQueue
import threading
from threading import Event
import time

from archive import poll
from domain import Health


class Background(threading.Thread):
    """标记本工具拥有的采集、查询和读图线程。"""


def drain_background(seconds=1.5):
    # 先停调度，再给本地数据库和读图工作一个共享的收尾窗口。离线 SMB 不无限阻塞退出。
    deadline = time.monotonic() + seconds
    for thread in threading.enumerate():
        if isinstance(thread, Background):
            thread.join(max(0, deadline - time.monotonic()))


class Collectors:
    def __init__(self, db, config):
        self.stop = Event()
        self.results = SimpleQueue()
        self.wakes = []
        for src in config.sources:
            bound = [b for source, b in config.streams().values() if source == src]
            if not bound:
                continue
            wake = Event()
            self.wakes.append(wake)
            Background(target=self._loop, args=(db, src, bound, config, wake),
                       daemon=True, name=f"read-{src.id}").start()

    def _loop(self, db, src, bound, config, wake):
        while not self.stop.is_set():
            try:
                current = poll(db, src, bound, config.since, self.stop)
            except Exception as exc:
                current = {b.key(src): Health(time.time(), f"{type(exc).__name__} · {exc}", kind="读取失败")
                           for b in bound}
            if self.stop.is_set():
                return
            self.results.put(current)
            has_more = any(h.kind == "补采中" for h in current.values())
            wake.wait(0.75 if has_more else config.interval)
            wake.clear()

    def request(self):
        for wake in self.wakes:
            wake.set()

    def close(self):
        self.stop.set()
        self.request()
