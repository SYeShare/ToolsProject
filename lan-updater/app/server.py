"""HTTP 服务与 API 路由（仅用标准库）。"""
from __future__ import annotations

import json
import mimetypes
import os
import posixpath
import re
import socket
import string
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Optional, Tuple

from . import version as appver
from .config import Config
from .devices import DeviceStore, public_device, probe_host
from .jobs import JobManager, build_unc, effective_share, init_manager
from .smb import connect_smb, resolve_smb
from .manifest import ManifestStore
from .scanner import guess_cidr, local_ips, parse_targets, scanner
from .session import SessionStore
from .utils import CREATE_NO_WINDOW, app_root, ensure_dir, fmt_ts, safe_rel, web_dir

WEB_DIR = web_dir()


class Ctx:
    def __init__(self):
        self.cfg = Config()
        self.devices = DeviceStore()
        self.manifests = ManifestStore()
        self.session = SessionStore()
        self.jobs: JobManager = init_manager(self.cfg, self.devices, self.manifests)
        self.started = time.time()


CTX: Optional[Ctx] = None


def ctx() -> Ctx:
    global CTX
    if CTX is None:
        CTX = Ctx()
    return CTX


def json_bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = "LANUpdater"
    protocol_version = "HTTP/1.1"

    # ---------- 基础设施 ----------
    def log_message(self, fmt, *args):
        pass  # 静默，避免刷屏

    def _json(self, obj, code: int = 200) -> None:
        body = json_bytes(obj)
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _err(self, msg: str, code: int = 400) -> None:
        self._json({"ok": False, "error": str(msg)}, code)

    def _ok(self, data=None, **extra) -> None:
        out = {"ok": True}
        if data is not None:
            out["data"] = data
        out.update(extra)
        self._json(out)

    def _body(self) -> Dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        raw = self.rfile.read(n)
        try:
            obj = json.loads(raw.decode("utf-8"))
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}

    def _query(self) -> Dict[str, str]:
        parsed = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(parsed.query)
        return {k: (v[0] if v else "") for k, v in q.items()}

    def _path(self) -> str:
        return urllib.parse.urlparse(self.path).path

    # ---------- 动作分发 ----------
    def do_GET(self):
        try:
            p = self._path()
            q = self._query()
            c = ctx()
            if p in ("/", "/index.html"):
                # IE 用户直接开根地址也能用：见到 Trident/MSIE 就给兼容页
                ua = (self.headers.get("User-Agent") or "")
                want_legacy = ("Trident" in ua or "MSIE" in ua
                               or q.get("legacy") in ("1", "true"))
                if want_legacy and q.get("full") not in ("1", "true"):
                    return self._static("legacy.html")
                return self._static("index.html")
            if p in ("/legacy", "/legacy.html"):
                return self._static("legacy.html")
            if p.startswith("/web/"):
                return self._static(p[len("/web/"):])
            if p == "/favicon.ico":
                return self._no_content()

            if p == "/api/sys":
                v = appver.load()
                return self._ok({
                    "version": v.get("version", "dev"),
                    "displayName": v.get("displayName", ""),
                    "builtAt": v.get("builtAt", ""),
                    "treeHash": (v.get("treeHash") or "")[:12],
                    "versionSource": v.get("source", ""),
                    "hostname": socket.gethostname(),
                    "ips": local_ips(),
                    "guess_cidr": guess_cidr(),
                    "port": c.cfg.get("port"),
                    "root": str(app_root()),
                    "started": fmt_ts(c.started),
                    "uptime": int(time.time() - c.started),
                })
            if p == "/api/config":
                return self._ok(c.cfg.all())
            if p == "/api/devices":
                return self._ok([public_device(d) for d in c.devices.list()])
            if p == "/api/scan/status":
                st = scanner.status()
                known = {d["ip"] for d in c.devices.list()}
                for f in st.get("found", []):
                    f["in_list"] = f["ip"] in known
                return self._ok(st)
            if p == "/api/manifest":
                return self._ok(c.manifests.current())
            if p == "/api/session":
                return self._ok(c.session.get())
            if p == "/api/manifest/progress":
                return self._ok(c.manifests.progress())
            if p == "/api/jobs":
                return self._ok(c.jobs.list())
            m = re.match(r"^/api/jobs/([0-9a-zA-Z]+)$", p)
            if m:
                job = c.jobs.get(m.group(1))
                if not job:
                    return self._err("任务不存在", 404)
                return self._ok(job)
            m = re.match(r"^/api/jobs/([0-9a-zA-Z]+)/log$", p)
            if m:
                n = int(q.get("n") or 300)
                return self._ok({"lines": c.jobs.log_tail(m.group(1), n)})
            if p == "/api/drives":
                return self._ok(self._drives())
            m = re.match(r"^/api/devices/([0-9a-zA-Z]+)/probe$", p)
            if m:
                dev = c.devices.get(m.group(1))
                if not dev:
                    return self._err("设备不存在", 404)
                return self._ok(self._probe_target(dev))
            if p == "/api/dir":
                return self._ok(self._list_dir(q.get("path") or ""))
            if p == "/api/remote/dir":
                return self._ok(self._remote_dir(
                    q.get("device_id") or "", q.get("share") or "", q.get("path") or ""))
            if p == "/api/remote/shares":
                return self._ok(self._remote_shares(q.get("device_id") or ""))
            m = re.match(r"^/api/agent/job/([0-9a-zA-Z]+)$", p)
            if m:
                payload = c.jobs.agent_payload(m.group(1), q.get("ip") or "")
                base = "http://%s" % (self.headers.get("Host") or ("%s:%s" % (local_ips()[0] if local_ips() else "127.0.0.1", c.cfg.get("port"))))
                for f in payload["files"]:
                    f["url"] = "%s/api/agent/file/%s?rel=%s" % (
                        base, payload["id"], urllib.parse.quote(f["rel"]))
                return self._ok(payload)
            m = re.match(r"^/api/agent/file/([0-9a-zA-Z]+)$", p)
            if m:
                return self._send_agent_file(m.group(1), q.get("rel") or "")
            return self._err("接口不存在: %s" % p, 404)
        except Exception as e:
            return self._err(e, 500)

    def do_POST(self):
        try:
            p = self._path()
            b = self._body()
            c = ctx()

            if p == "/api/config":
                # Web 表单不回填密码，保留其空字段表示不修改的约定。
                if b.get("smb_password") == "":
                    b.pop("smb_password")
                return self._ok(c.cfg.update(b))
            if p == "/api/devices":
                return self._ok(public_device(c.devices.upsert(public_device(b))))
            if p == "/api/devices/bulk":
                items = b.get("devices") or b.get("ips") or []
                norm = []
                for it in items:
                    if isinstance(it, str):
                        norm.append({"ip": it})
                    elif isinstance(it, dict):
                        norm.append(it)
                return self._ok(c.devices.bulk_add(norm))
            if p == "/api/devices/refresh":
                t = float(b.get("timeout") or c.cfg.get("scan_tcp_timeout") or 0.35)
                return self._ok([public_device(d) for d in c.devices.refresh_online(t)])
            if p == "/api/scan":
                spec = b.get("cidr") or c.cfg.get("scan_cidr") or guess_cidr()
                timeout = float(b.get("timeout") or c.cfg.get("scan_tcp_timeout") or 0.35)
                workers = int(b.get("workers") or c.cfg.get("scan_workers") or 48)
                st = scanner.start(spec, timeout, workers)
                return self._ok(st)
            if p == "/api/scan/import":
                return self._ok(c.devices.bulk_add(b.get("devices") or b.get("ips") or []))
            if p == "/api/manifest/build":
                src = b.get("source_dir") or c.cfg.get("source_dir") or ""
                excludes = b.get("exclude")
                if excludes is None:
                    excludes = c.cfg.get("exclude") or []
                if not isinstance(excludes, list) or not all(isinstance(rule, str) for rule in excludes):
                    raise ValueError("排除规则必须为字符串列表")
                mf = c.manifests.build(src, excludes)
                if c.cfg.get("source_dir") != src or c.cfg.get("exclude") != excludes:
                    c.cfg.update({"source_dir": src, "exclude": excludes})
                return self._ok(self._manifest_light(mf))
            if p == "/api/manifest/clear":
                c.manifests.clear()
                return self._ok()
            if p == "/api/session":
                return self._ok(c.session.save(b))
            if p == "/api/session/clear":
                c.session.clear()
                return self._ok(c.session.get())
            if p == "/api/jobs":
                job = c.jobs.create(
                    files=b.get("files") or [],
                    device_ids=b.get("device_ids") or [],
                    channel=b.get("channel") or "smb",
                    target_override=b.get("target") or "",
                    skip_same=bool(b.get("skip_same", True)),
                    backup=bool(b.get("backup", True)),
                )
                if b.get("auto_start", True):
                    c.jobs.start(job["id"])
                return self._ok(c.jobs.get(job["id"]))
            m = re.match(r"^/api/jobs/([0-9a-zA-Z]+)/start$", p)
            if m:
                return self._ok(c.jobs.start(m.group(1)))
            m = re.match(r"^/api/jobs/([0-9a-zA-Z]+)/cancel$", p)
            if m:
                return self._ok(c.jobs.cancel(m.group(1)))
            if p == "/api/agent/report":
                jid = b.get("job_id") or ""
                tok = b.get("token") or ""
                return self._ok(c.jobs.agent_report(jid, tok, b.get("results") or []))
            if p == "/api/shutdown":
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return self._ok({"msg": "服务正在关闭"})
            return self._err("接口不存在: %s" % p, 404)
        except Exception as e:
            return self._err(e, 500)

    def do_DELETE(self):
        try:
            p = self._path()
            m = re.match(r"^/api/devices/([0-9a-zA-Z]+)$", p)
            if m:
                return self._ok({"deleted": ctx().devices.delete(m.group(1))})
            return self._err("接口不存在: %s" % p, 404)
        except Exception as e:
            return self._err(e, 500)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Allow", "GET,POST,DELETE,OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ---------- 静态文件 ----------
    def _no_content(self):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _static(self, rel: str):
        rel = posixpath.normpath("/" + rel).lstrip("/")
        target = (WEB_DIR / rel).resolve()
        try:
            target.relative_to(WEB_DIR.resolve())
        except Exception:
            return self._err("非法路径", 403)
        if not target.exists() or not target.is_file():
            return self._err("文件不存在", 404)
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    # ---------- agent 文件下载（支持 Range） ----------
    def _send_agent_file(self, jid: str, rel: str):
        c = ctx()
        job = c.jobs.get(jid)
        if not job:
            return self._err("任务不存在", 404)
        try:
            rel_n = safe_rel(rel)
        except ValueError:
            return self._err("非法文件路径", 400)
        if job.get("channel") != "http" or job.get("status") not in ("awaiting", "running") or time.time() >= job.get("expires_ts", 0):
            return self._err("任务已结束或授权已过期", 403)
        item = next((i for i in job.get("items", []) if i["rel"] == rel_n), None)
        if not item:
            return self._err("该文件不在任务范围内", 403)
        root = Path(job.get("source_dir") or "").resolve()
        src = (root / rel_n.replace("/", os.sep)).resolve()
        if not src.is_relative_to(root) or not src.is_file():
            return self._err("源文件不存在或超出清单目录", 404)
        stat = src.stat()
        total = stat.st_size
        if total != item.get("size") or (item.get("mtime_ns") is not None and stat.st_mtime_ns != item["mtime_ns"]):
            return self._err("源文件已发生变化，请重新扫描", 409)
        start, end = 0, total - 1
        rng = self.headers.get("Range")
        partial = False
        if rng and rng.startswith("bytes="):
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), total - 1)
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % total)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                partial = True
        length = end - start + 1
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, total))
        self.end_headers()
        remaining = length
        with open(src, "rb") as f:
            f.seek(start)
            while remaining > 0:
                buf = f.read(min(256 * 1024, remaining))
                if not buf:
                    break
                try:
                    self.wfile.write(buf)
                except Exception:
                    return
                remaining -= len(buf)

    # ---------- 辅助 ----------
    @staticmethod
    def _manifest_light(mf: Dict) -> Dict:
        d = dict(mf)
        return d

    @staticmethod
    def _probe_target(dev: Dict) -> Dict:
        """测试目标目录：能否访问 UNC 根、能否写入探针文件。"""
        c = ctx()
        target = (dev.get("target_root") or c.cfg.get("default_target") or "").strip()
        share = dev.get("smb_share") or ""
        unc = build_unc(dev["ip"], share, target)
        result = {
            "unc": unc,
            "share": effective_share(target, share),
            "dir_exists": False,
            "writable": False,
            "error": "",
            "elapsed_ms": 0,
        }
        t0 = time.time()
        try:
            connect_smb(dev["ip"], result["share"], resolve_smb(dev, c.cfg.smb_defaults()))
            result["dir_exists"] = os.path.isdir(unc)
            os.makedirs(unc, exist_ok=True)
            probe = os.path.join(unc, ".lanupd_probe_%d" % int(time.time() * 1000))
            with open(probe, "w", encoding="utf-8") as f:
                f.write("ok")
            result["writable"] = True
            try:
                os.remove(probe)   # 清理失败不影响可写判定
            except Exception:
                pass
        except Exception as e:
            result["error"] = "%s: %s" % (type(e).__name__, e)
        result["elapsed_ms"] = int((time.time() - t0) * 1000)
        return result

    @staticmethod
    def _drives():
        out = []
        try:
            out = [d.rstrip("\\") for d in os.listdrives()]  # Python 3.12+
        except Exception:
            for ch in string.ascii_uppercase:
                p = "%s:\\" % ch
                if os.path.exists(p):
                    out.append("%s:" % ch)
        return out

    @staticmethod
    def _remote_shares(device_id: str) -> Dict:
        """候选共享列表：本机盘符推导 X$ + 设备当前使用的共享。"""
        c = ctx()
        dev = c.devices.get(device_id) if device_id else None
        shares = []
        for d in Handler._drives():
            ch = d.rstrip(":").upper()
            shares.append({"name": ch + "$", "label": "%s 盘" % ch})
        if dev:
            cur = effective_share(dev.get("target_root") or "", dev.get("smb_share") or "")
            if cur and all(s["name"].lower() != cur.lower() for s in shares):
                shares.append({"name": cur, "label": cur})
        default = ""
        if dev:
            default = effective_share(dev.get("target_root") or "", dev.get("smb_share") or "")
        return {"shares": shares, "default": default or (shares[0]["name"] if shares else "")}

    @staticmethod
    def _remote_dir(device_id: str, share: str, rel: str,
                    smb_defaults: tuple[str, str] | None = None) -> Dict:
        """列目标设备某个共享下的目录与文件。"""
        c = ctx()
        dev = c.devices.get(device_id)
        if not dev:
            raise ValueError("设备不存在，请先选择设备")
        target = (dev.get("target_root") or c.cfg.get("default_target") or "").strip()
        share = (share or "").strip() or effective_share(target, dev.get("smb_share") or "")
        rel = (rel or "").replace("\\", "/").strip().strip("/")
        if ".." in rel.split("/"):
            raise ValueError("非法路径")

        defaults = c.cfg.smb_defaults() if smb_defaults is None else smb_defaults
        connect_smb(dev["ip"], share, resolve_smb(dev, defaults))

        unc = "\\\\%s\\%s" % (dev["ip"], share)
        full = unc + ("\\" + rel.replace("/", "\\") if rel else "")
        dirs, files, truncated = [], [], False
        t0 = time.time()
        skip_names = {"$recycle.bin", "system volume information", "recycler", "config.msi"}
        try:
            with os.scandir(full) as it:
                for e in it:
                    if e.name.lower() in skip_names:
                        continue
                    if len(dirs) + len(files) >= 1500:
                        truncated = True
                        break
                    try:
                        if e.is_dir():
                            dirs.append({
                                "name": e.name,
                                "path": (rel + "/" + e.name) if rel else e.name,
                            })
                        else:
                            st = e.stat()
                            files.append({
                                "name": e.name,
                                "size": st.st_size,
                                "mtime": int(st.st_mtime),
                                "mtime_str": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
                            })
                    except OSError:
                        continue
        except FileNotFoundError:
            raise ValueError("目录不存在：%s" % full)
        except PermissionError:
            raise ValueError("没有权限访问 %s（检查共享名或凭据）" % full)
        except OSError as e:
            raise ValueError("无法访问 %s：%s" % (full, e))

        dirs.sort(key=lambda x: x["name"].lower())
        files.sort(key=lambda x: x["name"].lower())
        parent = ""
        if rel:
            parts = rel.split("/")
            parent = "/".join(parts[:-1])
        return {
            "unc": full,
            "share": share,
            "path": rel,
            "parent": parent,
            "dirs": dirs,
            "files": files,
            "truncated": truncated,
            "elapsed_ms": int((time.time() - t0) * 1000),
        }

    @staticmethod
    def _list_dir(path: str):
        out = {"path": "", "parent": "", "dirs": [], "files": 0}
        if not path:
            out["dirs"] = [d + "\\" for d in Handler._drives()]
            return out
        p = Path(path)
        if not p.exists() or not p.is_dir():
            raise ValueError("目录不存在: %s" % path)
        out["path"] = str(p.resolve())
        parent = p.parent
        out["parent"] = str(parent) if str(parent) != str(p) else ""
        try:
            for child in sorted(p.iterdir(), key=lambda x: x.name.lower()):
                if child.name.startswith("$"):
                    continue
                try:
                    if child.is_dir():
                        out["dirs"].append(str(child))
                except OSError:
                    continue
        except PermissionError:
            raise ValueError("没有权限访问: %s" % path)
        return out


