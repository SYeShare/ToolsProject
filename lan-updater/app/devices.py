"""设备清单存储与在线探测。"""
from __future__ import annotations

import copy
import json
import socket
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

from .utils import CREATE_NO_WINDOW, data_dir, fmt_ts, now_ts, write_json_atomic

# 探测端口：SMB / RPC / NetBIOS / WinRM / RDP / SSH / HTTP
PROBE_PORTS = [445, 135, 139, 5985, 3389, 22, 80]

DEVICE_FIELDS = ("name", "ip", "group", "target_root", "smb_share", "enabled", "note")


def public_device(device: Dict) -> Dict:
    return {key: value for key, value in device.items() if key != "smb_auth"}


def _normalize_auth(auth: Dict) -> Dict:
    mode = auth.get("mode") if isinstance(auth, dict) else None
    if mode in ("inherit", "current"):
        return {"mode": mode}
    if mode == "explicit":
        user, password = auth.get("user"), auth.get("password")
        if isinstance(user, str) and user.strip() and isinstance(password, str):
            if "\0" not in user and "\0" not in password:
                return {"mode": mode, "user": user.strip(), "password": password}
        raise ValueError("指定 SMB 账号需要用户名和密码字段，密码可以为空")
    raise ValueError("无效的设备 SMB 凭据模式")


def tcp_probe(ip: str, port: int, timeout: float = 0.35) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            return s.connect_ex((ip, port)) == 0
    except Exception:
        return False


def ping(ip: str, timeout_ms: int = 400) -> bool:
    if hasattr(subprocess, "STARTUPINFO"):
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    else:
        si = None
    cmd = ["ping", "-n", "1", "-w", str(timeout_ms), ip]
    try:
        r = subprocess.run(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=max(1, timeout_ms / 1000.0 + 1.5),
            creationflags=CREATE_NO_WINDOW, startupinfo=si,
        )
        return r.returncode == 0
    except Exception:
        return False


def probe_host(ip: str, tcp_timeout: float = 0.35) -> Dict:
    """判定主机是否在线，返回 {ip, online, ports, hostname, smb}。"""
    open_ports = []
    with ThreadPoolExecutor(max_workers=len(PROBE_PORTS)) as ex:
        futures = {p: ex.submit(tcp_probe, ip, p, tcp_timeout) for p in PROBE_PORTS}
        for p, f in futures.items():
            try:
                if f.result():
                    open_ports.append(p)
            except Exception:
                pass
    online = bool(open_ports) or ping(ip)
    hostname = ""
    if online:
        try:
            hostname = socket.gethostbyaddr(ip)[0]
        except Exception:
            hostname = ""
    return {
        "ip": ip,
        "online": online,
        "ports": sorted(open_ports),
        "hostname": hostname,
        "smb": 445 in open_ports,
    }


class DeviceStore:
    def __init__(self):
        self._path = data_dir() / "devices.json"
        self._lock = threading.RLock()
        self._devices: List[Dict] = []
        self.load()

    def load(self) -> List[Dict]:
        with self._lock:
            if self._path.exists():
                try:
                    raw = json.loads(self._path.read_text(encoding="utf-8"))
                    if isinstance(raw, list):
                        self._devices = [d for d in raw if isinstance(d, dict) and d.get("ip")]
                except Exception:
                    self._devices = []
            return self.list()

    def save(self) -> None:
        with self._lock:
            write_json_atomic(self._path, self._devices)

    def list(self) -> List[Dict]:
        with self._lock:
            return copy.deepcopy(self._devices)

    def get(self, did: str) -> Optional[Dict]:
        with self._lock:
            for d in self._devices:
                if d.get("id") == did:
                    return copy.deepcopy(d)
        return None

    def upsert(self, data: Dict) -> Dict:
        with self._lock:
            ip = str(data.get("ip", "")).strip()
            if not ip:
                raise ValueError("IP 不能为空")
            auth = _normalize_auth(data["smb_auth"]) if "smb_auth" in data else None
            existing = None
            if data.get("id"):
                existing = next((d for d in self._devices if d.get("id") == data["id"]), None)
            if existing is None:
                existing = next((d for d in self._devices if d.get("ip") == ip), None)
            updated = dict(existing) if existing is not None else {
                "id": uuid.uuid4().hex[:10],
                "name": "",
                "ip": ip,
                "group": "",
                "target_root": "",
                "smb_share": "",
                "enabled": True,
                "note": "",
                "created": now_ts(),
            }
            for k in DEVICE_FIELDS:
                if k in data and data[k] is not None:
                    updated[k] = data[k]
            if auth is not None:
                updated["smb_auth"] = auth
            updated["ip"] = ip
            updated["name"] = updated.get("name") or ip
            before = self._devices
            self._devices = ([updated if d is existing else d for d in before]
                             if existing is not None else [*before, updated])
            try:
                self.save()
            except OSError:
                self._devices = before
                raise
            return copy.deepcopy(updated)

    def bulk_add(self, items: List[Dict]) -> Dict:
        added, skipped = [], []
        with self._lock:
            known = {d.get("ip") for d in self._devices}
            for it in items or []:
                ip = str(it.get("ip", "")).strip()
                if not ip:
                    continue
                if ip in known:
                    skipped.append(ip)
                    continue
                dev = {
                    "id": uuid.uuid4().hex[:10],
                    "name": it.get("name") or it.get("hostname") or ip,
                    "ip": ip,
                    "group": it.get("group", ""),
                    "target_root": it.get("target_root", ""),
                    "smb_share": "",
                    "enabled": True,
                    "note": "",
                    "created": now_ts(),
                }
                self._devices.append(dev)
                known.add(ip)
                added.append(ip)
            self.save()
        return {"added": added, "skipped": skipped}

    def delete(self, did: str) -> bool:
        with self._lock:
            before = len(self._devices)
            self._devices = [d for d in self._devices if d.get("id") != did]
            if len(self._devices) != before:
                self.save()
                return True
        return False

    def refresh_online(self, tcp_timeout: float = 0.35) -> List[Dict]:
        devs = self.list()
        if not devs:
            return []
        with ThreadPoolExecutor(max_workers=min(32, len(devs))) as ex:
            futures = {d["id"]: ex.submit(probe_host, d["ip"], tcp_timeout) for d in devs}
            results = {}
            for did, f in futures.items():
                try:
                    results[did] = f.result()
                except Exception:
                    results[did] = {"online": False, "ports": [], "hostname": "", "smb": False}
        with self._lock:
            for d in self._devices:
                r = results.get(d.get("id"), {})
                d["online"] = bool(r.get("online"))
                d["ports"] = r.get("ports", [])
                d["smb"] = bool(r.get("smb"))
                if r.get("hostname") and not d.get("hostname"):
                    d["hostname"] = r["hostname"]
                d["checked_at"] = fmt_ts()
            self.save()
        return self.list()
