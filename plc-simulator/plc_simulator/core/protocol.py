# -*- coding: utf-8 -*-
"""报文模板渲染与回复分类。

对齐 VisionFlowMaster src/communication 的服务端行为：
- 序列化：JSON 模式输出紧凑 JSON + frameDelimiter（TcpSocketImpl::serialize）；
  文本模式按 UTF-8 输出。
- BUSY 回复：{"busy":1,"message":"FRAME_QUEUE_FULL"}（队列满）、
  {"busy":1,"message":"<code>"}（未武装 busy_drop）、{"busy":0}（READY 状态同步）。
- T2 文本协议：take 报文如 ``T2.1,00AA,00BB``，get 报文如 ``T2.0,Data_Get``，
  结果回复如 ``2,00AA,10000,...``（分支与通信数据解析/PLC请求结果闭环设计）。
"""

from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass, field
from enum import Enum


class ProtocolFormat(str, Enum):
    JSON = "json"
    TEXT = "text"
    HEX = "hex"


class FrameTail(str, Enum):
    NONE = "none"
    LF = "lf"
    CRLF = "crlf"
    CUSTOM = "custom"


class ReplyKind(str, Enum):
    """回复分类（对齐服务端语义）。"""

    RESULT = "result"                  # 正常业务结果（含 T2 文本结果 / JSON 数据）
    BUSY = "busy"                      # {"busy":1}：帧被丢弃（busy_drop）
    FRAME_QUEUE_FULL = "frame_queue_full"  # {"busy":1,"message":"FRAME_QUEUE_FULL"}
    READY_SYNC = "ready_sync"          # {"busy":0}：连接后状态同步，非触发回复
    UNKNOWN = "unknown"                # 无法识别


_TEMPLATE_VAR_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def _hex_barcode(n: int) -> str:
    return "".join(random.choice("0123456789ABCDEF") for _ in range(n))


@dataclass
class RenderContext:
    """模板变量上下文（每连接独立）。"""

    conn_label: str = "conn0"
    seq: int = 0
    start_ts: float = field(default_factory=time.time)
    group_seq: int = 0
    step_seq: int = 0
    group_barcode: str = ""
    group_barcode2: str = ""

    def begin_step(self, step):
        self.step_seq = step
        if step == 1:
            self.group_seq += 1
            self.group_barcode = _hex_barcode(12)
            self.group_barcode2 = _hex_barcode(12)

    def variables(self) -> dict:
        return {
            "seq": self.seq,
            "groupSeq": self.group_seq,
            "stepSeq": self.step_seq,
            "groupBarcode": self.group_barcode,
            "groupBarcode2": self.group_barcode2,
            "station": self.conn_label.rsplit("#", 1)[0],
            "conn": self.conn_label,
            "ts": int(time.time() * 1000),
            "date": time.strftime("%Y%m%d"),
            "barcode": _hex_barcode(4),
            "barcode2": _hex_barcode(4),
            "time": time.strftime("%H%M%S"),
        }


def render_template(template: str, ctx: RenderContext) -> str:
    """渲染模板，替换 {seq}/{ts}/{barcode}/{conn} 等变量。未知变量原样保留。"""

    def _sub(m: re.Match) -> str:
        key = m.group(1)
        if key == "seq":
            return str(ctx.seq)
        return str(ctx.variables().get(key, m.group(0)))

    return _TEMPLATE_VAR_RE.sub(_sub, template)


def frame_tail_bytes(tail: FrameTail, custom: str = "") -> bytes:
    if tail == FrameTail.NONE:
        return b""
    if tail == FrameTail.LF:
        return b"\n"
    if tail == FrameTail.CRLF:
        return b"\r\n"
    # custom：支持 \n \r \t \\ 转义
    text = custom.replace("\\r", "\r").replace("\\n", "\n").replace("\\t", "\t").replace("\\\\", "\\")
    return text.encode("utf-8")


def render_payload(template: str, fmt: ProtocolFormat, tail: FrameTail,
                   custom_tail: str, ctx: RenderContext) -> bytes:
    """渲染一条完整报文为待发送字节。

    - json: 渲染后校验必须是合法 JSON 对象（模拟 PLC 侧组装合法命令）
    - text: 渲染后按 UTF-8 编码
    - hex: 渲染后按十六进制解析（允许空格分隔），用于构造任意字节流
    末尾统一追加帧尾（frameTail=none 不追加，对齐服务端空分隔符兼容模式）。
    """
    rendered = render_template(template, ctx)
    if fmt == ProtocolFormat.JSON:
        try:
            obj = json.loads(rendered)
            if not isinstance(obj, dict):
                raise ValueError("JSON 模板必须是对象")
            rendered = json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"JSON 模板渲染结果非法: {exc}: {rendered!r}") from exc
        body = rendered.encode("utf-8")
    elif fmt == ProtocolFormat.HEX:
        cleaned = rendered.replace(" ", "").replace("\n", "")
        try:
            body = bytes.fromhex(cleaned)
        except ValueError as exc:
            raise ValueError(f"Hex 模板渲染结果非法: {exc}: {cleaned!r}") from exc
    else:
        body = rendered.encode("utf-8")
    return body + frame_tail_bytes(tail, custom_tail)


_FRAME_QUEUE_FULL_TOKEN = "FRAME_QUEUE_FULL"


def classify_reply(raw: bytes, fmt: ProtocolFormat) -> tuple[ReplyKind, str]:
    """分类一条收到的回复帧。

    服务端 BUSY 始终以 JSON 推送，而业务结果可能是 JSON 或 rawText 文本，
    因此无论配置协议为何，均先尝试 JSON 解析，失败后按文本规则兜底：
    - {"busy":1,...message=FRAME_QUEUE_FULL} -> FRAME_QUEUE_FULL（帧被丢弃）
    - {"busy":1}                             -> BUSY（busy_drop，帧被丢弃）
    - {"busy":0}                             -> READY_SYNC（状态同步，非回复）
    - 其他 JSON                              -> RESULT
    - 文本含 FRAME_QUEUE_FULL                -> FRAME_QUEUE_FULL
    - 文本首字段为数字（如 ``2,00AA,...``）   -> RESULT
    - 其余                                   -> UNKNOWN
    """
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return ReplyKind.UNKNOWN, ""

    try:
        obj = json.loads(text)
    except (ValueError, TypeError):
        obj = None

    if isinstance(obj, dict):
        busy = obj.get("busy")
        message = obj.get("message")
        if isinstance(busy, (int, bool)) and int(busy) == 1:
            if isinstance(message, str) and _FRAME_QUEUE_FULL_TOKEN in message:
                return ReplyKind.FRAME_QUEUE_FULL, message
            return ReplyKind.BUSY, str(message or "")
        if isinstance(busy, (int, bool)) and int(busy) == 0:
            return ReplyKind.READY_SYNC, str(message or "")
        return ReplyKind.RESULT, text

    if _FRAME_QUEUE_FULL_TOKEN in text:
        return ReplyKind.FRAME_QUEUE_FULL, text
    first = text.split(",", 1)[0].strip()
    if first.isdigit():
        return ReplyKind.RESULT, text
    return ReplyKind.UNKNOWN, text
