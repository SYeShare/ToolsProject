"""提醒时段判断：工作日窗口 / 午休 / 周末 / 加班放行。

集中在纯函数里，托盘只负责调用，selftest 可以直接喂时间点验证。
"""
from datetime import date, datetime, time


def parse_hhmm(text, default=None):
    """解析 "HH:mm"，失败返回 default。"""
    try:
        h, m = str(text).split(":")
        return time(int(h), int(m))
    except (AttributeError, TypeError, ValueError):
        return default


def in_window(t: time, a: time, b: time, empty_is_all: bool = False) -> bool:
    """a ≤ t ≤ b；a > b 视为跨夜。

    a == b 时按 empty_is_all 决定是真集还是空集：
    午休两端设成一样 = 今天没有午休；上班两端设成一样 = 全天都算上班。
    """
    if a is None or b is None:
        return False
    if a == b:
        return empty_is_all
    return (a <= t <= b) if a <= b else (t >= a or t <= b)


def is_workday(d: date, weekdays_only: bool = True) -> bool:
    return (not weekdays_only) or d.weekday() < 5


def state(now: datetime, cfg, overtime_until: str = None) -> dict:
    """判断此刻该不该提醒。

    overtime_until 非空表示当天开了加班放行，放行到该时刻为止；
    是否"当天"由调用方保证（托盘只在今天有效）。
    返回 {'active', 'reason', 'label'}，reason 取值：
    work / lunch / before / off / weekend / overtime
    """
    t = now.time()
    ws = parse_hhmm(cfg.work_start, time(9, 0))
    we = parse_hhmm(cfg.work_end, time(18, 0))
    qs = parse_hhmm(cfg.quiet_start, time(12, 0))
    qe = parse_hhmm(cfg.quiet_end, time(13, 30))

    # 1. 加班放行优先于一切：手动开了就按加班算，周末也算
    ou = parse_hhmm(overtime_until) if overtime_until else None
    if ou and t < ou:
        return {"active": True, "reason": "overtime",
                "label": f"加班提醒中 · 到 {ou.strftime('%H:%M')}"}

    # 2. 周末（或只在工作日提醒的开关关掉后，这条不生效）
    if not is_workday(now.date(), getattr(cfg, "weekdays_only", True)):
        return {"active": False, "reason": "weekend",
                "label": f"周末 · 下个工作日 {ws.strftime('%H:%M')} 开始"}

    # 3. 工作日窗口之外
    if not in_window(t, ws, we, empty_is_all=True):
        if t < ws:
            return {"active": False, "reason": "before",
                    "label": f"未到上班时间 · {ws.strftime('%H:%M')} 开始"}
        return {"active": False, "reason": "off",
                "label": f"已下班 · 明天 {ws.strftime('%H:%M')}"}

    # 4. 窗口内的午休
    if in_window(t, qs, qe):
        return {"active": False, "reason": "lunch",
                "label": f"午休中 · {qe.strftime('%H:%M')} 恢复"}

    return {"active": True, "reason": "work", "label": ""}
