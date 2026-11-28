# -*- coding: utf-8 -*-
"""核心模块：协议、场景、连接线程、统计、引擎。"""

from .connection import ConnectionWorker
from .engine import SimEngine
from .protocol import (FrameTail, ProtocolFormat, ReplyKind, RenderContext,
                       classify_reply, render_payload, render_template)
from .scenario import (FramingConfig, GroupConfig, ProtocolConfig, ResponseConfig,
                       Scenario, SendConfig, default_scenario, load_scenario,
                       save_scenario, scenario_from_dict, scenario_to_dict)
from .session import clear_session, load_session, save_session
from .stats import ConnStats, Event, LAT_WINDOW, export_events_csv, export_stats_csv

__all__ = [
    "ConnectionWorker", "SimEngine",
    "FrameTail", "ProtocolFormat", "ReplyKind", "RenderContext",
    "classify_reply", "render_payload", "render_template",
    "FramingConfig", "GroupConfig", "ProtocolConfig", "ResponseConfig",
    "Scenario", "SendConfig", "default_scenario", "load_scenario", "save_scenario",
    "scenario_from_dict", "scenario_to_dict",
    "clear_session", "load_session", "save_session",
    "ConnStats", "Event", "LAT_WINDOW", "export_events_csv", "export_stats_csv",
]
