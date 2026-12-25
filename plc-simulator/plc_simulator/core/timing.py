"""Bounded, per-connection timing samples. Only the socket worker writes."""
from collections import deque
from threading import Lock


class Metric:
    def __init__(self):
        self.samples = deque(maxlen=2048)
        self.total = self.ok = self.timeout = self.rejected = 0
        self.elapsed = self.last = self.maximum = 0.
        self.minimum = float("inf")

    def record(self, status, ms):
        self.total += 1
        if status == "timeout":
            self.timeout += 1
        elif status != "result":
            self.rejected += 1
        else:
            self.samples.append(ms)
            self.ok += 1
            self.last = ms
            self.minimum = min(self.minimum, ms)
            self.maximum = max(self.maximum, ms)
            self.elapsed += ms

    def copy(self):
        return (self.total, self.ok, self.timeout, self.rejected, self.last,
                self.elapsed / max(self.ok, 1), self.minimum if self.ok else 0,
                self.maximum, tuple(self.samples))


HEADERS = ("连接", "项目", "结束", "正常", "超时", "其他异常", "上次ms", "平均ms",
           "最小ms", "最大ms", "P95ms", "P99ms")


def timing_rows(rows):
    for _, label, stats in rows:
        for title, values in stats.get("timings", {}).items():
            *base, samples = values
            data = sorted(samples)
            pct = [data[min(len(data)-1, int(len(data)*p))] if data else 0 for p in (.95, .99)]
            yield [label, title, *base[:4], *(f"{v:.2f}" for v in base[4:] + pct)]


class Timings:
    def __init__(self):
        self.lock = Lock()
        self.metrics = {}
        self.active = {}
        self.previous = None
        self.cache = {}

    def start(self, group, now):
        with self.lock:
            self.active[group] = (now, "result")
            if self.previous is not None:
                self.metrics.setdefault("实际节拍", Metric()).record("result", (now-self.previous)*1000)
            self.previous = now
            self.cache = None

    def finish(self, group, step, status, ms, now, last):
        with self.lock:
            self.cache = None
            title = f"指令 {step}"
            if title not in self.metrics and len(self.metrics) >= 130:
                title = "其余指令"
            self.metrics.setdefault(title, Metric()).record(status, ms)
            if group not in self.active:
                return
            start, outcome = self.active[group]
            if status == "timeout" or outcome == "result":
                outcome = status
            if not last:
                self.active[group] = (start, outcome)
                return
            del self.active[group]
            elapsed = (now-start)*1000
            self.metrics.setdefault("整组", Metric()).record(outcome, elapsed)
            return outcome, elapsed

    def reset_round(self):
        with self.lock:
            self.previous = None
            self.active.clear()

    def snapshot(self):
        with self.lock:
            if self.cache is None:
                self.cache = {k: v.copy() for k, v in self.metrics.items()}
            return self.cache
