"""内置 HTTP 拉取服务。

Web 版的服务是天生就有的（整个工具就是一个 HTTP 服务）；Qt 版是桌面窗口，
只有界面。选「HTTP 拉取」通道时，设备端的 pull.ps1 要连中心机的
`/api/agent/job/<id>` 和 `/api/agent/file/<id>`，所以桌面版必须在需要时
把同一套 HTTP 处理器起起来，否则任务会永远停在「等待设备拉取」。

只在用到时启动（点开始下发 / 打开拉取命令 / 设置里手动启动），
这样纯 SMB 的用户不会看到防火墙弹窗。
"""
from __future__ import annotations

import threading
import re
import urllib.parse
from typing import Optional

from app import server as appserver
from app.scanner import local_ips


class AgentHandler(appserver.Handler):
    """桌面版只暴露设备拉取 API；管理接口不对局域网开放。"""
    timeout = 60

    def _auth(self, jid, ip, report=False):
        token = self.headers.get("Authorization", "")
        if not token.startswith("Bearer "):
            raise ValueError("缺少设备授权")
        if not isinstance(jid, str) or not isinstance(ip, str):
            raise ValueError("无效的任务或设备")
        return appserver.ctx().jobs.authorize_agent(jid, ip, token[7:], report=report)

    def do_GET(self):
        path, q = self._path(), self._query()
        match = re.fullmatch(r"/api/agent/(job|file)/([a-zA-Z0-9]+)", path)
        if not match:
            return self._err("接口未开放", 404)
        action, jid = match.groups()
        ip = q.get("ip", "")
        try:
            job = self._auth(jid, ip)
        except ValueError as exc:
            return self._err(str(exc), 403)
        items = [i for i in job["items"] if i["ip"] == ip]
        if action == "file":
            rel = q.get("rel", "")
            if not any(i["rel"] == rel for i in items):
                return self._err("文件未授权", 403)
            return self._send_agent_file(jid, rel)
        try:
            payload = appserver.ctx().jobs.agent_payload(jid, ip)
        except ValueError as exc:
            return self._err(str(exc), 403)
        payload.pop("token", None)
        payload.pop("source_dir", None)
        base = "http://" + (self.headers.get("Host") or "")
        for f in payload["files"]:
            f["url"] = "%s/api/agent/file/%s?%s" % (
                base, jid, urllib.parse.urlencode({"ip": ip, "rel": f["rel"]}))
        return self._ok(payload)

    def do_POST(self):
        self.close_connection = True
        if self._path() != "/api/agent/report":
            return self._err("接口未开放", 404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 1024 * 1024:
                return self._err("请求体大小无效", 400)
            body = self._body()
            jid, ip = body.get("job_id", ""), body.get("ip", "")
            job = self._auth(jid, ip, report=True)
            allowed = {(i["device_id"], i["rel"]) for i in job["items"] if i["ip"] == ip}
            results = body.get("results", [])
            if not isinstance(results, list) or any(
                not isinstance(r, dict) or (r.get("device_id"), r.get("rel")) not in allowed
                for r in results
            ):
                return self._err("回报不在授权范围", 403)
            updated = appserver.ctx().jobs.agent_report(jid, job["token"], results)
            return self._ok({"id": jid, "status": updated["status"]})
        except (ValueError, TypeError) as exc:
            return self._err(str(exc), 403)
        except Exception:
            return self._err("任务回报失败", 500)

    def do_DELETE(self):
        return self._err("接口未开放", 404)


class HttpService:
    def __init__(self, cfg):
        self.cfg = cfg
        self._lock = threading.RLock()
        self._httpd = None
        self._thread: Optional[threading.Thread] = None
        self._port = 0
        self._error = ""

    # ---------------- 状态 ----------------
    @property
    def running(self) -> bool:
        return self._httpd is not None

    @property
    def port(self) -> int:
        """真正在监听的端口（可能是配置端口往后顺延的那个）。"""
        return self._port or int(self.cfg.get("port") or 8787)

    @property
    def error(self) -> str:
        return self._error

    @property
    def host(self) -> str:
        bind = str(self.cfg.get("bind") or "0.0.0.0")
        if bind != "0.0.0.0":
            return bind
        ips = [i for i in local_ips() if not i.startswith(("127.", "169.254."))]
        return ips[0] if ips else "127.0.0.1"

    @property
    def url(self) -> str:
        return "http://%s:%d" % (self.host, self.port)

    def status_text(self) -> str:
        if self.running:
            return "服务已启动 · %s" % self.url
        if self._error:
            return "服务未启动（%s）" % self._error
        return "服务未启动 · 选 HTTP 通道或点右侧按钮启动"

    # ---------------- 生命周期 ----------------
    def ensure(self, port: Optional[int] = None) -> int:
        """启动服务（已启动则直接返回端口）；失败抛 RuntimeError。"""
        with self._lock:
            if self._httpd is not None:
                return self._port
            start = int(port or self.cfg.get("port") or 8787)
            return self._start(start)

    def _start(self, port: int) -> int:
        bind = str(self.cfg.get("bind") or "0.0.0.0")
        last = ""
        if not 1 <= port <= 65535:
            raise RuntimeError("HTTP 监听端口无效")
        for candidate in range(port, min(65536, port + 12)):
            if appserver._port_in_use(candidate):
                last = "端口 %d 已被占用" % candidate
                continue
            try:
                httpd = appserver.Server((bind, candidate), AgentHandler)
            except OSError as e:
                last = "端口 %d 绑定失败：%s" % (candidate, e)
                continue
            self._httpd = httpd
            self._port = candidate
            self._error = ""
            self._thread = threading.Thread(
                target=httpd.serve_forever, name="lanupd-http", daemon=True
            )
            self._thread.start()
            return candidate
        self._error = last or "未知原因"
        raise RuntimeError("HTTP 拉取服务启动失败：%s" % self._error)

    def stop(self) -> None:
        if any(j["channel"] == "http" for j in appserver.ctx().jobs.active_jobs()):
            raise RuntimeError("HTTP 任务尚未结束，请先完成或取消任务")
        with self._lock:
            httpd, self._httpd = self._httpd, None
            self._port = 0
            if httpd is not None:
                try:
                    httpd.shutdown()
                except Exception:
                    pass
                try:
                    httpd.server_close()
                except Exception:
                    pass
            self._thread = None

    def restart(self) -> int:
        self.stop()
        return self.ensure()
