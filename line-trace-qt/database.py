"""只在主控机打开 SQLite。文件访问与数据库写事务分开。"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import groupby
import sqlite3

from anomalies import Trace
from domain import Piece, Seen, Stage, summarize

SCHEMA = """
CREATE TABLE IF NOT EXISTS event(
    stream TEXT NOT NULL, cycle TEXT NOT NULL, code TEXT NOT NULL,
    at REAL NOT NULL, verdict TEXT NOT NULL, fields TEXT NOT NULL, filename TEXT NOT NULL,
    PRIMARY KEY(stream, cycle)
);
CREATE INDEX IF NOT EXISTS event_code ON event(code,at);
CREATE INDEX IF NOT EXISTS event_at ON event(at,code);
CREATE INDEX IF NOT EXISTS event_stream_at ON event(stream,at,verdict);
CREATE INDEX IF NOT EXISTS event_stream_code ON event(stream,code,at);
CREATE TABLE IF NOT EXISTS unidentified(
    stream TEXT NOT NULL, cycle TEXT NOT NULL, code TEXT NOT NULL,
    at REAL NOT NULL, verdict TEXT NOT NULL, fields TEXT NOT NULL,
    filename TEXT NOT NULL, line_no INTEGER NOT NULL,
    PRIMARY KEY(stream, cycle)
);
CREATE INDEX IF NOT EXISTS unidentified_at ON unidentified(stream,at);
CREATE TABLE IF NOT EXISTS scan_meta(
    stream TEXT NOT NULL, filename TEXT NOT NULL, offset INTEGER NOT NULL,
    stamp INTEGER NOT NULL, line_no INTEGER NOT NULL, PRIMARY KEY(stream,filename)
);
CREATE TABLE IF NOT EXISTS cursor_state(
    stream TEXT NOT NULL, filename TEXT NOT NULL,
    offset INTEGER, stamp INTEGER, size INTEGER, header TEXT, anchor BLOB, issue TEXT,
    PRIMARY KEY(stream, filename)
);
CREATE TABLE IF NOT EXISTS file_diagnostics(
    stream TEXT NOT NULL, filename TEXT NOT NULL,
    offset INTEGER NOT NULL, stamp INTEGER NOT NULL, rejected INTEGER NOT NULL, latest REAL,
    PRIMARY KEY(stream, filename)
);
CREATE TABLE IF NOT EXISTS summary(
    stream TEXT NOT NULL, code TEXT NOT NULL, at REAL NOT NULL,
    verdict TEXT NOT NULL, cycles INTEGER NOT NULL, PRIMARY KEY(stream, code)
);
CREATE INDEX IF NOT EXISTS by_code ON summary(code);
"""


@contextmanager
def connection(db):
    con = sqlite3.connect(db, timeout=8)
    con.row_factory = sqlite3.Row
    try:
        yield con
    finally:
        con.close()


def initialize(db):
    with connection(db) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)


def commit_records(con, key, filename, batch, cursor, stop, rejected, latest, line_no):
    added = 0
    conflict = ""
    with con:
        for cycle, code, at, result, fields, first_line in batch:
            if stop.is_set():
                raise InterruptedError()
            # 同一绑定、同一周期只有一个采集事实，异常重读也保留首次结果。
            blank = con.execute("SELECT at,verdict FROM unidentified WHERE stream=? AND cycle=?",
                                (key, cycle)).fetchone()
            if blank or not code:
                if blank:
                    duplicate = not code and tuple(blank) == (at, result)
                else:
                    duplicate = False
                    if not con.execute("SELECT 1 FROM event WHERE stream=? AND cycle=?",
                                       (key, cycle)).fetchone():
                        con.execute("INSERT INTO unidentified VALUES(?,?,?,?,?,?,?,?)",
                                    (key, cycle, "", at, result, fields, filename, first_line))
                        continue
                if not duplicate:
                    rejected += int(bool(code))
                    conflict = f"{filename} 周期 {cycle[:50]} 存在矛盾记录，已保留首次结果"
                continue
            inserted = con.execute(
                "INSERT INTO event VALUES(?,?,?,?,?,?,?) ON CONFLICT(stream,cycle) DO NOTHING",
                (key, cycle, code, at, result, fields, filename)).rowcount
            if not inserted:
                old = con.execute("SELECT code,at,verdict FROM event WHERE stream=? AND cycle=?",
                                  (key, cycle)).fetchone()
                if tuple(old) != (code, at, result):
                    # 保留首次事实及异常提示，继续本批的其他检测周期。
                    rejected += 1
                    conflict = f"{filename} 周期 {cycle[:50]} 存在矛盾记录，已保留首次结果"
                continue
            added += 1
            con.execute("""
                INSERT INTO summary VALUES(?,?,?,?,1)
                ON CONFLICT(stream,code) DO UPDATE SET
                  at=max(at,excluded.at), cycles=cycles+1,
                  verdict=CASE WHEN 'NG' IN (verdict,excluded.verdict) THEN 'NG'
                               WHEN 'NA' IN (verdict,excluded.verdict) THEN 'NA'
                               ELSE 'OK' END
                """, (key, code, at, result))
        if stop.is_set():
            raise InterruptedError()
        con.execute("INSERT OR REPLACE INTO cursor_state VALUES(?,?,?,?,?,?,?,?)",
                    (key, filename, *cursor[:-1], conflict or cursor[-1]))
        con.execute("INSERT OR REPLACE INTO scan_meta VALUES(?,?,?,?,?)",
                    (key, filename, cursor[0], cursor[1], line_no))
        con.execute("INSERT OR REPLACE INTO file_diagnostics VALUES(?,?,?,?,?,?)",
                    (key, filename, cursor[0], cursor[1], rejected, latest))
    return added, conflict


@dataclass(frozen=True)
class Query:
    start: float
    end: float
    search: str = ""
    quality: str = ""
    status: str = ""
    station: int = -1
    value: str = ""


@dataclass(frozen=True)
class Totals:
    valid: int = 0
    rejected: int = 0
    latest: float = 0


@dataclass
class Report:
    rows: list[Piece]
    stations: list[Counter]
    counts: Counter
    waiting: bool = False
    totals: dict[str, Totals] = field(default_factory=dict)
    available_dates: tuple[float, float] | None = None
    trace: Trace = field(default_factory=Trace)


def report(db, route: list[Stage], healthy: dict[str, float], query: Query,
           repeat_ms=2000, synced=None) -> Report:
    """按日期找出涉及的条码，再取完整链条，跨夜在制品不切断。"""
    result = Report([], [Counter() for _ in route], Counter())
    keys = [k for station in route for k in station.keys]
    if not keys:
        return result
    marks = ",".join("?" for _ in keys)
    # 不限日期时直接读按条码汇总的数据，避免每次刷新都回查全部检测明细。
    sql = f"SELECT code,stream,at,verdict,cycles FROM summary WHERE stream IN ({marks})"
    args = [*keys]
    if (query.start, query.end) != (-1e15, 1e15):
        sql += f""" AND code IN (
            SELECT code FROM event WHERE at>=? AND at<? AND stream IN ({marks}))"""
        args.extend([query.start, query.end, *keys])
    with connection(db) as con:
        con.execute("BEGIN")
        # 有效数来自已去重周期。诊断数独立于日期、质量和条码筛选，断线时也保留。
        valid = {key: (count, at) for key, count, at in con.execute(
            f"SELECT stream,sum(cycles),max(at) FROM summary WHERE stream IN ({marks}) GROUP BY stream", keys)}
        skipped = {key: (count, at) for key, count, at in con.execute(
            f"""SELECT d.stream,sum(d.rejected),max(d.latest) FROM file_diagnostics d
                JOIN cursor_state c USING(stream,filename,offset,stamp)
                WHERE d.stream IN ({marks}) GROUP BY d.stream""", keys)}
        for key in keys:
            count, at = valid.get(key, (0, None))
            bad, last = skipped.get(key, (0, None))
            result.totals[key] = Totals(count, bad, max(at or 0, last or 0))
        stream = con.execute(sql + " ORDER BY code", args)
        for code, records in groupby(stream, key=lambda r: r["code"]):
            seen = {r["stream"]: Seen(r["verdict"], r["at"], r["cycles"]) for r in records}
            piece = summarize(code, seen, route, healthy, synced)
            result.trace.gaps(piece, route, seen)
            if query.search and query.search not in code:
                continue
            # 筛选“疑似剔除”时也要在后台重新计算尚未超时的工件。
            if piece.state == "流转中":
                result.waiting = True
            if query.quality and query.quality != piece.quality:
                continue
            if query.status and query.status != piece.state:
                continue
            if query.station >= 0:
                cell = piece.cells[query.station]
                if query.value and cell != query.value:
                    continue
                if not query.value and cell == "—":
                    continue
            result.rows.append(piece)
            result.counts[piece.quality] += 1
            result.counts[piece.state] += 1
            for counter, cell in zip(result.stations, piece.cells):
                counter[cell] += 1
        result.trace.scan(con, route, query, repeat_ms)
        if not result.rows and valid and (query.start, query.end) != (-1e15, 1e15):
            # 仅日期范围没有任何有效周期时提示日期问题，避免误导其他筛选条件无匹配的用户。
            hit = con.execute(f"""SELECT 1 FROM event WHERE at>=? AND at<?
                                 AND stream IN ({marks}) LIMIT 1""",
                              (query.start, query.end, *keys)).fetchone()
            if not hit:
                result.available_dates = tuple(con.execute(
                    f"SELECT min(at),max(at) FROM event WHERE stream IN ({marks})", keys).fetchone())
    result.rows.sort(key=lambda p: p.at, reverse=True)
    return result


def finding_details(db, item, route):
    if not item.cycles:
        return details(db, item.code, route)
    table = "event" if item.code else "unidentified"
    key = item.streams[0]
    with connection(db) as con:
        rows = [con.execute(f"SELECT * FROM {table} WHERE stream=? AND cycle=?",
                            (key, cycle)).fetchone() for cycle in item.cycles]
    return [(item.station, key, row) for row in rows if row is not None]


def details(db, code, route):
    with connection(db) as con:
        events = list(con.execute("SELECT * FROM event WHERE code=? ORDER BY at", (code,)))
    return [(s.name, key, e) for s in route for key in s.keys
            for e in events if e["stream"] == key]
