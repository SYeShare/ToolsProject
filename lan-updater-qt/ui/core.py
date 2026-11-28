"""后端接入层：直接复用 lan-updater 的 app 包，不再另起一份 Web 界面。

两个目录是平级的：
    tools/lan-updater      后端 + Web 界面
    tools/lan-updater-qt   本程序（只做界面）

开发时通过 sys.path 指过去；打包时由 build_qt.ps1 用 --paths 让 PyInstaller 把
app 包一起收进去，所以发布出去只有一个 exe，不依赖旁边有没有 lan-updater 目录。

注意：HTTP 通道要用到 app.server 的处理器（给设备端 pull.ps1 提供
/api/agent/*），启动前必须把本进程的 Config / DeviceStore / JobManager
注入进去，否则服务里是另一份内存数据，任务查不到。
"""
from __future__ import annotations

import json
import socket
import sys
from pathlib import Path

# ---- 定位并引入后端 ----
_HERE = Path(__file__).resolve().parent            # tools/lan-updater-qt/ui
_QT_DIR = _HERE.parent                              # tools/lan-updater-qt
_CORE_DIR = _QT_DIR.parent / "lan-updater"          # tools/lan-updater
if _CORE_DIR.exists() and str(_CORE_DIR) not in sys.path:
    sys.path.insert(0, str(_CORE_DIR))

from app import server as appserver                 # noqa: E402
from app import version as appver                   # noqa: E402
from app.config import Config                       # noqa: E402
from app.devices import DeviceStore                 # noqa: E402
from app.jobs import JobManager, init_manager       # noqa: E402
from app.manifest import ManifestStore              # noqa: E402
from app.scanner import guess_cidr, local_ips, scanner as _scanner  # noqa: E402
from app.session import SessionStore                # noqa: E402
from app.smb import current_windows_user, resolve_smb  # noqa: E402
from app.utils import app_root                      # noqa: E402

from .http_service import HttpService               # noqa: E402


class Core:
    """后端单例。界面只通过它读写数据，不直接碰全局状态。"""

    def __init__(self):
        self.cfg = Config()
        self.devices = DeviceStore()
        self.manifests = ManifestStore()
        self.session = SessionStore()
        self.jobs: JobManager = init_manager(self.cfg, self.devices, self.manifests)
        self.scanner = _scanner
        # 让 HTTP 层用本进程的这一套实例（设备、清单、任务、配置）
        appserver.bind_context(self.cfg, self.devices, self.manifests, self.session, self.jobs)
        self.http = HttpService(self.cfg)

    # ---- 版本与路径 ----
    @property
    def info(self) -> dict:
        """版本信息。

        跑源码时 app_root() 指向后端目录（tools/lan-updater），那边有 Web 版自己的
        version.json / build-info.json，直接读会显示成 Web 版的版本号。
        所以非打包状态优先读本目录的 version.json；打包后照旧读 exe 旁边的清单。
        """
        if not getattr(sys, "frozen", False):
            try:
                raw = json.loads((_QT_DIR / "version.json").read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("version"):
                    return {
                        "version": str(raw["version"]),
                        "displayName": raw.get("displayName", ""),
                        "builtAt": "", "treeHash": "", "fileCount": 0,
                        "source": "qt-version.json",
                    }
            except Exception:
                pass
        return appver.load()

    @property
    def version(self) -> str:
        return self.info.get("version", "dev")

    @property
    def display_name(self) -> str:
        return self.info.get("displayName", "")

    @property
    def root(self) -> Path:
        return app_root()

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def hostname(self) -> str:
        try:
            return socket.gethostname()
        except Exception:
            return "本机"

    @property
    def local_ips(self) -> list:
        return local_ips()

    def version_tip(self) -> str:
        i = self.info
        parts = [i.get("displayName") or "", "版本 %s" % i.get("version", "dev")]
        if i.get("builtAt"):
            parts.append("构建 %s" % str(i["builtAt"]).replace("T", " ")[:16])
        else:
            parts.append("开发模式（未盖章）")
        if i.get("treeHash"):
            parts.append("指纹 %s" % str(i["treeHash"])[:12])
        return " · ".join(p for p in parts if p)

    # ---- 扫描 / 清单 ----
    def scan(self, cidr: str, timeout: float = 0.35, workers: int = 48):
        return self.scanner.start(cidr, timeout, workers)

    def scan_status(self):
        return self.scanner.status()

    def guess_cidr(self) -> str:
        return guess_cidr()

    def build_manifest(self, source_dir: str, excludes=None):
        if excludes is None:
            excludes = self.cfg.get("exclude") or []
        return self.manifests.build(source_dir, excludes)

    def manifest_progress(self):
        return self.manifests.progress()

    # ---- HTTP 拉取服务 ----
    def ensure_http(self) -> int:
        return self.http.ensure()

    def http_url(self) -> str:
        return self.http.url

    # ---- 目标机探针 / 目录浏览（复用 server 里同一套实现） ----
    def probe_device(self, dev: dict) -> dict:
        return appserver.probe_target(dev)

    def remote_shares(self, device_id: str) -> dict:
        return appserver.remote_shares(device_id)

    def remote_dir(self, device_id: str, share: str, rel: str = "",
                   smb_defaults: tuple[str, str] | None = None) -> dict:
        return appserver.remote_dir(device_id, share, rel, smb_defaults)

    def discover_shares(self, device_id: str, smb_defaults: tuple[str, str] | None = None) -> dict:
        return appserver.discover_shares(device_id, smb_defaults)

    def smb_identity_label(self, device: dict, defaults: tuple[str, str]) -> str:
        try:
            identity = resolve_smb(device, defaults)
        except ValueError:
            return "设备凭据无效"
        return "%s（%s）" % (identity.user or current_windows_user(), identity.source)

    def local_dir(self, path: str = "") -> dict:
        return appserver.list_local_dir(path)

    # ---- 会话 ----
    def save_session(self, patch: dict) -> dict:
        return self.session.save(patch)


_core: Core | None = None


def get_core() -> Core:
    global _core
    if _core is None:
        _core = Core()
    return _core
