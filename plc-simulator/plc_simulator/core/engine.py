# -*- coding: utf-8 -*-
"""连接组管理：按场景创建/启停 worker，汇聚事件队列与统计快照。"""

from __future__ import annotations

from .endurance import EventBus
import threading
import time

from .connection import ConnectionWorker
from .scenario import GroupConfig, Scenario
from .stats import Event


class SimEngine:
    """持有场景与全部 worker。GUI/CLI 共用。"""

    def __init__(self) -> None:
        self.scenario = Scenario(name="empty", groups=[])
        self.events = EventBus()
        self._workers: dict[int, list[ConnectionWorker]] = {}
        # 停止后冻结的最后一轮统计：index -> (每连接快照, 开始时间, 停止时间)。
        # worker 随停止销毁，若不在这里留一份，压测跑完点「停止」统计表就变空白，
        # 只能事先导出 CSV 才拿得到结果。
        self._frozen: dict[int, tuple[list[dict], float, float]] = {}
        self._started_at: dict[int, float] = {}
        self._lock = threading.Lock()

    # ---------------- 场景管理 ----------------

    def load_scenario(self, scenario: Scenario) -> None:
        """替换场景；运行中的组先停止。"""
        self.stop_all()
        with self._lock:
            self.scenario = scenario
            self._workers.clear()
            self._frozen.clear()
            self._started_at.clear()

    def groups(self) -> list[GroupConfig]:
        return self.scenario.groups

    def add_group(self, group: GroupConfig) -> int:
        """追加组到末尾并返回下标。

        只允许追加：插到中间会让既有 worker 的下标整体错位（worker 按 index 存），
        而按组对象重绑定的成本与风险都不必要——追加后用户仍可拖动排序。
        """
        with self._lock:
            self.scenario.groups.append(group)
            return len(self.scenario.groups) - 1

    # ---------------- 启停 ----------------

    def start_group(self, index: int, cohort=None) -> None:
        with self._lock:
            group = self.scenario.groups[index]
            if index in self._workers and any(w.is_alive() for w in self._workers[index]):
                return  # 已在运行
            workers = [
                ConnectionWorker(group, i, self.events)
                for i in range(max(1, group.connections))
            ]
            self._workers[index] = workers
            self._frozen.pop(index, None)  # 重新开始跑，旧的冻结结果作废
            self._started_at[index] = time.time()
        for w in workers:
            w.cohort = cohort
            w.start()

    def request_group_stop(self, index: int | None = None) -> None:
        """界面异步收尾，重复请求立即停。"""
        with self._lock:
            selected = [w for i, ws in self._workers.items()
                        if index is None or i == index for w in ws]
        for w in selected:
            w.stop_after_group()

    def collect_stopped(self) -> bool:
        with self._lock:
            finished = [i for i, ws in self._workers.items()
                        if any(w.draining.is_set() for w in ws)
                        and not any(w.is_alive() for w in ws)]
        for i in finished:
            self.stop_group(i)
        return bool(finished)

    def stop_group(self, index: int) -> None:
        with self._lock:
            workers = self._workers.get(index, [])
        for w in workers:
            w.stop()
        for w in workers:
            w.join(timeout=2.0)
        self._freeze(index, workers)
        with self._lock:
            self._workers.pop(index, None)

    def stop_all(self) -> None:
        with self._lock:
            snapshot = [w for ws in self._workers.values() for w in ws]
            indexes = list(self._workers.keys())
        for w in snapshot:
            w.stop()
        for w in snapshot:
            w.join(timeout=2.0)
        for index in indexes:
            with self._lock:
                workers = self._workers.get(index, [])
            self._freeze(index, workers)
        with self._lock:
            self._workers.clear()

    def _freeze(self, index: int, workers: list[ConnectionWorker]) -> None:
        """把一组 worker 的最终统计冻结下来（worker 即将销毁）。

        只保留最近一次停止结果；重新启动该组时丢弃。
        """
        if not workers:
            return
        stopped_at = time.time()
        with self._lock:
            started_at = self._started_at.get(index, stopped_at)
        snap = self._snapshot_workers(workers, started_at, stopped_at)
        with self._lock:
            self._frozen[index] = (snap, started_at, stopped_at)

    def is_group_running(self, index: int) -> bool:
        with self._lock:
            workers = self._workers.get(index, [])
        return any(w.is_alive() for w in workers)

    def is_group_done(self, index: int) -> bool:
        """组内全部存活连接都已发满 totalSend（线程活着、只收不发）。

        与 is_group_running 互斥语义：done 一定 running；running 未必 done。
        未限制发送组数（等回复）或条数（其他自动模式）时恒为 False。
        """
        with self._lock:
            workers = self._workers.get(index, [])
        alive = [w for w in workers if w.is_alive()]
        return bool(alive) and all(w.round_done() for w in alive)

    def restart_group(self, index: int) -> bool:
        """对运行中（含已发满 totalSend）的组再次触发一轮：计数清零、连接不断开。

        未运行的组不做启动兜底（返回 False）——启动走 start_group，语义分离。
        """
        with self._lock:
            workers = list(self._workers.get(index, []))
        if not any(w.is_alive() for w in workers):
            return False
        for w in workers:
            w.restart_round()
        return True

    def restart_all(self) -> int:
        """对所有运行中（含已完成）的组再次触发一轮，返回触发的组数。"""
        with self._lock:
            indexes = list(self._workers.keys())
            running = {i for i in indexes
                       if any(w.is_alive() for w in self._workers[i])}
        for i in running:
            self.restart_group(i)
        return len(running)

    def remove_group(self, index: int) -> None:
        """停止并删除组，重排 worker 键。"""
        self.stop_group(index)
        with self._lock:
            del self.scenario.groups[index]
            self._workers = {
                (k if k < index else k - 1): v
                for k, v in self._workers.items() if k != index
            }
            self._frozen = {
                (k if k < index else k - 1): v
                for k, v in self._frozen.items() if k != index
            }
            self._started_at = {
                (k if k < index else k - 1): v
                for k, v in self._started_at.items() if k != index
            }

    def move_group(self, old: int, new: int) -> None:
        """调整组顺序；运行中的 worker 按 group 对象重新绑定到新下标。"""
        with self._lock:
            groups = self.scenario.groups
            if old == new or not (0 <= old < len(groups)) or not (0 <= new < len(groups)):
                return
            before = list(groups)
            groups.insert(new, groups.pop(old))
            index_of = {id(g): i for i, g in enumerate(groups)}
            rebound: dict[int, list[ConnectionWorker]] = {}
            for workers in self._workers.values():
                if not workers:
                    continue
                index = index_of.get(id(workers[0].group))
                if index is not None:
                    rebound[index] = workers
            self._workers = rebound
            # 冻结统计与起始时间同样按下标存，跟着组对象一起搬家
            self._frozen = self._remap_indexes(self._frozen, before, index_of)
            self._started_at = self._remap_indexes(self._started_at, before, index_of)

    @staticmethod
    def _remap_indexes(mapping: dict, before: list[GroupConfig],
                       index_of: dict[int, int]) -> dict:
        remapped = {}
        for index, value in mapping.items():
            if 0 <= index < len(before):
                target = index_of.get(id(before[index]))
                if target is not None:
                    remapped[target] = value
        return remapped

    def running_workers(self) -> int:
        with self._lock:
            return sum(1 for ws in self._workers.values() for w in ws if w.is_alive())

    def manual_send_group(self, index: int) -> None:
        """对运行中的组内全部连接各发一条。"""
        with self._lock:
            workers = self._workers.get(index, [])
        for w in workers:
            w.manual_send()

    # ---------------- 统计 ----------------

    @staticmethod
    def _snapshot_workers(workers: list[ConnectionWorker], started_at: float,
                          stopped_at: float | None) -> list[dict]:
        """按连接名排序取快照，并补上组级运行时段字段。"""
        ordered = sorted(workers, key=lambda w: w.name)
        snap = [w.stats.snapshot() for w in ordered]
        end = stopped_at if stopped_at is not None else time.time()
        for s, w in zip(snap, ordered):
            s["done"] = stopped_at is None and w.is_alive() and w.round_done()
            s["stopped"] = stopped_at is not None
            draining = getattr(w, "draining", None)
            if draining and draining.is_set():
                s["stopping"] = w.is_alive()
                s["stopped"] = not w.is_alive()
            s["started_at"] = started_at
            s["stopped_at"] = stopped_at or 0.0
            s["elapsed"] = max(0.0, end - started_at) if started_at else 0.0
        return snap

    def stats_snapshot(self) -> dict[int, list[dict]]:
        """{group_index: [每连接统计快照]}，顺序与连接编号一致。

        运行中的组取实时值；已停止的组返回冻结的最后一轮结果（标记 stopped=True），
        这样「跑完点停止」不会把结果表清空。
        """
        with self._lock:
            workers_by_group = {k: list(v) for k, v in self._workers.items()}
            frozen = dict(self._frozen)
            started = dict(self._started_at)
        result: dict[int, list[dict]] = {}
        for index, workers in sorted(workers_by_group.items()):
            result[index] = self._snapshot_workers(
                workers, started.get(index, 0.0), None)
        for index, (snap, _start, _stop) in sorted(frozen.items()):
            if index in result:
                continue
            result[index] = [dict(s) for s in snap]
        return result

    def clear_frozen_stats(self) -> None:
        """丢弃已停止组的冻结统计（GUI「清空统计」用；运行中的连接不受影响）。"""
        with self._lock:
            self._frozen.clear()
