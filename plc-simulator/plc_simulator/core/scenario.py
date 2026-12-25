# -*- coding: utf-8 -*-
"""场景配置：数据结构、加载/保存与校验。

场景文件即测试用例：描述连接组（目标 IP:Port、连接数、报文模板、
发送节拍、半包/粘包异常、超时判定），可直接交给 GUI 或 CLI 运行。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .protocol import FrameTail, ProtocolFormat

SCENARIO_VERSION = 1


@dataclass
class ProtocolConfig:
    """报文模板与帧尾。templates 为循环发送的多行模板。"""

    format: ProtocolFormat = ProtocolFormat.TEXT
    templates: list[str] = field(default_factory=lambda: ["T2.1,{barcode}", "T2.0,Data_Get"])
    frameTail: FrameTail = FrameTail.NONE
    customTail: str = ""


@dataclass
class SendConfig:
    """发送节拍。mode: fixed / random / burst / manual / lockstep。lockstep 按组数限制，其他自动模式按条数限制。

    lockstep = 一问一答：收到上一条的回复（或超时）后才发下一条模板，消息本身串行。
    """

    mode: str = "fixed"
    intervalMs: int = 1000
    randomMinMs: int = 200
    randomMaxMs: int = 1500
    burstCount: int = 5
    burstEveryMs: int = 2000
    totalSend: int = 0
    startDelayMs: int = 0
    groupDelayMs: int = 0  # lockstep：末条回复到下一轮首条的最短间隔
    totalGroups: int = 0  # lockstep：0 表示无限循环
    periodMs: int = 0
    steps: list[dict] = field(default_factory=list)


@dataclass
class FramingConfig:
    """半包/粘包异常模拟（验证服务端空分隔符分帧，审查报告 P1-3）。

    splitChunks>1：每帧拆成 N 块分多次发送，块间隔 splitDelayMs（半包）；
    coalesceN>1：每 N 帧拼接为一次发送（粘包）。
    """

    splitChunks: int = 1
    splitDelayMs: int = 0
    coalesceN: int = 1


@dataclass
class ResponseConfig:
    timeoutMs: int = 10000


@dataclass
class GroupConfig:
    """一个连接组：同一目标地址的 N 个并发连接（模拟 N 台 PLC）。"""

    name: str = "PLC-A"
    host: str = "127.0.0.1"
    port: int = 50010
    connections: int = 1
    autoReconnect: bool = True
    # 是否纳入「启动全部」。默认启用；停用的组仍可单组启动、仍会被保存。
    enabled: bool = True
    protocol: ProtocolConfig = field(default_factory=ProtocolConfig)
    send: SendConfig = field(default_factory=SendConfig)
    framing: FramingConfig = field(default_factory=FramingConfig)
    response: ResponseConfig = field(default_factory=ResponseConfig)


@dataclass
class Scenario:
    name: str = "scenario"
    groups: list[GroupConfig] = field(default_factory=list)


# ---------------- 默认/示例场景 ----------------

def default_scenario() -> Scenario:
    """示例场景：T2 文本协议组 + JSON 触发组，覆盖现场两种典型配置。"""
    t2_group = GroupConfig(
        name="PLC-T2",
        host="127.0.0.1",
        port=50010,
        connections=2,
        protocol=ProtocolConfig(
            format=ProtocolFormat.TEXT,
            templates=["T2.1,{barcode}", "T2.0,Data_Get"],
            frameTail=FrameTail.NONE,
        ),
        send=SendConfig(mode="fixed", intervalMs=1000),
    )
    json_group = GroupConfig(
        name="PLC-JSON",
        host="127.0.0.1",
        port=50012,
        connections=1,
        protocol=ProtocolConfig(
            format=ProtocolFormat.JSON,
            templates=['{"trigger":1,"seq":"{seq}"}'],
            frameTail=FrameTail.NONE,
        ),
        send=SendConfig(mode="random", randomMinMs=200, randomMaxMs=1500),
    )
    return Scenario(name="example", groups=[t2_group, json_group])


# ---------------- 序列化 ----------------

def _coerce_enum(value, enum_cls, default):
    try:
        return enum_cls(value)
    except (ValueError, TypeError):
        return default


def _build_protocol(data: dict) -> ProtocolConfig:
    proto = data.get("protocol") or {}
    return ProtocolConfig(
        format=_coerce_enum(proto.get("format"), ProtocolFormat, ProtocolFormat.TEXT),
        templates=[str(t) for t in proto.get("templates")] if proto.get("templates") else ["T2.1,{barcode}"],
        frameTail=_coerce_enum(proto.get("frameTail"), FrameTail, FrameTail.NONE),
        customTail=str(proto.get("customTail") or ""),
    )


def _build_send(data: dict) -> SendConfig:
    s = data.get("send") or {}
    mode = str(s.get("mode") or "fixed")
    if mode not in ("fixed", "random", "burst", "manual", "lockstep"):
        mode = "fixed"
    return SendConfig(
        mode=mode,
        intervalMs=int(s.get("intervalMs") or 1000),
        randomMinMs=int(s.get("randomMinMs") or 200),
        randomMaxMs=int(s.get("randomMaxMs") or 1500),
        burstCount=int(s.get("burstCount") or 5),
        burstEveryMs=int(s.get("burstEveryMs") or 2000),
        totalSend=max(0, int(s.get("totalSend") or 0)),
        startDelayMs=max(0, int(s.get("startDelayMs") or 0)),
        groupDelayMs=max(0, int(s.get("groupDelayMs") or 0)),
        totalGroups=max(0, int(s.get("totalGroups") or 0)),
        periodMs=min(86400000, max(0, int(s.get("periodMs") or 0))),
        steps=[dict(timeout=min(3600000, max(0, int(x.get("timeout") or 0))),
                    delay=min(3600000, max(0, int(x.get("delay") or 0))),
                    contains=str(x.get("contains") or ""))
               for x in (s.get("steps") or []) if isinstance(x, dict)],
    )


def _build_framing(data: dict) -> FramingConfig:
    f = data.get("framing") or {}
    return FramingConfig(
        splitChunks=max(1, int(f.get("splitChunks") or 1)),
        splitDelayMs=max(0, int(f.get("splitDelayMs") or 0)),
        coalesceN=max(1, int(f.get("coalesceN") or 1)),
    )


def _build_response(data: dict) -> ResponseConfig:
    r = data.get("response") or {}
    return ResponseConfig(timeoutMs=max(100, int(r.get("timeoutMs") or 10000)))


def group_from_dict(data: dict) -> GroupConfig:
    return GroupConfig(
        name=str(data.get("name") or "PLC"),
        host=str(data.get("host") or "127.0.0.1"),
        port=int(data.get("port") or 50010),
        connections=max(1, int(data.get("connections") or 1)),
        autoReconnect=bool(data.get("autoReconnect", True)),
        # 老场景文件没有该字段，按启用处理，保持向后兼容
        enabled=bool(data.get("enabled", True)),
        protocol=_build_protocol(data),
        send=_build_send(data),
        framing=_build_framing(data),
        response=_build_response(data),
    )


def group_to_dict(g: GroupConfig) -> dict:
    d = asdict(g)
    d["protocol"]["format"] = g.protocol.format.value
    d["protocol"]["frameTail"] = g.protocol.frameTail.value
    return d


def scenario_to_dict(scenario: Scenario) -> dict:
    """场景 → JSON 字典；save_scenario 与「上次会话」快照共用同一格式。"""
    return {
        "version": SCENARIO_VERSION,
        "name": scenario.name,
        "groups": [group_to_dict(g) for g in scenario.groups],
    }


def scenario_from_dict(raw: dict, fallback_name: str = "scenario") -> Scenario:
    if int(raw.get("version", SCENARIO_VERSION)) != SCENARIO_VERSION:
        raise ValueError(f"不支持的场景版本: {raw.get('version')}")
    groups = [group_from_dict(g) for g in raw.get("groups", [])]
    return Scenario(name=str(raw.get("name") or fallback_name), groups=groups)


def load_scenario(path: str | Path) -> Scenario:
    p = Path(path)
    return scenario_from_dict(json.loads(p.read_text(encoding="utf-8")), p.stem)


def save_scenario(scenario: Scenario, path: str | Path) -> None:
    p = Path(path)
    p.write_text(json.dumps(scenario_to_dict(scenario), ensure_ascii=False, indent=2),
                 encoding="utf-8")
