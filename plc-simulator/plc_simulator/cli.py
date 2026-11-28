# -*- coding: utf-8 -*-
"""CLI 入口：场景文件驱动，无需 PySide6，适合无人值守长测。

用法示例：
    python -m plc_simulator.cli --scenario scenarios/example.json --duration 300
    python -m plc_simulator.cli --scenario s.json --csv result.csv --quiet
"""

from __future__ import annotations

import argparse
import signal
import sys
import time
from pathlib import Path

from . import version_text
from .core import (Event, SimEngine, default_scenario, export_events_csv,
                   load_scenario, save_scenario)


def _fmt_time(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts)) + f".{int(ts * 1000) % 1000:03d}"


def _color_for(kind: str) -> str:
    return {
        "send": "", "result": "\033[32m", "busy": "\033[33m",
        "fqf": "\033[31m", "timeout": "\033[31m", "error": "\033[31m",
        "conn": "\033[36m", "disconn": "\033[35m", "ready": "\033[90m",
        "info": "\033[90m",
    }.get(kind, "")


def _print_event(ev: Event) -> None:
    color = _color_for(ev.kind)
    lat = f" lat={ev.latency_ms:.0f}ms" if ev.latency_ms >= 0 else ""
    seq = f" seq={ev.seq}" if ev.seq >= 0 else ""
    line = (f"[{_fmt_time(ev.ts)}] {ev.conn:<16} {ev.kind:<8}{seq}{lat}  {ev.text}")
    reset = "\033[0m" if color else ""
    print(f"{color}{line}{reset}")


def _print_summary(engine: SimEngine) -> None:
    """打印逐连接汇总。已停止的组用引擎冻结的最后一轮统计（否则收尾时会打印「无运行数据」）。"""
    groups = engine.groups()
    rows: list[tuple[str, str, dict]] = []
    for index, snaps in sorted(engine.stats_snapshot().items()):
        if index >= len(groups):
            continue
        g = groups[index]
        for j, s in enumerate(snaps):
            rows.append((g.name, f"{g.name}#{j}", s))
    if not rows:
        print("无运行数据")
        return
    print("\n===== 汇总 =====")
    header = (f"{'连接':<18}{'已发':>8}{'结果':>8}{'BUSY':>8}{'FQF':>8}"
              f"{'超时':>8}{'丢帧率':>9}{'平均ms':>9}{'P95ms':>9}{'最大ms':>9}")
    print(header)
    total_sent = total_drop = 0
    frozen = False
    for _group, conn, s in rows:
        frozen = frozen or bool(s.get("stopped"))
        total_sent += s["sent"]
        total_drop += s["dropped"]
        print(f"{conn:<18}{s['sent']:>8}{s['results']:>8}{s['busy_dropped']:>8}"
              f"{s['fqf_dropped']:>8}{s['timeouts']:>8}{s['drop_rate']:>8.2f}%"
              f"{s['lat_avg']:>9.1f}{s['lat_p95']:>9.1f}{s['lat_max']:>9.1f}")
    rate = (total_drop / total_sent * 100.0) if total_sent else 0.0
    print(f"{'总计':<18}{total_sent:>8}  丢帧 {total_drop} 条，丢帧率 {rate:.2f}%")
    if frozen:
        print("（含已停止的组：显示停止那一刻的最终统计）")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="plc-simulator",
        description="模拟多 PLC 客户端对 VisionFlowMaster 做 TCP 并发压测")
    parser.add_argument("--scenario", "-s", help="场景文件路径（JSON）")
    parser.add_argument("--version", "-V", action="version",
                        version="plc-simulator " + version_text(),
                        help="打印版本与构建时间后退出")
    parser.add_argument("--make-example", metavar="PATH",
                        help="生成示例场景文件后退出")
    parser.add_argument("--duration", type=float, default=0,
                        help="运行秒数，0 表示一直运行到 Ctrl+C")
    parser.add_argument("--csv", help="结束后导出事件 CSV 路径")
    parser.add_argument("--quiet", action="store_true", help="不逐条打印事件")
    parser.add_argument("--summary-interval", type=float, default=10.0,
                        help="每 N 秒打印一次汇总（0=关闭）")
    args = parser.parse_args(argv)

    if args.make_example:
        path = Path(args.make_example)
        save_scenario(default_scenario(), path)
        print(f"示例场景已生成: {path}")
        return 0

    if not args.scenario:
        parser.error("需要 --scenario 或 --make-example")

    scenario = load_scenario(args.scenario)
    if not scenario.groups:
        print("场景中没有任何连接组")
        return 1

    engine = SimEngine()
    engine.load_scenario(scenario)
    # 与 GUI 的「启动全部」一致：只启动启用的组。
    # 全部停用视为配置错误直接退出，避免命令行静默一句不发。
    targets = [i for i, g in enumerate(scenario.groups) if g.enabled]
    if not targets:
        print("场景中没有启用的组（enabled 全为 false），请至少启用一个组")
        return 1
    skipped = len(scenario.groups) - len(targets)
    print(f"{version_text()}  场景 [{scenario.name}] 共 {len(scenario.groups)} 组"
          + (f"（跳过 {skipped} 个未启用组）" if skipped else "")
          + "，开始启动……")
    for i in targets:
        engine.start_group(i)

    stop_flag = {"stop": False}

    def _on_sigint(_sig, _frame):
        stop_flag["stop"] = True

    signal.signal(signal.SIGINT, _on_sigint)

    start_ts = time.time()
    last_summary = start_ts
    collected: list[Event] = []

    try:
        while not stop_flag["stop"]:
            if args.duration and (time.time() - start_ts) >= args.duration:
                break
            try:
                ev = engine.events.get(timeout=0.2)
            except Exception:
                ev = None
            batch = [ev] if ev is not None else []
            while True:
                try:
                    batch.append(engine.events.get_nowait())
                except Exception:
                    break
            for e in batch:
                collected.append(e)
                if not args.quiet:
                    _print_event(e)
            now = time.time()
            if (args.summary_interval > 0
                    and now - last_summary >= args.summary_interval):
                _print_summary(engine)
                last_summary = now
            if engine.running_workers() == 0:
                print("全部连接已退出（autoReconnect=false 且连接失败/断开）")
                break
    finally:
        engine.stop_all()

    _print_summary(engine)
    if args.csv:
        count = export_events_csv(collected, args.csv)
        print(f"事件已导出: {args.csv}（{count} 条）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
