"""按当前路线与查询日期生成检测、缺站及疑似重复触发明细。仅使用本地事务快照。"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Finding:
    kind: str
    station: str
    streams: tuple[str, ...]
    at: float
    code: str
    verdict: str
    note: str
    cycles: tuple[str, ...] = ()

    def matches(self, kind):
        if kind == "NG 检测":
            return len(self.cycles) == 1 and self.verdict == "NG"
        if kind == "无条码 NG":
            return self.kind == "无条码" and self.verdict == "NG"
        if kind == "判定冲突":
            return self.kind == "疑似重复触发" and "判定冲突" in self.note
        return not kind or self.kind == kind


@dataclass
class Trace:
    items: list[Finding] = field(default_factory=list)
    counts: Counter = field(default_factory=Counter)
    stations: dict[str, Counter] = field(default_factory=lambda: defaultdict(Counter))
    repeated: set[str] = field(default_factory=set)

    def add(self, item):
        self.items.append(item)
        for group in (self.counts, self.stations[item.station]):
            group[item.kind] += 1
            if item.matches("无条码 NG"):
                group["无条码 NG"] += 1
                group["NG 检测"] += 1

    def gaps(self, piece, route, seen):
        if piece.gaps:
            self.counts["缺站工件"] += 1
        for i in (*piece.gaps, *piece.pending):
            station = route[i]
            keys = tuple(k for k in station.keys if k not in seen)
            kind = "缺站" if i in piece.gaps else "待同步"
            partial = "工位流程不完整 · " if len(keys) < len(station.keys) else ""
            self.add(Finding(kind, station.name, keys, piece.at, piece.code, "—", partial + piece.hint))
        if piece.state in ("工位未齐", "疑似剔除"):
            last = max(i for i, cell in enumerate(piece.cells) if cell != "—")
            station = route[last + (piece.state == "疑似剔除")]
            missing = tuple(k for k in station.keys if k not in seen)
            self.add(Finding(piece.state, station.name, missing, piece.at, piece.code, "—", piece.hint))

    def scan(self, con, route, query, repeat_ms):
        for stage in route:
            for key in stage.keys:
                self._stream(con, stage.name, key, query.start, query.end, repeat_ms)
        self.items.sort(key=lambda item: item.at, reverse=True)

    def _stream(self, con, station, key, start, end, repeat_ms):
        bounds = key, start, end
        for table in ("event", "unidentified"):
            for verdict, total in con.execute(
                    f"SELECT verdict,count(*) FROM {table} WHERE stream=? AND at>=? AND at<? GROUP BY verdict",
                    bounds):
                for group in (self.stations[station], self.counts):
                    group["检测次数"] += total
                    group[verdict] += total
        for at, code, cycle in con.execute(
                """SELECT at,code,cycle FROM event WHERE stream=? AND at>=? AND at<? AND verdict='NG'""",
                bounds):
            self.add(Finding("NG 检测", station, (key,), at, code, "NG", "有条码 NG", (cycle,)))

        def compare(old, current):
            at, code, cycle, verdict = current
            if not old or not repeat_ms or at < start or code != old[1]:
                return
            delta = round(at * 1000) - round(old[0] * 1000)
            if not 0 <= delta <= repeat_ms:
                return
            # 两条空码之间只要存在有条码周期，就不能按连续空码提示。
            if not code and con.execute(
                    "SELECT 1 FROM event WHERE stream=? AND at BETWEEN ? AND ? LIMIT 1",
                    (key, old[0], at)).fetchone():
                return
            if code:
                self.repeated.add(code)
            subject = "同条码" if code else "连续无条码"
            effect = "判定冲突" if {old[3], verdict} == {"OK", "NG"} else "请核对触发与条码下发"
            note = f"{subject} · {delta} ms · {old[3]} → {verdict} · {effect}"
            self.add(Finding("疑似重复触发", station, (key,), at, code, verdict, note, (old[2], cycle)))

        # 带入起始时间之前一个阈值窗口，跨午夜重复只归属后一次的检测日期。
        window = key, start - repeat_ms / 1000, end
        previous = None
        for record in con.execute(
                """SELECT at,'' AS code,cycle,verdict FROM unidentified
                   WHERE stream=? AND at>=? AND at<? ORDER BY at,cycle""", window):
            if record[0] >= start:
                self.add(Finding("无条码", station, (key,), record[0], "", record[3],
                                 "未关联工件 · 请核对条码下发", (record[2],)))
            compare(previous, record)
            previous = record
        if not repeat_ms:
            return
        previous = None
        # 仅多周期条码参与比较，单次检测不读取原始字段。
        for record in con.execute(
                """SELECT e.at,e.code,e.cycle,e.verdict FROM summary s JOIN event e
                   ON s.stream=e.stream AND s.code=e.code
                   WHERE s.stream=? AND s.cycles>1 AND e.at>=? AND e.at<?
                   ORDER BY e.code,e.at,e.cycle""", window):
            compare(previous, record)
            previous = record
