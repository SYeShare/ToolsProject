"""局域网扫描：网段解析、本机网段探测、并发探测、带进度回报。"""
from __future__ import annotations

import ipaddress
import re
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Optional

from .devices import probe_host
from .utils import CREATE_NO_WINDOW, fmt_ts


def local_ips() -> List[str]:
    """枚举本机所有 IPv4 地址。"""
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    return sorted(i for i in ips if not i.startswith(("127.", "169.254.")))


def guess_cidr() -> str:
    """猜本机所在 /24 网段，优先 192.168 / 10. / 172.16-31 私有地址。"""
    ips = local_ips()
    if not ips:
        return "192.168.1.0/24"
    priv = [i for i in ips if i.startswith(("192.168.", "10.", "172."))]
    ip = (priv or ips)[0]
    parts = ip.split(".")
    return "%s.%s.%s.0/24" % (parts[0], parts[1], parts[2])


def parse_targets(spec: str) -> List[str]:
    """支持 192.168.1.0/24、192.168.1.10-60、192.168.1.10-192.168.1.60、单 IP、逗号分隔。"""
    spec = (spec or "").strip()
    if not spec:
        spec = guess_cidr()
    out: List[str] = []
    seen = set()
    for chunk in re.split(r"[,;\s]+", spec):
        chunk = chunk.strip()
        if not chunk:
            continue
        ips: List[str] = []
        if "/" in chunk:
            net = ipaddress.ip_network(chunk, strict=False)
            if net.num_addresses > 4096:
                raise ValueError("网段过大（最多 4094 个地址），请用 /24 以内的范围")
            ips = [str(h) for h in net.hosts()] if net.num_addresses > 2 else [str(net.network_address)]
        elif "-" in chunk:
            a, b = [x.strip() for x in chunk.split("-", 1)]
            start = ipaddress.ip_address(a)
            if "." in b:
                end = ipaddress.ip_address(b)
            else:
                head = a.rsplit(".", 1)[0]
                end = ipaddress.ip_address("%s.%s" % (head, b))
            if int(end) < int(start):
                raise ValueError("范围结束地址小于起始地址: %s" % chunk)
            if int(end) - int(start) > 4096:
                raise ValueError("范围过大（最多 4096 个地址）")
            ips = [str(ipaddress.ip_address(i)) for i in range(int(start), int(end) + 1)]
        else:
            ipaddress.ip_address(chunk)  # 校验
            ips = [chunk]
        for ip in ips:
            if ip not in seen:
                seen.add(ip)
                out.append(ip)
    return out


def arp_table() -> Dict[str, str]:
    """读取本机 ARP 缓存，返回 {ip: mac}，用于发现不响应探测但曾活跃的设备。"""
    result: Dict[str, str] = {}
    try:
        r = subprocess.run(
            ["arp", "-a"], capture_output=True, text=True, timeout=8,
            creationflags=CREATE_NO_WINDOW,
            encoding="gbk", errors="replace",
        )
        for line in (r.stdout or "").splitlines():
            m = re.search(r"(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F-]{17})", line)
            if m:
                result[m.group(1)] = m.group(2).upper()
    except Exception:
        pass
    return result


class Scanner:
    """单例扫描器，同一时刻只跑一个扫描任务。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._state: Dict = self._blank_state()

    @staticmethod
    def _blank_state() -> Dict:
        return {
            "running": False,
            "cidr": "",
            "total": 0,
            "done": 0,
            "found": [],
            "started": "",
            "finished": "",
            "error": "",
            "elapsed": 0.0,
        }

    def status(self) -> Dict:
        with self._lock:
            s = dict(self._state)
            s["found"] = list(self._state["found"])
        if s.get("running") and s.get("started_ts"):
            s["elapsed"] = round(time.time() - s["started_ts"], 1)
        s.pop("started_ts", None)
        s["percent"] = int(s["done"] * 100 / s["total"]) if s.get("total") else 0
        return s

    def start(self, spec: str, tcp_timeout: float = 0.35, workers: int = 48) -> Dict:
        with self._lock:
            if self._state.get("running"):
                raise RuntimeError("已有扫描任务在进行中")
            targets = parse_targets(spec)
            if not targets:
                raise ValueError("没有解析出任何地址")
            self._state = self._blank_state()
            self._state.update({
                "running": True,
                "cidr": spec,
                "total": len(targets),
                "started": fmt_ts(),
                "started_ts": time.time(),
            })
            workers = max(4, min(int(workers or 48), 128))
            self._thread = threading.Thread(
                target=self._run, args=(targets, tcp_timeout, workers), daemon=True
            )
            self._thread.start()
        return self.status()

    def _run(self, targets: List[str], tcp_timeout: float, workers: int) -> None:
        found: List[Dict] = []
        try:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futures = {ex.submit(probe_host, ip, tcp_timeout): ip for ip in targets}
                for f in as_completed(futures):
                    ip = futures[f]
                    try:
                        r = f.result()
                    except Exception:
                        r = {"ip": ip, "online": False, "ports": [], "hostname": "", "smb": False}
                    if r.get("online"):
                        found.append(r)
                    with self._lock:
                        self._state["done"] += 1
                        self._state["found"] = sorted(found, key=lambda x: ipaddress.ip_address(x["ip"]))
            # ARP 兜底：响应过 ARP 但没探测到端口的地址也列出来，标注来源
            arp = arp_table()
            known = {f["ip"] for f in found}
            for ip, mac in arp.items():
                if ip in known or ip in ("255.255.255.255",):
                    continue
                if ip not in targets:
                    continue
                found.append({
                    "ip": ip, "online": True, "ports": [], "hostname": "",
                    "smb": False, "mac": mac, "via": "arp",
                })
                known.add(ip)
            with self._lock:
                self._state["found"] = sorted(found, key=lambda x: ipaddress.ip_address(x["ip"]))
                self._state["running"] = False
                self._state["finished"] = fmt_ts()
                self._state["elapsed"] = round(time.time() - self._state.get("started_ts", time.time()), 1)
        except Exception as e:
            with self._lock:
                self._state["running"] = False
                self._state["finished"] = fmt_ts()
                self._state["error"] = str(e)


scanner = Scanner()
