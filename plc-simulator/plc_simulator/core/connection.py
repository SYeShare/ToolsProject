# -*- coding: utf-8 -*-
"""单连接收发线程。

每连接一个独立线程：阻塞 socket + 短超时轮询，收发同线程避免跨线程写
socket；GUI/CLI 只从事件队列消费。接收侧分帧与 VisionFlowMaster 的
TcpSocketImpl 行为对齐（空帧尾 = 按到达块成帧），用于原样暴露服务端
回传的边界问题。
"""

from __future__ import annotations

import queue
import json
import random
import socket
import threading
import time
from collections import deque

from .protocol import (FrameTail, ProtocolFormat, RenderContext,
                       classify_reply, frame_tail_bytes, render_payload)
from .scenario import GroupConfig
from .stats import ConnStats, Event

_POLL_INTERVAL_S = 0.02        # recv 轮询粒度
_CONNECT_TIMEOUT_S = 3.0
_RECONNECT_WAIT_S = 1.0
_RECONNECT_MAX_WAIT_S = 15.0


class ConnectionWorker(threading.Thread):
    """一个模拟 PLC 连接的完整生命周期。"""

    def __init__(self, group: GroupConfig, conn_index: int,
                 event_queue: "queue.Queue[Event]") -> None:
        super().__init__(daemon=True, name=f"{group.name}#{conn_index}")
        self.group = group
        self.conn_label = f"{group.name}#{conn_index}"
        self._q = event_queue
        self._stop_event = threading.Event()
        self.draining = threading.Event()
        self._group_ends: set[int] = set()
        self._steps = {}
        self.cohort = None
        self._period_start = None
        self._fault_seq = None
        self._manual = threading.Event()
        self._restart = threading.Event()  # 再次触发：清零本轮计数续发，连接不断
        self.stats = ConnStats()
        self._ctx = RenderContext(conn_label=self.conn_label)
        self._sock: socket.socket | None = None
        self._pending: deque[tuple[int, float]] = deque()  # (seq, send_ts)
        self._template_idx = 0
        self._next_send_at = 0.0
        self._group_wait_until = 0.0
        self._recv_buffer = b""
        self._burst_left = 0
        self._sent_total = 0
        self._reconnect_attempts = 0  # 连续失败次数，用于指数退避

    # ---------------- 对外接口（其他线程调用） ----------------

    def stop(self) -> None:
        self._stop_event.set()
        if self.cohort:
            self.cohort.cancel()
        self._manual.set()  # 唤醒等待

    def stop_after_group(self) -> None:
        force = self.draining.is_set()
        self.draining.set()
        if self.cohort:
            self.cohort.cancel()
        if force or self.group.send.mode != "lockstep" or not self.stats.connected:
            self.stop()

    def manual_send(self) -> None:
        """请求发送一条（manual 模式下由本线程执行）。"""
        if not self.cohort:
            self._manual.set()

    def restart_round(self) -> None:
        """请求再次触发：清零本轮发送计数从头再发一轮（连接保持不断开）。

        主循环最多一个轮询周期（约 20 ms）后生效。适用于 fixed/random/burst/
        lockstep 发满 totalSend 后的「只收不发」状态，也允许中途重开一轮。
        """
        if not self.cohort:
            self._restart.set()
        else:
            self._emit("info", text="同步期间请停止后重新启动全部")

    def _send_limit(self) -> int:
        cfg = self.group.send
        if cfg.mode == "lockstep":
            return cfg.totalGroups * max(1, len(self.group.protocol.templates))
        return cfg.totalSend

    def round_done(self) -> bool:
        """本轮是否已达到自动发送上限，0 表示无限。"""
        limit = self._send_limit()
        return bool(limit) and self._sent_total >= limit

    # ---------------- 内部工具 ----------------

    def _emit(self, kind: str, seq: int = -1, latency_ms: float = -1.0,
              size: int = 0, text: str = "") -> None:
        self._q.put(Event(
            ts=time.time(), group=self.group.name, conn=self.conn_label,
            kind=kind, seq=seq, latency_ms=latency_ms, size=size,
            text=text[:200],
        ))

    def _connect(self) -> socket.socket | None:
        try:
            sock = socket.create_connection(
                (self.group.host, self.group.port), timeout=_CONNECT_TIMEOUT_S)
        except OSError as exc:
            self._emit("error", text=f"连接失败 {self.group.host}:{self.group.port} {exc}")
            return None
        sock.settimeout(_POLL_INTERVAL_S)
        self.stats.connected = True
        self._recv_buffer = b""
        self._emit("conn", text=f"已连接 {self.group.host}:{self.group.port}")
        return sock

    def _disconnect(self, reason: str) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self.stats.connected:
            self.stats.connected = False
            if self.draining.is_set():
                self.stop()
            self._emit("disconn", text=reason)

    # ---------------- 发送侧 ----------------

    def _render_frame(self) -> tuple[int, bytes]:
        """渲染下一条模板（循环），返回 (seq, payload 含帧尾)。"""
        templates = self.group.protocol.templates or ["T2.1,{barcode}"]
        template = templates[self._template_idx % len(templates)]
        self._template_idx += 1
        self._ctx.begin_step((self._template_idx - 1) % len(templates) + 1)
        self._ctx.seq += 1
        seq = self._ctx.seq
        payload = render_payload(
            template, self.group.protocol.format,
            self.group.protocol.frameTail, self.group.protocol.customTail,
            self._ctx)
        return seq, payload

    def _send_batch(self, count: int) -> None:
        """渲染 count 条并一次性发出（count>1 即粘包），再按半包参数拆块。

        每条帧独立配对（seq 各自登记 pending）。
        """
        seqs: list[int] = []
        blob = b""
        for _ in range(count):
            seq, payload = self._render_frame()
            blob += payload
            seqs.append(seq)

        chunks = self._split_blob(blob)
        now = time.monotonic()
        sent_bytes = 0
        try:
            for i, chunk in enumerate(chunks):
                if i > 0 and self.group.framing.splitDelayMs > 0:
                    # 块间等待仍要响应停止
                    if self._sleep_interruptible(self.group.framing.splitDelayMs / 1000.0):
                        return
                if self._sock is None:
                    return
                self._sock.sendall(chunk)
                sent_bytes += len(chunk)
        except OSError as exc:
            self._disconnect(f"发送失败: {exc}")
            self._template_idx -= len(seqs)
            return

        for seq in seqs:
            self.stats.sent += 1
            self._sent_total += 1
            size = max(1, len(self.group.protocol.templates))
            step = (seq - seqs[-1] + self._template_idx - 1) % size + 1
            group = self._ctx.group_seq if self.group.send.mode == "lockstep" else None
            self._steps[seq] = (group, step)
            if group is not None and step == 1:
                self.stats.timings.start(group, now)
                self._period_start = now
                every = getattr(self._q, "fault_every", 0)
                if every and group % every == 0:
                    self._fault_seq = seq
                    self._emit("info", seq, text="异常模拟：本组首条忽略一次业务回复")
            self.stats.sent_bytes += sent_bytes // len(seqs)
            self._pending.append((seq, now))
            if group is not None and step == size:
                self._group_ends.add(seq)
            self._emit("send", seq=seq, size=len(blob) // len(seqs),
                       text=blob.decode("utf-8", errors="replace")[:120])

    def _split_blob(self, blob: bytes) -> list[bytes]:
        n = self.group.framing.splitChunks
        if n <= 1:
            return [blob]
        size = max(1, len(blob) // n)
        return [blob[i:i + size] for i in range(0, len(blob), size)]

    def _send_one_manual(self) -> None:
        self._send_batch(1)

    # ---------------- 接收侧 ----------------

    def _ingest(self, data: bytes) -> None:
        self.stats.recv_bytes += len(data)
        tail = self.group.protocol.frameTail
        if tail == FrameTail.NONE:
            # 与服务端空分隔符兼容模式一致：每个到达块即一帧。
            frames = [data] if data else []
            self._recv_buffer = b""
        else:
            self._recv_buffer += data
            sep = frame_tail_bytes(tail, self.group.protocol.customTail)
            frames = []
            while True:
                idx = self._recv_buffer.find(sep)
                if idx < 0:
                    break
                frames.append(self._recv_buffer[:idx])
                self._recv_buffer = self._recv_buffer[idx + len(sep):]
            if len(self._recv_buffer) > 1024 * 1024:
                self._emit("error", text="接收缓冲超限，已清空")
                self._recv_buffer = b""

        for frame in frames:
            if not frame:
                continue
            self._handle_frame(frame)

    def _rule(self, seq):
        cfg = self.group.send
        _, step = self._steps.get(seq, (None, 0))
        if cfg.mode == "lockstep" and 0 < step <= len(cfg.steps):
            return cfg.steps[step-1]
        return {}

    def _settle(self, seq, status, ms, now):
        delay = self._rule(seq).get("delay", 0)
        if status != "timeout" and delay:
            self._group_wait_until = now + delay / 1000.0
        group, step = self._steps.pop(seq, (None, 0))
        last = seq in self._group_ends
        self._group_ends.discard(seq)
        summary = self.stats.timings.finish(group, step, status, ms, now, last)
        if summary:
            outcome, elapsed = summary
            if status == "result":
                self.stats.completed_groups += 1
            cfg = self.group.send
            if cfg.periodMs and self._period_start is not None:
                due = self._period_start + cfg.periodMs / 1000.0
                self._group_wait_until = max(self._group_wait_until, due)
                if now > due:
                    self.stats.overruns += 1
                    self.stats.max_overrun = max(self.stats.max_overrun, (now-due)*1000)
            elif status != "timeout" and cfg.groupDelayMs:
                self._group_wait_until = max(self._group_wait_until, now + cfg.groupDelayMs / 1000.0)
            self._emit("cycle", seq, elapsed, text=f"组 {group} · {outcome}")

    def _handle_frame(self, frame: bytes) -> None:
        kind, detail = classify_reply(frame, self.group.protocol.format)
        now = time.monotonic()
        text = frame.decode("utf-8", errors="replace").strip()

        if kind.value == "ready_sync":
            self._emit("ready", text=text)
            return

        expected = self._rule(self._pending[0][0]).get("contains", "") if self._pending else ""
        status = kind.value
        if expected and expected in text and status == "unknown":
            status = "result"
        if status == "unknown" and text.upper() in ("OK", "NG"):
            status = "result"
        matched = bool(self._pending) and status in ("result", "busy", "frame_queue_full")
        if status == "result" and expected and expected not in text:
            matched = False
        if matched and getattr(self._q, "strict", False):
            try:
                obj = json.loads(text)
                matched = isinstance(obj, dict) and str(obj.get("seq")) == str(self._pending[0][0])
            except ValueError:
                matched = False
        if matched and status == "result" and self._fault_seq == self._pending[0][0]:
            self._fault_seq = None
            self._emit("info", self._pending[0][0], text="已模拟丢失业务回复：" + text[:100])
            return
        if not matched:
            self.stats.unmatched += 1
            self._emit("unmatched", size=len(frame), text=text)
            return
        seq, sent_ts = self._pending.popleft()
        latency = (now - sent_ts) * 1000.0
        self._settle(seq, status, latency, now)
        if status == "result":
            self.stats.results += 1
            self.stats.record_latency(latency)
            self._emit("result", seq=seq, latency_ms=latency, size=len(frame), text=text)
            return

        if kind.value == "frame_queue_full":
            self.stats.fqf_dropped += 1
            self._emit("fqf", seq=seq, size=len(frame),
                       text=text or "FRAME_QUEUE_FULL")
        else:
            self.stats.busy_dropped += 1
            self._emit("busy", seq=seq, size=len(frame), text=text or "busy")

    # ---------------- 节拍 ----------------

    def _sync_cancelled(self):
        if self.cohort and self.cohort.expired() and not self.draining.is_set():
            self._emit("error", text="同步超时或同伴退出，当前组收尾后停止")
            self.stop_after_group()
        return self._stop_event.is_set()

    def _sleep_interruptible(self, seconds: float) -> bool:
        """分段 sleep，收到停止请求立即返回 True。"""
        deadline = time.monotonic() + seconds
        while not self._stop_event.is_set():
            if self._sync_cancelled():
                return True
            remain = deadline - time.monotonic()
            if remain <= 0:
                return False
            time.sleep(min(0.02, remain))
        return True

    def _reconnect_wait(self) -> float:
        """重连等待：1s 起指数退避、15s 封顶，带 ±25% 抖动。

        32 条连接同时闪断时，固定 1s 会让它们在同一秒集体重连，容易把刚恢复的
        服务端二次打挂；抖动错开各连接，退避则给服务端留出恢复时间。
        """
        attempt = self._reconnect_attempts
        self._reconnect_attempts = min(attempt + 1, 16)
        base = min(_RECONNECT_MAX_WAIT_S, _RECONNECT_WAIT_S * (2 ** min(attempt, 8)))
        # 抖动后再夹一次上限，保证退避始终不超过 15 s
        return min(_RECONNECT_MAX_WAIT_S, base * random.uniform(0.75, 1.25))

    def _next_send_delay_s(self) -> float:
        cfg = self.group.send
        if cfg.mode == "fixed":
            return cfg.intervalMs / 1000.0
        if cfg.mode == "random":
            lo, hi = sorted((cfg.randomMinMs, cfg.randomMaxMs))
            return random.uniform(lo, hi) / 1000.0
        if cfg.mode == "burst":
            return 0.0  # 由 _burst_left 控制节奏
        return 0.0

    # ---------------- 主循环 ----------------

    def run(self) -> None:
        self._emit("info", text=f"线程启动，目标 {self.group.host}:{self.group.port}")
        if self.group.send.startDelayMs > 0:
            if self._sleep_interruptible(self.group.send.startDelayMs / 1000.0):
                self._finish()
                return

        while not self._stop_event.is_set():
            if self._sync_cancelled():
                break
            # 0. 再次触发：清零本轮计数，从第一条模板重新开始（连接不动）
            if self._restart.is_set() and not self.draining.is_set():
                self._restart.clear()
                self._sent_total = 0
                self._burst_left = 0
                self._template_idx = 0
                self._group_ends.clear()
                self.stats.timings.reset_round()
                self._group_wait_until = 0.0
                self._next_send_at = time.monotonic()
                total = self._send_limit()
                self._emit("info", text="再次触发：本轮计数清零，重新开始发送"
                           + (f"（总量 {total} 条）" if total else "（无限）"))

            if self._sock is None:
                self._sock = self._connect()
                if self._sock is None:
                    if not self.group.autoReconnect:
                        break
                    if self._sleep_interruptible(self._reconnect_wait()):
                        break
                    continue
                self._reconnect_attempts = 0  # 连上即复位退避
                self._next_send_at = time.monotonic()

            # 1. 超时扫描（队头最老 pending）
            self._check_timeouts()

            # 2. 接收
            try:
                data = self._sock.recv(65536)
            except socket.timeout:
                data = None
            except OSError as exc:
                self._disconnect(f"接收异常: {exc}")
                if not self.group.autoReconnect:
                    break
                if self._sleep_interruptible(self._reconnect_wait()):
                    break
                continue
            if data == b"":
                self._disconnect("对端关闭连接")
                if not self.group.autoReconnect:
                    break
                if self._sleep_interruptible(self._reconnect_wait()):
                    break
                continue
            if data:
                self._check_timeouts()
                self._ingest(data)

            # 3. 发送
            self._pump_send()

        self._disconnect("停止")
        self._finish()

    def _check_timeouts(self) -> None:
        if not self._pending:
            return
        now = time.monotonic()
        while self._pending:
            seq, sent_ts = self._pending[0]
            timeout = self._rule(seq).get("timeout") or self.group.response.timeoutMs
            if now - sent_ts < timeout / 1000.0:
                break
            self._pending.popleft()
            self.stats.timeouts += 1
            self._settle(seq, "timeout", (now - sent_ts) * 1000, now)
            self._emit("timeout", seq=seq,
                       text=f"等待回复超时 {timeout}ms")

    def _pump_send(self) -> None:
        cfg = self.group.send

        if self._stop_event.is_set():
            return
        if self.draining.is_set():
            if self._pending:
                return
            size = max(1, len(self.group.protocol.templates))
            if self._template_idx % size == 0 or self.round_done():
                self.stop()
                return

        # 收尾期间不再接受手动插发
        if self._manual.is_set() and not self.draining.is_set():
            self._manual.clear()
            self._send_batch(1)
            return

        if cfg.mode == "manual":
            return

        if self.round_done():
            return  # 达到总量，转为只收不发

        if cfg.mode == "lockstep":
            # 一问一答：上一条还没被回复（或没被超时清账）就不发下一条。
            # pending 在收到 result/BUSY/FQF 或超时时出队，因此这一句同时覆盖三种释放条件。
            if self._pending or time.monotonic() < self._group_wait_until:
                return
            if self.cohort and self._template_idx % max(1, len(self.group.protocol.templates)) == 0:
                if not self.cohort.release():
                    if not self._stop_event.is_set() and not self.draining.is_set():
                        self._emit("error", text="同步等待超时或已取消，停止同步发送")
                    self.draining.set()
                    self.stop()
                    return
                if not self.cohort.repeat:
                    self.cohort = None
                if self.draining.is_set() or self._stop_event.is_set():
                    return
            self._send_batch(1)
            return

        now = time.monotonic()

        if cfg.mode == "burst":
            if self._burst_left > 0:
                self._send_batch(1)
                self._burst_left -= 1
                return
            if now < self._next_send_at:
                return
            self._burst_left = cfg.burstCount
            self._next_send_at = now + cfg.burstEveryMs / 1000.0
            return

        if now < self._next_send_at:
            return
        coalesce = max(1, self.group.framing.coalesceN)
        self._send_batch(coalesce)
        self._next_send_at = time.monotonic() + self._next_send_delay_s()

    def _finish(self) -> None:
        if self.cohort:
            self.cohort.cancel()
        # 停止时未回复的 pending 全部按超时计（仍待回包的一并显式清账）
        while self._pending:
            seq, sent_ts = self._pending.popleft()
            now = time.monotonic()
            self._settle(seq, "timeout", (now - sent_ts) * 1000, now)
            self.stats.timeouts += 1
            self._emit("timeout", seq=seq, text="连接停止，未回复计为超时")
        self.stats.connected = False
        self._emit("info", text="线程退出")
