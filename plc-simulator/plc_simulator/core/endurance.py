"""GUI event stream and asynchronous, rotating endurance logs."""
import csv
import html
import shutil
import queue
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from .timing import HEADERS, timing_rows
from .stats import export_stats_csv


class EventBus(queue.Queue):
    def __init__(self, capacity=20000):
        super().__init__(capacity)
        self.lost = 0
        self.archive = None
        self.strict = False

    def put(self, item, block=True, timeout=None):
        archive = self.archive
        if archive and not archive.error:
            archive.submit(item)
        try:
            super().put(item, False)
        except queue.Full:
            self.lost += 1


class Archive(threading.Thread):
    def __init__(self, root, slow):
        super().__init__(daemon=False)
        self.path = Path(root) / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self.slow = slow
        self.events = queue.Queue(20000)
        self.done = threading.Event()
        self.lost = 0
        self.error = ""
        self.rows = []

    def submit(self, event):
        try:
            self.events.put_nowait(event)
        except queue.Full:
            self.lost += 1

    def close_run(self, rows):
        self.rows = rows
        self.done.set()

    def run(self):
        try:
            self.path.mkdir(parents=True)
            if shutil.disk_usage(self.path).free < 256 * 1024**2:
                raise OSError("日志盘可用空间不足 256 MiB")
            with (self.path / "分钟趋势.csv").open("w", encoding="utf-8-sig", newline="") as f:
                trend = csv.writer(f)
                trend.writerow(("分钟", "连接", "发送", "有效回复", "平均ms", "最大ms", "慢回复", "超时", "拒绝", "未匹配", "正常组"))
                self.write_events(trend)
            export_stats_csv(self.rows, self.path / "统计.csv")
            with (self.path / "耗时.csv").open("w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(HEADERS)
                writer.writerows(timing_rows(self.rows))
            self.report()
            (self.path / "记录状态.txt").write_text(f"写入队列丢失事件 {self.lost}", encoding="utf8")
        except Exception as exc:
            self.error = str(exc)

    def report(self):
        def row(values, cell="td"):
            return "<tr>" + "".join(f"<{cell}>{html.escape(str(v))}</{cell}>" for v in values) + "</tr>"
        summary = "".join(row(values) for values in timing_rows(self.rows))
        page = f"""<!doctype html><meta charset="utf-8"><title>PLC 长测报告</title>
<style>body{{font:15px system-ui;color:#163349;margin:4%}}table{{border-collapse:collapse}}
td,th{{padding:9px 12px;text-align:right;border-bottom:1px solid #cedce6}}th{{background:#e4f1f4}}
td:first-child{{text-align:left}}a{{color:#00686a}}</style><h1>PLC 长测报告</h1>
<p>{self.path.name} · 日志漏记 {self.lost} 条 · 慢回复阈值 {self.slow} ms（0 关闭）</p>
<p>仅正常通信样本参与耗时，业务 NG 也属于正常回复。分位数取最近 2048 次。</p>
<p><a href="分钟趋势.csv">分钟趋势</a>　<a href="统计.csv">连接统计</a>　<a href="耗时.csv">耗时明细</a></p>
<table>{row(HEADERS, 'th')}{summary}</table>"""
        (self.path / "报告.html").write_text(page, encoding="utf8")

    def write_events(self, trend):
        minute = ""
        buckets = {}
        def save_minute():
            for label, data in buckets.items():
                sent, ok, total, maximum, *rest = data
                trend.writerow((minute, label, sent, ok, round(total/max(1, ok), 2),
                                round(maximum, 2), *rest))
            buckets.clear()
        recent = deque(maxlen=10000)
        tail = 0
        streams = {}
        flush = time.monotonic()
        def write(kind, hour, row):
            current = streams.get(kind)
            if not current or current[0] != hour:
                if current:
                    current[1].close()
                path = self.path / f"{kind}-{hour}.csv"
                new = not path.exists()
                f = path.open("a", encoding="utf-8-sig", newline="")
                writer = csv.writer(f)
                streams[kind] = (hour, f, writer)
                if new:
                    writer.writerow(("时间", "连接", "类型", "序号", "耗时ms", "字节", "摘要"))
            streams[kind][2].writerow(row)
        try:
            while not self.done.is_set() or not self.events.empty():
                if time.monotonic()-flush >= 1:
                    for _, f, _ in streams.values():
                        f.flush()
                    flush = time.monotonic()
                try:
                    e = self.events.get(timeout=.2)
                except queue.Empty:
                    continue
                dt = datetime.fromtimestamp(e.ts)
                hour = dt.strftime("%Y%m%d-%H")
                stamp = dt.strftime("%Y-%m-%d %H:%M")
                if stamp != minute:
                    save_minute()
                    minute = stamp
                    if shutil.disk_usage(self.path).free < 256 * 1024**2:
                        raise OSError("可用空间低于 256 MiB，已停止写入")
                b = buckets.setdefault(e.conn, [0]*9)
                if e.kind == "send":
                    b[0] += 1
                elif e.kind == "result":
                    b[1] += 1
                    b[2] += e.latency_ms
                    b[3] = max(b[3], e.latency_ms)
                    b[4] += int(bool(self.slow) and e.latency_ms >= self.slow)
                elif e.kind == "timeout":
                    b[5] += 1
                elif e.kind in ("busy", "fqf"):
                    b[6] += 1
                elif e.kind == "unmatched":
                    b[7] += 1
                elif e.kind == "cycle" and e.text.endswith("· result"):
                    b[8] += 1
                def safe(s):
                    return "'" + s if s.lstrip().startswith(("=", "+", "-", "@")) else s
                row = (dt.isoformat(timespec="milliseconds"), safe(e.conn), e.kind, e.seq,
                       round(e.latency_ms, 2), e.size, safe(e.text))
                write("通信", hour, row)
                bad = e.kind in ("timeout", "busy", "fqf", "error", "unmatched") or (
                    e.kind == "disconn" and e.text != "停止") or (
                    e.kind == "result" and self.slow and e.latency_ms >= self.slow)
                if bad:
                    write("异常", hour, row)
                    for ts, prev in recent:
                        if ts >= e.ts-30:
                            write("上下文", hour, prev)
                    recent.clear()
                    tail = e.ts + 30
                if e.ts <= tail:
                    write("上下文", hour, row)
                else:
                    recent.append((e.ts, row))
        finally:
            for _, f, _ in streams.values():
                f.close()
            save_minute()
