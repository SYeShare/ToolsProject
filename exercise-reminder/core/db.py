"""SQLite 存储层。一个文件、四张表，不做 ORM。"""
import sqlite3
from datetime import date, datetime, timedelta

from . import exercises as ex_mod
from .paths import db_path

# 拖动调整写出的记录统一用这个 source，便于合并与统计时剔除
DRAG_SOURCE = "drag"
DRAG_WINDOW = 60          # 秒：这段时间内的连续拖动合并成一条

SCHEMA = """
CREATE TABLE IF NOT EXISTS session(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  day TEXT NOT NULL,
  exercise TEXT NOT NULL,
  sets INTEGER DEFAULT 0,
  reps INTEGER DEFAULT 0,
  seconds INTEGER DEFAULT 0,
  note TEXT DEFAULT '',
  source TEXT DEFAULT 'manual'
);
CREATE INDEX IF NOT EXISTS idx_session_day ON session(day);

CREATE TABLE IF NOT EXISTS reminder_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  day TEXT NOT NULL,
  action TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reminder_day ON reminder_log(day);

CREATE TABLE IF NOT EXISTS daily_self(
  day TEXT PRIMARY KEY,
  score INTEGER,
  note TEXT DEFAULT ''
);
"""


def today_str() -> str:
    return date.today().isoformat()