# ---------- 进程内调用入口（Qt 桌面版复用同一套逻辑） ----------
def bind_context(cfg, devices, manifests, session, jobs) -> None:
    """把调用方已建好的存储注入 HTTP 层。

    Qt 版没有 Web 界面，但要给设备端 pull.ps1 提供 /api/agent/*，也要复用
    目标目录探针与远端目录浏览。如果让 server 自己 new 一套 Config/DeviceStore，
    就会和桌面版各持一份内存数据，任务和配置互不可见，这里直接把实例换进去。
    """
    global CTX
    c = Ctx.__new__(Ctx)
    c.cfg = cfg
    c.devices = devices
    c.manifests = manifests
    c.session = session
    c.jobs = jobs
    c.started = time.time()
    CTX = c


def probe_target(dev: Dict) -> Dict:
    """测试设备目标目录是否可写（等同 GET /api/devices/<id>/probe）。"""
    return Handler._probe_target(dev)


def remote_shares(device_id: str) -> Dict:
    """候选共享列表（等同 GET /api/remote/shares）。

    只做本地推导（盘符 X$ + 设备当前共享），不发网络请求，保证对话框秒开。
    目标机上的普通共享要靠 discover_shares() 去问。
    """
    return Handler._remote_shares(device_id)


def _parse_net_view(out: str) -> list:
    """解析 `net view \\\\IP` 的输出，返回 [{name,label,kind}]。

    中文/英文系统混着来（表头「共享名 类型」/「Share name Type」，
    类型「磁盘」/「Disk」），所以按分隔线定位、按前两列取名字和类型，
    只丢掉 IPC 和打印共享。
    """
    shares = []
    started = False
    for line in (out or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if set(s) <= set("-─="):
            started = True          # 表头下面的分隔线，之后才是数据行
            continue
        if not started:
            continue
        if s.startswith(("命令成功", "The command completed")):
            break
        parts = s.split()
        if len(parts) < 2:
            continue
        name, kind = parts[0], parts[1]
        if kind.upper().startswith("IPC"):
            continue
        if "打印" in kind or kind.lower().startswith("print"):
            continue
        shares.append({"name": name, "label": name, "kind": kind})
    return shares


def _net_view_shares(ip: str, timeout: float = 8.0) -> Dict:
    """用 `net view \\\\IP` 列出目标机真实共享（best-effort）。

    普通共享（DeployShare 这类）没法从盘符推出来，只能问对端。
    需要目标机 445 可达；域/工作组下通常还要求管理员凭据，否则会报
    「拒绝访问」，这时调用方应退回手填共享名。
    """
    if not ip:
        return {"shares": [], "error": "缺少 IP"}
    try:
        r = subprocess.run(
            ["net", "view", "\\\\%s" % ip], capture_output=True, text=True,
            timeout=timeout, creationflags=CREATE_NO_WINDOW,
            encoding="gbk", errors="replace",
        )
    except subprocess.TimeoutExpired:
        return {"shares": [], "error": "目标机没有响应（超过 %.0f 秒）" % timeout}
    except Exception as e:
        return {"shares": [], "error": "执行 net view 失败：%s" % e}

    out = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()
    if r.returncode != 0:
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        return {"shares": [], "error": lines[-1] if lines else
                ("net view 返回码 %d" % r.returncode)}

    shares = _parse_net_view(out)
    err = "" if shares else "没有查到可用共享（可能需要管理员凭据）"
    return {"shares": shares, "error": err}


def discover_shares(device_id: str, smb_defaults: tuple[str, str] | None = None) -> Dict:
    """问目标机要共享列表（含普通共享），供「浏览目标机目录」的共享下拉使用。"""
    c = ctx()
    dev = c.devices.get(device_id)
    if not dev:
        raise ValueError("设备不存在，请先选择设备")
    defaults = c.cfg.smb_defaults() if smb_defaults is None else smb_defaults
    connect_smb(dev["ip"], "IPC$", resolve_smb(dev, defaults))
    info = _net_view_shares(dev["ip"])
    info["ip"] = dev["ip"]
    return info


def remote_dir(device_id: str, share: str, rel: str = "",
               smb_defaults: tuple[str, str] | None = None) -> Dict:
    """列目标机某个共享下的目录与文件（等同 GET /api/remote/dir）。"""
    return Handler._remote_dir(device_id, share, rel, smb_defaults)


def list_local_dir(path: str = "") -> Dict:
    """列本机目录（等同 GET /api/dir）。"""
    return Handler._list_dir(path)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        # 浏览器/agent 断开 keep-alive 连接属于正常现象，不打印堆栈
        import sys as _sys
        etype, _, _ = _sys.exc_info()
        if etype in (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError):
            return
        super().handle_error(request, client_address)


def _port_in_use(port: int) -> bool:
    """Windows 的 SO_REUSEADDR 允许多个进程绑同一端口，导致请求被老实例接走。
    启动前先探一下，有人监听就换下一个端口。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def serve(bind: str = "0.0.0.0", port: int = 8787, open_browser: bool = False) -> None:
    ctx()
    httpd = None
    last_err = None
    for candidate in range(port, port + 12):
        if _port_in_use(candidate):
            last_err = "端口 %d 已被其他程序占用" % candidate
            continue
        try:
            httpd = Server((bind, candidate), Handler)
            if candidate != port:
                ctx().cfg.update({"port": candidate})
            break
        except OSError as e:
            last_err = e
            continue
    if httpd is None:
        raise RuntimeError("端口 %d 起不来：%s" % (port, last_err))

    real_port = httpd.server_address[1]
    ips = local_ips() or ["127.0.0.1"]
    print("")
    print("  LAN Updater 已启动  v%s" % appver.version())
    print("  " + "-" * 46)
    print("  本机访问 : http://127.0.0.1:%d" % real_port)
    for ip in ips:
        print("  局域网   : http://%s:%d" % (ip, real_port))
    print("  数据目录 : %s" % (app_root() / "data"))
    print("  " + "-" * 46)
    print("  !! 请把这个窗口留着，关掉窗口就等于关闭服务 !!")
    print("  IE 打开根地址会自动进兼容页，不用手动加 /legacy")
    print("  按 Ctrl+C 停止")
    print("")

    if open_browser:
        try:
            import webbrowser
            webbrowser.open("http://127.0.0.1:%d" % real_port)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  正在停止…")
    finally:
        try:
            httpd.server_close()
        except Exception:
            pass
