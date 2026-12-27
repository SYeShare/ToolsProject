"""生产路线及判定。纯数据层不访问工控机，也不依赖 Qt。"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
import json
import ntpath
import os
from pathlib import Path
from uuid import uuid4


def new_id() -> str:
    return uuid4().hex


def project_root(folder: str) -> str:
    path = os.path.normpath(folder.strip().strip('"'))
    return os.path.dirname(path) if os.path.basename(path).lower() == "csv" else path


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    folder: str


@dataclass(frozen=True)
class Binding:
    source: str
    flow: str
    barcode: str

    def key(self, src: Source) -> str:
        # 目录或读码规则改变后重新索引，禁止把旧列误当作新条码。
        parts = [ntpath.normcase(ntpath.normpath(src.folder)), self.flow, self.barcode]
        return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


@dataclass
class Station:
    id: str
    name: str
    bindings: list[Binding] = field(default_factory=list)
    enabled: bool = True


@dataclass(frozen=True)
class Stage:
    name: str
    keys: tuple[str, ...]
    seconds: int = 0


def pair(a: Station, b: Station) -> str:
    return a.id + ">" + b.id


@dataclass
class Settings:
    sources: list[Source] = field(default_factory=list)
    stations: list[Station] = field(default_factory=list)
    timeouts: dict[str, int] = field(default_factory=dict)
    infer: bool = False
    interval: int = 5
    since: str = field(default_factory=lambda: (date.today() - timedelta(days=1)).isoformat())
    tray: bool = False
    autorun: bool = False
    schema: int = 1
    repeat_ms: int = 2000

    def active(self):
        return [s for s in self.stations if s.enabled]

    def streams(self) -> dict[str, tuple[Source, Binding]]:
        sources = {s.id: s for s in self.sources}
        return {b.key(sources[b.source]): (sources[b.source], b)
                for s in self.active() for b in s.bindings}

    def route(self) -> list[Stage]:
        sources = {s.id: s for s in self.sources}
        stations = self.active()
        result = []
        for i, station in enumerate(stations):
            seconds = 0
            if self.infer and i + 1 < len(stations):
                seconds = self.timeouts.get(pair(station, stations[i + 1]), 0)
            keys = tuple(b.key(sources[b.source]) for b in station.bindings)
            result.append(Stage(station.name, keys, seconds))
        return result

    def validate(self):
        if self.schema != 1 or not 2 <= self.interval <= 3600:
            raise ValueError("配置版本或采集间隔无效")
        if type(self.repeat_ms) is not int or not 0 <= self.repeat_ms <= 3600000:
            raise ValueError("重复触发阈值应为 0 至 3600 秒")
        date.fromisoformat(self.since)
        if any(not isinstance(t, int) or not 0 <= t <= 604800 for t in self.timeouts.values()):
            raise ValueError("区间超时需设为 0 到 604800 秒")
        ids = {s.id for s in self.sources}
        if (len(ids) != len(self.sources)
                or len({ntpath.normcase(s.folder) for s in self.sources}) != len(ids)
                or len({s.name for s in self.sources}) != len(ids)):
            raise ValueError("数据源名称和工程目录均需唯一")
        for s in self.sources:
            if not s.name or not s.id or not os.path.isabs(s.folder):
                raise ValueError("请填写数据源名称及本地绝对路径或 UNC 工程目录")
            if os.name == "nt" and (not ntpath.splitdrive(s.folder)[0]
                                    or s.folder.startswith(("\\\\?\\", "\\\\.\\"))):
                raise ValueError("请使用普通盘符路径或 Windows 共享路径")
        if (len({s.name for s in self.stations}) != len(self.stations)
                or len({s.id for s in self.stations}) != len(self.stations)):
            raise ValueError("工位名称或编号重复")
        if not self.active():
            raise ValueError("请至少启用一个工位")
        used = set()
        for station in self.stations:
            if not station.name or not station.id or not station.bindings:
                raise ValueError("每个工位都需要名称和检测流程")
            for b in station.bindings:
                if b.source not in ids:
                    raise ValueError(f"{station.name} 仍绑定已移除的数据源，请先调整流程")
                if not b.flow.strip() or not b.barcode.strip():
                    raise ValueError(f"{station.name} 请选择流程和条码列")
                if station.enabled:
                    if (b.source, b.flow) in used:
                        raise ValueError(f"同一数据源的「{b.flow}」只能绑定一次")
                    used.add((b.source, b.flow))

    @classmethod
    def load(cls, file: Path) -> Settings:
        if not file.exists():
            return cls()
        data = json.loads(file.read_text(encoding="utf-8-sig"))
        data["sources"] = [Source(**s) for s in data["sources"]]
        for row in data["stations"]:
            row["bindings"] = [Binding(**b) for b in row["bindings"]]
        data["stations"] = [Station(**row) for row in data["stations"]]
        settings = cls(**data)
        settings.validate()
        return settings

    def save(self, file: Path):
        self.validate()
        temp = file.with_suffix(".tmp")
        with temp.open("w", encoding="utf-8") as handle:
            json.dump(asdict(self), handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, file)


@dataclass(frozen=True)
class Health:
    scanned: float = 0
    problem: str = "等待首次采集"
    added: int = 0
    filename: str = ""
    kind: str = ""
    changed: bool = False

    def ready(self, now: float, interval: int) -> bool:
        return not self.problem and 0 <= now - self.scanned <= max(20, interval * 3)


@dataclass(frozen=True)
class Seen:
    verdict: str
    at: float
    cycles: int = 1


@dataclass(frozen=True)
class Piece:
    code: str
    at: float
    cells: tuple[str, ...]
    quality: str
    state: str
    hint: str
    repeated: bool
    gaps: tuple[int, ...] = ()
    pending: tuple[int, ...] = ()


def verdict(values) -> str:
    if "NG" in values:
        return "NG"
    return "OK" if values and all(v == "OK" for v in values) else "NA"


def summarize(code: str, seen: dict[str, Seen], route: list[Stage],
              healthy: dict[str, float], synced: set[str] | None = None) -> Piece:
    """只比较最后完整工位和下一站的成功采集时间。任何后站来件都能撤销推断。"""
    cells, partial = [], []
    last = -1
    for i, station in enumerate(route):
        present = [seen[k].verdict for k in station.keys if k in seen]
        incomplete = len(present) != len(station.keys)
        partial.append(incomplete)
        if present:
            last = i
        cells.append(("部分NG" if "NG" in present else "部分") if present and incomplete
                     else verdict(present) if present else "—")
    if last < 0:
        raise ValueError("记录未匹配当前工位")
    quality = ("NG" if any(s.verdict == "NG" for s in seen.values()) else
               "待定" if any(partial) else verdict(cells))
    state, hint = "已到齐", "各工位均有记录"
    gaps, pending = [], []
    for i in range(last):
        if partial[i]:
            missing = set(route[i].keys).difference(seen)
            if synced is not None and not missing.issubset(synced):
                pending.append(i)
            else:
                gaps.append(i)
    if gaps or pending:
        state = "缺站记录" if gaps else "待同步"
        notes = []
        if gaps:
            notes.append("缺记录：" + "、".join(route[i].name for i in gaps))
        if pending:
            notes.append("待同步：" + "、".join(route[i].name for i in pending))
        hint = " · ".join(notes) + "，已有后续工位数据"
    elif partial[last]:
        state, hint = "工位未齐", f"{route[last].name} 仍有流程未采到"
    elif last + 1 < len(route):
        prev, dest = route[last:last + 2]
        state, hint = "流转中", f"{prev.name} → {dest.name}"
        available = min(healthy.get(k, 0) for k in dest.keys)
        finish = max(seen[k].at for k in prev.keys)
        if not available:
            state = "待同步"
        elif prev.seconds > 0 and available >= finish + prev.seconds:
            state = "疑似剔除"
            hint += f" 超过 {prev.seconds} 秒未见记录，仅为推断"
    return Piece(code, max(s.at for s in seen.values()), tuple(cells), quality, state,
                 hint, any(s.cycles > 1 for s in seen.values()), tuple(gaps), tuple(pending))
