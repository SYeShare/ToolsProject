# -*- coding: utf-8 -*-
"""线程安全的连接统计：计数、丢帧、延迟分位数、事件导出。

统计口径（对齐审查报告"待用户验证"清单）：
- sent: 已发送触发条数（含被 BUSY 拒绝的）
- busy_dropped: 收到 {"busy":1}（busy_drop）被丢弃的触发数
- fqf_dropped: 收到 FRAME_QUEUE_FULL 被丢弃的触发数
- results: 收到正常业务结果数
- timeouts: 发出后超时无任何非 BUSY 回复的触发数
- 丢帧率 = (busy_dropped + fqf_dropped + timeouts) / sent
- 延迟: 发送 -> 首个非 BUSY/READY 回复的耗时
"""

from __future__ import annotations

import bisect
from .timing import Timings
import csv
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

# 每连接保留的延迟样本上限。长跑（20 ms 节拍 ≈ 50 条/秒）一小时就是 18 万条，
# 不封顶既吃内存又让每次刷新的排序越来越慢；2 万条已足够稳定反映 P95/P99。
LAT_WINDOW = 20_000


@dataclass
class Event:
    """一条收发/状态事件，进入公共队列供 GUI/CLI 消费与导出。"""

    ts: float            # time.time()
    group: str
    conn: str            # 如 "PLC-T2#0"
    kind: str            # send/recv/busy/fqf/result/ready/timeout/conn/disconn/error/info
    seq: int             # 关联的触发序号，无关为 -1
    latency_ms: float    # 仅 result 类事件有效，否则 -1
    size: int            # 字节数（收发方向）
    text: str            # 人类可读摘要（截断）


class ConnStats:
    """单连接统计。worker 线程写入，GUI/导出线程读取，简单字段靠 GIL，
    延迟样本用锁保护。

    延迟样本用「定长窗口 + 有序副本」而不是每次快照全量 sorted()：
    - 插入走 bisect.insort（2 万样本下 O(n) memmove 只需数微秒）；
    - 超过上限淘汰最旧一条，同时从有序副本里精确删除它，窗口语义不变；
    - 快照只做下标读取，刷新耗时与样本量无关。
    """

    def __init__(self, lat_window: int = LAT_WINDOW) -> None:
        self._lock = threading.Lock()
        self.sent = 0
        self.completed_groups = 0
        self.timings = Timings()
        self.unmatched = 0
        self.overruns = 0
        self.max_overrun = 0.
        self.busy_dropped = 0
        self.fqf_dropped = 0
        self.results = 0
        self.timeouts = 0
        self.recv_bytes = 0
        self.sent_bytes = 0
        self.connected = False
        self._lat_cap = max(1, int(lat_window))
        self._lat_order: deque[float] = deque()   # 插入顺序，淘汰最旧样本用
        self._lat_sorted: list[float] = []        # 有序副本，算分位数用
        self._lat_sum = 0.0
        self._count_all = 0
        self._sum_all = 0.0

    def record_latency(self, ms: float) -> None:
        with self._lock:
            if len(self._lat_order) >= self._lat_cap:
                old = self._lat_order.popleft()
                i = bisect.bisect_left(self._lat_sorted, old)
                if i < len(self._lat_sorted) and self._lat_sorted[i] == old:
                    del self._lat_sorted[i]
                self._lat_sum -= old
            self._lat_order.append(ms)
            bisect.insort(self._lat_sorted, ms)
            self._lat_sum += ms
            self._count_all += 1
            self._sum_all += ms

    def snapshot(self) -> dict:
        with self._lock:
            lats = self._lat_sorted
            n = len(lats)
            count_all, sum_all = self._count_all, self._sum_all
            if n:
                lat_min, lat_max = lats[0], lats[-1]
                lat_avg = self._lat_sum / n
                lat_p50 = lats[int(n * 0.50)]
                lat_p95 = lats[min(n - 1, int(n * 0.95))]
                lat_p99 = lats[min(n - 1, int(n * 0.99))]
            else:
                lat_min = lat_avg = lat_max = 0.0
                lat_p50 = lat_p95 = lat_p99 = 0.0
        dropped = self.busy_dropped + self.fqf_dropped + self.timeouts
        drop_rate = (dropped / self.sent * 100.0) if self.sent else 0.0
        return {
            "sent": self.sent,
            "completed_groups": self.completed_groups,
            "timings": self.timings.snapshot(),
            "unmatched": self.unmatched,
            "overruns": self.overruns,
            "max_overrun": self.max_overrun,
            "busy_dropped": self.busy_dropped,
            "fqf_dropped": self.fqf_dropped,
            "results": self.results,
            "timeouts": self.timeouts,
            "dropped": dropped,
            "drop_rate": drop_rate,
            "sent_bytes": self.sent_bytes,
            "recv_bytes": self.recv_bytes,
            "connected": self.connected,
            "lat_count": n,
            "lat_count_all": count_all,
            "lat_sum_all": sum_all,
            "lat_min": lat_min,
            "lat_avg": lat_avg,
            "lat_max": lat_max,
            "lat_p50": lat_p50,
            "lat_p95": lat_p95,
            "lat_p99": lat_p99,
        }


def export_events_csv(events: list[Event], path: str | Path) -> int:
    """导出事件列表为 CSV，用于与视觉端日志/抓包逐条核对。"""
    p = Path(path)
    count = 0
    with p.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["timestamp", "group", "conn", "kind", "seq",
                         "latency_ms", "bytes", "text"])
        for ev in events:
            writer.writerow([
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ev.ts))
                + f".{int(ev.ts * 1000) % 1000:03d}",
                ev.group, ev.conn, ev.kind, ev.seq,
                f"{ev.latency_ms:.1f}" if ev.latency_ms >= 0 else "",
                ev.size, ev.text,
            ])
            count += 1
    return count


def export_stats_csv(rows: list[tuple[str, str, dict]], path: str | Path) -> int:
    """导出统计快照为 CSV。

    rows 为 (组名, 连接名, ConnStats.snapshot()) 的三元组列表；停止后被冻结的
    统计同样能导出——压测跑完点停止，先导出再清空是常见流程。
    """
    p = Path(path)
    count = 0
    with p.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow([
            "group", "conn", "state", "sent", "results", "busy_dropped",
            "fqf_dropped", "timeouts", "dropped", "drop_rate_pct",
            "lat_avg_ms", "lat_p50_ms", "lat_p95_ms", "lat_p99_ms",
            "lat_max_ms", "lat_samples", "sent_bytes", "recv_bytes",
            "completed_groups", "unmatched", "period_overruns", "max_overrun_ms",
        ])
        for group, conn, s in rows:
            if s.get("stopped"):
                state = "stopped"
            elif s.get("done"):
                state = "done"
            elif s.get("connected"):
                state = "connected"
            else:
                state = "disconnected"
            writer.writerow([
                group, conn, state, s["sent"], s["results"], s["busy_dropped"],
                s["fqf_dropped"], s["timeouts"], s["dropped"],
                f"{s['drop_rate']:.2f}", f"{s['lat_avg']:.2f}",
                f"{s['lat_p50']:.2f}", f"{s['lat_p95']:.2f}",
                f"{s['lat_p99']:.2f}", f"{s['lat_max']:.2f}",
                s["lat_count"], s["sent_bytes"], s["recv_bytes"],
                s.get("completed_groups", 0), s.get("unmatched", 0),
                s.get("overruns", 0), round(s.get("max_overrun", 0), 2),
            ])
            count += 1
    return count