class Store:
    def __init__(self, path=None):
        self.path = str(path or db_path())
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    # ---------- 记录 ----------
    def add_session(self, exercise, sets=0, reps=0, seconds=0,
                    note="", source="manual", day=None) -> int:
        day = day or today_str()
        cur = self.conn.execute(
            "INSERT INTO session(ts, day, exercise, sets, reps, seconds, note, source)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (datetime.now().isoformat(timespec="seconds"), day, exercise,
             int(sets), int(reps), int(seconds), note, source),
        )
        self.conn.commit()
        return cur.lastrowid

    def sessions(self, day=None):
        day = day or today_str()
        return self.conn.execute(
            "SELECT * FROM session WHERE day=? ORDER BY id DESC", (day,)
        ).fetchall()

    def delete_session(self, sid: int) -> None:
        self.conn.execute("DELETE FROM session WHERE id=?", (sid,))
        self.conn.commit()

    # ---------- 拖动调整 ----------
    @staticmethod
    def _append_note(note, tag: str) -> str:
        note = (note or "").strip()
        return note if tag in note else (f"{note} · {tag}" if note else tag)

    def adjust_code(self, code: str, value: int, window: int = DRAG_WINDOW,
                    day=None) -> dict:
        """把今天某个动作的数值直接调到 value（拖动进度条的落库入口）。

        两种语义分开处理：
          - sum 类（深蹲组数/核心秒数/提踵次数/其余动作）：写一条增量记录，
            window 秒内再次拖动则叠加进同一条，避免一次拖动刷出一堆历史。
          - max 类（静蹲单组秒数）：改写当前持最大值的那条记录，
            下限被第二条记录卡住；只有一条记录且拖到 0 时直接删除。

        返回 {'ok','changed','action','value','delta','merged'}。
        """
        day = day or today_str()
        ex = ex_mod.by_code(code)
        field, rule = ex_mod.goal_field(code)
        if ex is None or not field:
            return {"ok": False, "changed": False, "action": "unknown",
                    "value": value, "delta": 0, "merged": False}

        value = max(0, int(value))
        cur = self.values(day).get(code, 0)
        if value == cur:
            return {"ok": True, "changed": False, "action": "noop",
                    "value": cur, "delta": 0, "merged": False}

        now = datetime.now()
        ts = now.isoformat(timespec="seconds")

        if rule == "max":
            rows = sorted((r for r in self.sessions(day) if r["exercise"] == code),
                          key=lambda r: r[field] or 0, reverse=True)
            if not rows:
                amount = {"sets": 0, "reps": 0, "seconds": 0}
                amount[field] = value
                self.conn.execute(
                    "INSERT INTO session(ts, day, exercise, sets, reps, seconds, note, source)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    (ts, day, code, amount["sets"], amount["reps"], amount["seconds"],
                     "拖动调整", DRAG_SOURCE))
                self.conn.commit()
                return {"ok": True, "changed": True, "action": "add",
                        "value": value, "delta": value - cur, "merged": False}

            top = rows[0]
            if len(rows) == 1 and value == 0:       # 拖到 0 且只有一条：等同于今天没做
                self.conn.execute("DELETE FROM session WHERE id=?", (top["id"],))
                self.conn.commit()
                return {"ok": True, "changed": True, "action": "clear",
                        "value": 0, "delta": -cur, "merged": False}

            floor = (rows[1][field] or 0) if len(rows) > 1 else 0
            if value < floor:                       # 不能拖到低于第二条记录
                value = floor
            if value == cur:
                return {"ok": True, "changed": False, "action": "clamped",
                        "value": cur, "delta": 0, "merged": False, "floor": floor}
            self.conn.execute(
                f"UPDATE session SET {field}=?, note=? WHERE id=?",
                (value, self._append_note(top["note"], "拖动调整"), top["id"]))
            self.conn.commit()
            return {"ok": True, "changed": True, "action": "set",
                    "value": value, "delta": value - cur, "merged": False,
                    "floor": floor}

        # sum 类：增量记录 + 时间窗合并
        delta = value - cur
        last = self.conn.execute(
            "SELECT * FROM session WHERE day=? AND exercise=? AND source=?"
            " ORDER BY id DESC LIMIT 1", (day, code, DRAG_SOURCE)).fetchone()
        if last is not None:
            try:
                gap = (now - datetime.fromisoformat(last["ts"])).total_seconds()
            except (TypeError, ValueError):
                gap = window + 1
            if 0 <= gap <= window:
                merged_val = (last[field] or 0) + delta
                if merged_val == 0:                 # 拖回原值：不留 0 值空记录
                    self.conn.execute("DELETE FROM session WHERE id=?", (last["id"],))
                else:
                    self.conn.execute(
                        f"UPDATE session SET {field}=?, ts=? WHERE id=?",
                        (merged_val, ts, last["id"]))
                self.conn.commit()
                return {"ok": True, "changed": True, "action": "merge",
                        "value": value, "delta": delta, "merged": True}

        amount = {"sets": 0, "reps": 0, "seconds": 0}
        amount[field] = delta
        self.conn.execute(
            "INSERT INTO session(ts, day, exercise, sets, reps, seconds, note, source)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (ts, day, code, amount["sets"], amount["reps"], amount["seconds"],
             "拖动调整", DRAG_SOURCE))
        self.conn.commit()
        return {"ok": True, "changed": True, "action": "add",
                "value": value, "delta": delta, "merged": False}

    def adjust_metric(self, metric: str, value: int, window: int = DRAG_WINDOW,
                      day=None) -> dict:
        """兼容旧调用：报表指标名 → 动作 code。"""
        code = ex_mod.METRIC_TO_EXERCISE.get(metric)
        if not code:
            return {"ok": False, "changed": False, "action": "unknown",
                    "value": value, "delta": 0, "merged": False}
        return self.adjust_code(code, value, window, day)

    def log_reminder(self, action, day=None):
        day = day or today_str()
        self.conn.execute(
            "INSERT INTO reminder_log(ts, day, action) VALUES(?,?,?)",
            (datetime.now().isoformat(timespec="seconds"), day, action),
        )
        self.conn.commit()

    # ---------- 自评 ----------
    def set_self(self, day, score=None, note=None):
        day = day or today_str()
        self.conn.execute(
            "INSERT INTO daily_self(day, score, note) VALUES(?,?,COALESCE(?, ''))"
            " ON CONFLICT(day) DO UPDATE SET"
            " score=COALESCE(excluded.score, daily_self.score),"
            " note=COALESCE(excluded.note, daily_self.note)",
            (day, score, note),
        )
        self.conn.commit()

    def get_self(self, day=None):
        day = day or today_str()
        row = self.conn.execute(
            "SELECT * FROM daily_self WHERE day=?", (day,)
        ).fetchone()
        return dict(row) if row else {"day": day, "score": None, "note": ""}

    # ---------- 汇总 ----------
    def metrics(self, day=None) -> dict:
        """返回五项指标 + 记录条数（起身次数）。

        拖动调整出来的修正记录不算一次起身，否则拖一下进度条就白送一次。
        """
        rows = self.sessions(day)
        out = {k: 0 for k in ex_mod.REPORT_COLUMNS}
        out["count"] = sum(1 for r in rows if (r["source"] or "") != DRAG_SOURCE)
        for r in rows:
            ex = ex_mod.by_code(r["exercise"])
            if not ex or ex.metric not in ex_mod.RULES:
                continue
            field, rule = ex_mod.RULES[ex.metric]
            val = r[field] or 0
            if rule == "sum":
                out[ex.metric] += val
            else:
                out[ex.metric] = max(out[ex.metric], val)
        return out

    def values(self, day=None) -> dict:
        """今日每个动作的进度值，按动作自己的单位汇总（组 / 秒 / 次）。

        与 metrics() 的分工：metrics() 只出报表那五列，这里覆盖全部动作。
        对报表五项，两者的口径完全一致（静蹲取单组最大值，其余累加）。
        """
        out = {code: 0 for code in ex_mod.EXERCISE_ORDER}
        for r in self.sessions(day):
            ex = ex_mod.by_code(r["exercise"])
            if ex is None:
                continue
            field, rule = ex_mod.goal_field(ex.code)
            if not field:
                continue
            val = r[field] or 0
            if rule == "max":
                out[ex.code] = max(out[ex.code], val)
            else:
                out[ex.code] += val
        return out

    def completion(self, day=None, targets=None) -> float:
        """今日目标的达成率。targets 是 {动作 code: 目标值}。"""
        targets = targets or ex_mod.DEFAULT_GOAL_TARGETS
        if not targets:
            return 0.0
        vals = self.values(day)
        hit = sum(1 for k, t in targets.items() if vals.get(k, 0) >= t)
        return hit / len(targets)

    def history(self, days=14, targets=None, getup_target=6) -> list:
        """最近 N 天里有记录的日子，按日期倒序，供主界面历史页使用。"""
        targets = targets or ex_mod.DEFAULT_GOAL_TARGETS
        end = date.today()
        start = end - timedelta(days=days - 1)
        rows = self.conn.execute(
            "SELECT day FROM session WHERE day BETWEEN ? AND ?"
            " UNION SELECT day FROM daily_self WHERE day BETWEEN ? AND ?"
            " ORDER BY day DESC",
            (start.isoformat(), end.isoformat(),
             start.isoformat(), end.isoformat()),
        ).fetchall()
        out = []
        for r in rows:
            day = r["day"]
            m = self.metrics(day)
            vals = self.values(day)
            info = self.get_self(day)
            hit = sum(1 for k, t in targets.items() if vals.get(k, 0) >= t)
            out.append({
                "day": day,
                "count": m["count"],
                "score": info.get("score"),
                "metrics": m,
                "values": vals,
                "completion": hit / len(targets) if targets else 0.0,
                "getup_ok": m["count"] >= getup_target,
            })
        return out

    def streak(self, targets=None, getup_target=6, lookback=60) -> int:
        """连续达标天数（从今天往回数，今天没达标则从昨天算）。"""
        targets = targets or ex_mod.DEFAULT_GOAL_TARGETS
        days = {d["day"]: d for d in self.history(lookback, targets, getup_target)}
        n, cur = 0, date.today()
        first = True
        while cur.isoformat() in days or first:
            d = days.get(cur.isoformat())
            if d is None:
                if first:                       # 今天还没练，不打断连续记录
                    cur -= timedelta(days=1)
                    first = False
                    continue
                break
            if d["completion"] >= 1:
                n += 1
                first = False
                cur -= timedelta(days=1)
            else:
                break
        return n

    def response_stats(self, day=None) -> dict:
        day = day or today_str()
        rows = self.conn.execute(
            "SELECT action, COUNT(*) c FROM reminder_log WHERE day=? GROUP BY action",
            (day,),
        ).fetchall()
        return {r["action"]: r["c"] for r in rows}

    def days_between(self, start: date, end: date):
        cur = self.conn.execute(
            "SELECT DISTINCT day FROM session WHERE day BETWEEN ? AND ? ORDER BY day",
            (start.isoformat(), end.isoformat()),
        )
        return [r["day"] for r in cur.fetchall()]
