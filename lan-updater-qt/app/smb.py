"""供目录探针、浏览和下发共用的 SMB 身份解析与连接。"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from dataclasses import dataclass, field


@dataclass(frozen=True)
class SmbIdentity:
    user: str | None
    password: str | None = field(repr=False)
    source: str


def resolve_smb(device: dict, defaults: tuple[str, str]) -> SmbIdentity:
    auth = device.get("smb_auth", {})
    if not isinstance(auth, dict):
        raise ValueError("设备 SMB 凭据格式无效")
    mode = auth.get("mode", "inherit")
    if mode == "explicit":
        user, password = auth.get("user"), auth.get("password")
        if not isinstance(user, str) or not user.strip() or not isinstance(password, str):
            raise ValueError("设备指定账号的 SMB 凭据不完整")
        return SmbIdentity(user.strip(), password, "设备指定账号")
    if mode == "current":
        return SmbIdentity(None, None, "设备使用当前 Windows 账号")
    if mode != "inherit":
        raise ValueError("设备 SMB 凭据模式无效")
    user, password = defaults
    if user:
        return SmbIdentity(user, password, "继承全局默认")
    return SmbIdentity(None, None, "继承全局默认 · 当前 Windows 账号")


def current_windows_user() -> str:
    if os.name == "nt":
        buf = ctypes.create_unicode_buffer(257)
        size = wintypes.DWORD(len(buf))
        if ctypes.windll.advapi32.GetUserNameW(buf, ctypes.byref(size)):
            return buf.value
    return "当前 Windows 账号"


class _NetResource(ctypes.Structure):
    _fields_ = [
        ("scope", wintypes.DWORD), ("type", wintypes.DWORD),
        ("display_type", wintypes.DWORD), ("usage", wintypes.DWORD),
        ("local_name", wintypes.LPWSTR), ("remote_name", wintypes.LPWSTR),
        ("comment", wintypes.LPWSTR), ("provider", wintypes.LPWSTR),
    ]


class SmbConnectionError(OSError):
    def __init__(self, code: int):
        self.winerror = code
        hints = {
            5: "拒绝访问，请检查账号及共享权限",
            53: "找不到目标主机的网络路径",
            67: "找不到指定共享",
            1219: "已有与所选身份冲突的 SMB 连接，请确认并处理现有连接后重试",
            1272: "Windows 安全策略阻止来宾访问，请检查目标机认证配置",
            1326: "用户名或密码错误",
            1327: "目标机策略禁止该账号用空密码进行网络登录",
        }
        super().__init__("SMB 连接失败（%d）：%s" % (code, hints.get(code, "请检查网络和共享配置")))


def connect_smb(ip: str, share: str, identity: SmbIdentity) -> None:
    if os.name != "nt":
        if identity.user is None:
            return
        raise OSError("指定 SMB 凭据需要 Windows")
    if identity.user is not None and ("\0" in identity.user or "\0" in identity.password):
        raise ValueError("SMB 凭据包含无效字符")
    resource_type = 0 if share.upper() == "IPC$" else 1  # RESOURCETYPE_ANY / RESOURCETYPE_DISK
    resource = _NetResource(type=resource_type, remote_name="\\\\%s\\%s" % (ip, share))
    try:
        connect = ctypes.windll.mpr.WNetAddConnection2W
        connect.argtypes = (ctypes.POINTER(_NetResource), wintypes.LPCWSTR,
                            wintypes.LPCWSTR, wintypes.DWORD)
        connect.restype = wintypes.DWORD
        # None 表示 Windows 默认凭据。显式空密码必须保留为空字符串。
        code = connect(ctypes.byref(resource), identity.password, identity.user, 4)  # CONNECT_TEMPORARY
    except (OSError, ctypes.ArgumentError):
        raise OSError("无法调用 Windows SMB 连接接口") from None
    if code:
        raise SmbConnectionError(code)
