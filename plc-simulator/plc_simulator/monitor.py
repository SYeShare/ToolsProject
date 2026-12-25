"""Optional Windows resource samples and a bounded five-minute latency plot."""
import os
import time
from collections import deque
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QWidget
from PySide6.QtGui import QPainter, QColor, QPen


def sample(pid):
    import ctypes as c
    from ctypes import wintypes as w
    if os.name != "nt":
        raise OSError("仅支持 Windows")
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = w.HANDLE
    handle = kernel.OpenProcess(0x0400 | 0x0010, False, pid)
    if not handle:
        raise OSError("进程不存在或不可读")
    h = w.HANDLE(handle)
    try:
        class Counters(c.Structure):
            _fields_ = [("size", w.DWORD), ("faults", w.DWORD)] + [
                (name, c.c_size_t) for name in ("peak", "working", "pp", "p", "pn", "n",
                                               "file", "peakfile", "private")]
        mem = Counters()
        mem.size = c.sizeof(mem)
        times = [c.c_ulonglong() for _ in range(4)]
        handles = w.DWORD()
        if not (c.windll.psapi.GetProcessMemoryInfo(h, c.byref(mem), mem.size)
                and kernel.GetProcessTimes(h, *(c.byref(v) for v in times))
                and kernel.GetProcessHandleCount(h, c.byref(handles))):
            raise OSError("进程计数器不可读")
        return ((times[2].value + times[3].value)/1e7, mem.working/1048576,
                mem.private/1048576, handles.value)
    finally:
        kernel.CloseHandle(h)


class Trend(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(112)
        self.clear()

    def clear(self):
        self.points = deque(maxlen=650)
        self.before = {}
        self.resources = {}
        self.next_sample = 0
        self.update()

    def record(self, rows):
        now = time.monotonic()
        count = elapsed = 0
        for i, (_, name, stats) in enumerate(rows):
            key = (i, name, stats["started_at"])
            amount, total = stats["lat_count_all"], stats["lat_sum_all"]
            prev, base = self.before.get(key, (0, 0))
            if amount > prev:
                count += amount-prev
                elapsed += total-base
            self.before[key] = (amount, total)
        self.points.append((now, elapsed/count if count else None))
        while self.points and now-self.points[0][0] > 300:
            self.points.popleft()
        self.update()

    def resource_text(self, target):
        now = time.monotonic()
        if now < self.next_sample:
            return None
        self.next_sample = now+5
        labels = []
        for pid in dict.fromkeys([os.getpid()] + ([target] if target else [])):
            try:
                cpu, rss, private, handles = sample(pid)
                usage = "—"
                if pid in self.resources:
                    then, last = self.resources[pid]
                    usage = f"{max(0, cpu-last)*100/(now-then)/(os.cpu_count() or 1):.1f}%"
                self.resources[pid] = now, cpu
                labels.append(f"PID {pid} · CPU {usage} · 工作集 {rss:.1f} MiB · 私有 {private:.1f} MiB · 句柄 {handles}")
            except (OSError, AttributeError, ImportError) as exc:
                labels.append(f"PID {pid} · {exc}")
        return "  |  ".join(labels)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#f1f7fa"))
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QColor("#254458"))
        peak = max((v for _, v in self.points if v is not None), default=0)
        p.drawText(10, 18, f"全部连接 · 每次刷新期间平均回复耗时 · 最近 5 分钟 · 峰值 {peak:.1f} ms · 空白表示无有效回复")
        if self.points:
            p.setPen(QPen(QColor("#097d80"), 2))
            end = self.points[-1][0]
            last = None
            for ts, v in self.points:
                if v is None:
                    last = None
                    continue
                point = QPointF(8+(self.width()-16)*(1-(end-ts)/300),
                                self.height()-8-(self.height()-36)*v/max(1,peak))
                if last is not None:
                    p.drawLine(last, point)
                p.drawPoint(point)
                last = point
        p.end()
