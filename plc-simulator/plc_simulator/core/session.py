# -*- coding: utf-8 -*-
"""上次会话快照：退出时保存当前场景，下次启动自动恢复。

存在程序目录根部的 ``last_session.json``（便携版随目录一起拷走，多份副本
各自独立），内容为场景 JSON 加来源信息::

    {"version": 1, "savedAt": "...", "scenarioPath": "...", "scenario": {...}}

定位是**恢复上一次界面状态**（含未保存的修改），不替代正式场景文件：
正式保存仍走「保存场景」，本文件损坏/缺失时调用方直接回退内置示例。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from .scenario import Scenario, scenario_from_dict, scenario_to_dict

SESSION_VERSION = 1
SESSION_FILE = "last_session.json"


def session_path(root: str | Path) -> Path:
    return Path(root) / SESSION_FILE


def save_session(root: str | Path, scenario: Scenario,
                 scenario_path: str | Path | None = None) -> Path | None:
    """写快照；成功返回文件路径，目录只读等写失败返回 None（调用方忽略即可）。

    先写 .tmp 再原子替换：退出瞬间被强杀也不会留下半截 JSON。
    """
    path = session_path(root)
    data = {
        "version": SESSION_VERSION,
        "savedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "scenarioPath": str(scenario_path) if scenario_path else "",
        "scenario": scenario_to_dict(scenario),
    }
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        return None
    return path


def load_session(root: str | Path) -> tuple[Scenario, str | None] | None:
    """读快照，返回 (场景, 关联场景文件路径或 None)。

    文件缺失、JSON 损坏、版本不符、没有组——一律返回 None，
    由调用方回退内置示例，不因坏文件卡住启动。
    """
    try:
        raw = json.loads(session_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or int(raw.get("version", 0)) != SESSION_VERSION:
        return None
    inner = raw.get("scenario")
    # 必须真的是一份场景（带 groups 键）：空的组列表是合法状态（用户删光了组），
    # 但乱写的 JSON 不该被当成「场景为空」恢复出来。
    if not isinstance(inner, dict) or "groups" not in inner:
        return None
    try:
        scenario = scenario_from_dict(inner)
    except (ValueError, TypeError):
        return None
    source = str(raw.get("scenarioPath") or "")
    return scenario, (source or None)


def clear_session(root: str | Path) -> None:
    """删快照（「恢复内置示例」用）；删不掉也不影响后续启动。"""
    try:
        session_path(root).unlink(missing_ok=True)
    except OSError:
        pass
