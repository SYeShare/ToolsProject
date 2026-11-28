"""配置：JSON 持久化，字段少而固定，不引入 pydantic。"""
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .exercises import (ALL_GOAL_TARGETS, DEFAULT_GETUP, DEFAULT_GOAL_CODES,
                        EXERCISE_ORDER, METRIC_TO_EXERCISE)
from .paths import DEFAULT_TEMPLATE, config_path

_CODES = set(EXERCISE_ORDER)


@dataclass
class Config:
    interval_min: int = 50            # 连续活跃多久提醒一次
    snooze_min: int = 10              # 稍后提醒
    idle_seconds: int = 180           # 超过这个空闲时间不计时
    work_start: str = "09:00"         # 工作时段起，时段外一律不提醒
    work_end: str = "18:00"           # 工作时段止
    weekdays_only: bool = True        # 只在周一到周五提醒
    quiet_start: str = "12:00"        # 午休免打扰起（只在工作时段内生效）
    quiet_end: str = "13:30"          # 午休免打扰止；两端设成一样等于取消午休
    overtime_until: str = "21:00"     # 托盘勾「今天加班」时放行到几点
    autostart: bool = False
    template_path: str = str(DEFAULT_TEMPLATE)
    quick_codes: list = field(default_factory=lambda: ["squat", "wall_sit"])
    first_run: bool = True            # 首次启动自动弹一次面板，避免「双击没反应」的错觉
    # 今日目标：键是动作 code，值是目标量（按各自的单位）
    targets: dict = field(default_factory=lambda: dict(ALL_GOAL_TARGETS))
    getup_target: int = DEFAULT_GETUP
    # 纳入今日目标的动作（13 个动作里任意勾选；今日页/设置页都只看这一份）
    goal_codes: list = field(default_factory=lambda: list(DEFAULT_GOAL_CODES))

    def active_targets(self) -> dict:
        """今日目标，按动作库顺序返回 {code: 目标值}。"""
        picked = {c: self.target(c) for c in self.goal_codes if c in _CODES}
        if not picked:
            picked = {c: self.target(c) for c in DEFAULT_GOAL_CODES}
        return {c: picked[c] for c in EXERCISE_ORDER if c in picked}

    def target(self, code: str) -> int:
        """读某个动作的目标，缺失或非法时回落到默认值。"""
        try:
            return max(0, int(self.targets.get(code, ALL_GOAL_TARGETS[code])))
        except (KeyError, TypeError, ValueError):
            return ALL_GOAL_TARGETS.get(code, 0)

    def target_of_metric(self, metric: str) -> int:
        """报表/历史图用：五项指标各自对应的动作目标。"""
        return self.target(METRIC_TO_EXERCISE.get(metric, ""))

    def in_goal(self, code: str) -> bool:
        return code in self.goal_codes

    def set_goal(self, code: str, on: bool) -> bool:
        """加入/移出今日目标，保持动作库顺序；至少留一项。返回是否成功。"""
        if code not in _CODES:
            return False
        picked = [c for c in EXERCISE_ORDER if c in self.goal_codes and c != code]
        if on:
            picked.append(code)
        elif not picked:                  # 不允许把目标清空
            return False
        self.goal_codes = [c for c in EXERCISE_ORDER if c in picked]
        return True

    @classmethod
    def load(cls) -> "Config":
        p = config_path()
        if not p.exists():
            cfg = cls()
            cfg.save()
            return cfg
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        known = {f for f in cls.__dataclass_fields__}
        cfg = cls(**{k: v for k, v in raw.items() if k in known})

        # 目标项按动作 code 归一：旧配置里存的是指标名（core / calf），
        # 这里映射成动作 code（core_brace / calf_raise），并补齐缺失键
        merged = dict(ALL_GOAL_TARGETS)
        for k, v in (raw.get("targets") or {}).items():
            code = METRIC_TO_EXERCISE.get(k, k)
            if code in _CODES:
                try:
                    merged[code] = max(0, int(v))
                except (TypeError, ValueError):
                    pass
        cfg.targets = merged

        # 勾选项：新字段 goal_codes 优先；老配置只有 enabled_metrics（指标名）
        if "goal_codes" in raw:
            picked = [c for c in (cfg.goal_codes or []) if c in _CODES]
        else:
            old = raw.get("enabled_metrics") or []
            picked = [METRIC_TO_EXERCISE.get(m, m) for m in old]
            picked = [c for c in picked if c in _CODES]
        cfg.goal_codes = ([c for c in EXERCISE_ORDER if c in picked]
                          or list(DEFAULT_GOAL_CODES))
        if "goal_codes" not in raw:
            cfg.save()               # 迁移结果落盘，别每次启动都重算

        # 项目整体搬迁后旧的绝对路径会失效，静默回落到同目录模板
        if not Path(cfg.template_path).exists() and DEFAULT_TEMPLATE.exists():
            cfg.template_path = str(DEFAULT_TEMPLATE)
            cfg.save()
        return cfg

    def save(self) -> None:
        config_path().write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8"
        )
