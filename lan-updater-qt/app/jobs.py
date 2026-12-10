"""分发执行引擎：任务矩阵（设备 × 文件），SMB 直写 / HTTP 拉取两条通道。"""
from __future__ import annotations

import hashlib
import hmac
import tempfile
import ntpath
import json
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional

from .config import Config, protected_dir_excluded
from .devices import DeviceStore
from .manifest import ManifestStore
from .smb import SmbConnectionError, connect_smb, resolve_smb
from .utils import (
    LogBuffer, data_dir, ensure_dir, fmt_ts, now_ts, safe_rel, sha256_file, write_json_atomic,
)

CHUNK = 256 * 1024
TMP_SUFFIX = ".lanupd.tmp"
ACTIVE_STATES = frozenset(("pending", "running", "awaiting", "cancelling"))

# Windows 网络错误码 → 现场能照着做的中文提示。
SMB_HINTS = {
    5: "拒绝访问 —— 检查账号密码、该账号是否在目标机 Administrators 组，"
       "以及共享名与盘符是否存在（如目标目录在 E 盘，目标机必须有 E$ 共享）",
    53: "找不到网络路径 —— 目标机共享没开，或被防火墙拦住",
    64: "连接被目标机重置 —— 共享服务异常，重启目标机的 LanmanServer",
    67: "共享名不存在 —— 检查该盘符的 X$ 共享是否启用",
    1219: "存在冲突的旧连接 —— 中心机执行 net use \\\\IP\\共享名 /delete 后重试",
    1231: "网络不可达 —— 检查网线、IP 段、路由",
    1272: "Windows 安全策略阻止来宾访问 —— 检查目标机认证配置",
    1326: "用户名或密码错误",
    1327: "空密码账号不允许网络登录 —— 给目标机账号设一个密码",
    1385: "该账号没有网络登录权限 —— 检查目标机的本地安全策略",
}

MARK = "　→ "


def explain(e: BaseException, prefix: str = "") -> str:
    """把 OSError / WinError 翻成「原因 + 怎么办」的一句话，避免现场只看到一串英文。

    已经翻译过的消息不再重复追加提示（内层 _copy_one 与外层 run_item 都会调用）。
    """
    base = "%s%s" % (prefix, e)
    if isinstance(e, SmbConnectionError):
        return base
    if MARK in base:
        return base
    code = getattr(e, "winerror", None)
    if code is None:
        matched = re.search(r"WinError (\d+)", str(e))
        if matched:
            code = int(matched.group(1))
    hint = SMB_HINTS.get(code)
    return base + MARK + hint if hint else base


class Cancelled(Exception):
    pass


def effective_share(target_root: str, share: str) -> str:
    """决定实际使用的共享名：target_root 带盘符时优先用盘符管理共享 X$。"""
    root = (target_root or "").strip().replace("/", "\\")
    share = (share or "").strip()
    m = re.match(r"^([A-Za-z]):\\?(.*)$", root)
    if m:
        drive = m.group(1).upper()
        if not share:
            return drive + "$"
        if re.match(r"^[A-Za-z]\$$", share) and share[0].upper() != drive:
            return drive + "$"
        return share
    return share or "C$"


def build_unc(ip: str, share: str, target_root: str, rel: str = "") -> str:
    """拼目标 UNC 路径。target_root='D:\\App' + share='' → \\\\ip\\D$\\App\\rel"""
    root = (target_root or "").strip().replace("/", "\\")
    m = re.match(r"^([A-Za-z]):\\?(.*)$", root)
    inner = m.group(2) if m else root.strip("\\")
    parts = ["\\\\%s\\%s" % (ip, effective_share(target_root, share))]
    if inner:
        parts.append(inner)
    if rel:
        parts.append(safe_rel(rel).replace("/", "\\"))
    return "\\".join(parts)


class Job:
    def __init__(self, data: Dict):
        self.data = data
        self._lock = threading.RLock()

    # 便捷访问
    def __getitem__(self, k):
        return self.data[k]

    def get(self, k, d=None):
        return self.data.get(k, d)

    @property
    def id(self) -> str:
        return self.data["id"]

    def summary(self) -> Dict:
        with self._lock:
            d = dict(self.data)
            d.pop("_items_lock", None)
            return d


class JobManager:
    def __init__(self, cfg: Config, devices: DeviceStore, manifests: ManifestStore):
        self.cfg = cfg
        self.devices = devices
        self.manifests = manifests
        self._lock = threading.RLock()
        self._jobs: Dict[str, Dict] = {}
        self._logs: Dict[str, LogBuffer] = {}
        self._cancel: Dict[str, threading.Event] = {}
        self._pools: Dict[str, ThreadPoolExecutor] = {}
        self._dir = ensure_dir(data_dir() / "jobs")
        self._load_recent()

    # ---------- 持久化 ----------
    def _job_path(self, jid: str) -> Path:
        return self._dir / ("%s.json" % jid)

    def _load_recent(self) -> None:
        try:
            files = sorted(self._dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            for p in files[:30]:
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(d, dict) and d.get("id"):
                        if d.get("status") in ACTIVE_STATES:
                            d["status"] = "aborted"
                            d["message"] = "上次进程退出，任务未确认完成；请核对目标文件后重试"
                            for item in d.get("items", []):
                                if item.get("status") in ("pending", "running"):
                                    item["status"] = "cancelled"
                            d["stats"] = self._stats(d.get("items", []), d.get("channel", ""))
                        self._jobs[d["id"]] = d
                except Exception:
                    continue
        except Exception:
            pass

    def _persist(self, job: Dict) -> None:
        try:
            write_json_atomic(self._job_path(job["id"]), job)
        except Exception as e:
            job["persistence_error"] = str(e)
            self._log(job["id"]).add("任务记录保存失败：%s" % e, "error")
            raise

    def active_jobs(self) -> List[Dict]:
        with self._lock:
            return [{"id": j["id"], "status": j["status"], "channel": j["channel"]}
                    for j in self._jobs.values() if j["status"] in ACTIVE_STATES]

    def _log(self, jid: str) -> LogBuffer:
        if jid not in self._logs:
            self._logs[jid] = LogBuffer("job-%s" % jid)
        return self._logs[jid]

    # ---------- 创建 ----------
    def create(self, files: List[str], device_ids: List[str], channel: str = "smb",
               target_override: str = "", skip_same: bool = True,
               backup: bool = True) -> Dict:
        manifest = self.manifests.current()
        if not manifest:
            raise ValueError("还没有构建文件清单，请先在「更新内容」里扫描源目录")
        if self.manifests.progress().get("building") or manifest.get("scan_errors"):
            raise ValueError("清单未完成或存在扫描错误，请重新扫描")
        if channel not in ("smb", "http"):
            raise ValueError("未知的更新通道")
        fmap = {f["rel"]: f for f in manifest.get("files", [])}
        rels = []
        for r in files or []:
            try:
                rel = safe_rel(r)
            except ValueError:
                continue
            if rel in fmap:
                if rel not in rels:
                    rels.append(rel)
        if not rels or len(rels) != len(set(files or [])):
            raise ValueError("所选文件存在失效项，请重新扫描并确认选择")
        self._check_protected_dirs(rels)

        devs = []
        for did in device_ids or []:
            d = self.devices.get(did)
            if not d:
                continue
            if d.get("enabled") is False:
                continue
            if not any(existing["id"] == d["id"] for existing in devs):
                devs.append(d)
        if not devs or len(devs) != len(set(device_ids or [])):
            raise ValueError("所选设备存在失效或禁用项，请重新确认选择")
        source_root = Path(manifest["source_dir"]).resolve()
        for rel in rels:
            f = fmap[rel]
            src = (source_root / rel).resolve()
            if not src.is_relative_to(source_root) or not src.is_file():
                raise ValueError("源文件不存在或超出源目录：" + rel)
            st = src.stat()
            if st.st_size != f.get("size") or (f.get("mtime_ns") is not None and st.st_mtime_ns != f["mtime_ns"]):
                raise ValueError("源文件已发生变化，请重新扫描：" + rel)

        jid = uuid.uuid4().hex[:10]
        items = []
        for d in devs:
            troot = (target_override or d.get("target_root") or self.cfg.get("default_target") or "").strip()
            if channel == "http" and not (ntpath.splitdrive(troot)[0] and re.match(r"^[A-Za-z]:[\\\\/]", troot)):
                raise ValueError("HTTP 拉取必须使用目标机本地绝对路径：%s" % d["ip"])
            for rel in rels:
                f = fmap[rel]
                items.append({
                    "device_id": d["id"],
                    "device_name": d.get("name") or d["ip"],
                    "ip": d["ip"],
                    "share": d.get("smb_share") or "",
                    "target_root": troot,
                    "rel": rel,
                    "size": f.get("size", 0),
                    "sha256": f.get("sha256", ""),
                    "mtime_ns": f.get("mtime_ns"),
                    "target_path": build_unc(d["ip"], d.get("smb_share") or "", troot, rel)
                    if channel == "smb" else rel,
                    "status": "pending",
                    "sent": 0,
                    "copied_bytes": 0,
                    "error": "",
                    "ms": 0,
                })
        job = {
            "id": jid,
            "created": fmt_ts(),
            "created_ts": now_ts(),
            "channel": channel,
            "source_dir": manifest.get("source_dir", ""),
            "manifest_id": manifest.get("id", ""),
            "skip_same": bool(skip_same),
            "backup": bool(backup),
            "status": "pending",
            "items": items,
            "stats": self._stats(items, channel),
            "finished": "",
            "message": "",
            "token": uuid.uuid4().hex,
            "device_tokens": {d["ip"]: uuid.uuid4().hex for d in devs},
            "expires_ts": now_ts() + 24 * 3600,
        }
        with self._lock:
            if self.active_jobs():
                raise ValueError("已有活动任务，请等待任务结束")
            self._persist(job)
            self._jobs[jid] = job
            self._cancel[jid] = threading.Event()
        self._log(jid).add("任务已创建：%d 台设备 × %d 个文件 = %d 项" % (len(devs), len(rels), len(items)))
        return job

    def _check_protected_dirs(self, rels) -> None:
        rules = self.cfg.get("exclude") or []
        for rel in rels:
            if protected_dir_excluded(rel, rules):
                raise ValueError("所选文件位于当前排除的保护目录：%s。请重新扫描清单，或确认后修改排除规则。" % rel)

    @staticmethod
    def _stats(items: List[Dict], channel: str = "") -> Dict:
        total = len(items)
        done = sum(1 for i in items if i["status"] == "done")
        skipped = sum(1 for i in items if i["status"] == "skipped")
        failed = sum(1 for i in items if i["status"] == "failed")
        running = sum(1 for i in items if i["status"] == "running")
        pending = sum(1 for i in items if i["status"] == "pending")
        bytes_total = sum(i.get("size", 0) for i in items)
        bytes_done = sum(i.get("size", 0) for i in items if i["status"] in ("done", "skipped"))
        return {
            "total": total, "done": done, "skipped": skipped, "failed": failed,
            "running": running, "pending": pending,
            "bytes_total": bytes_total, "bytes_done": bytes_done,
            "cancelled": sum(1 for i in items if i["status"] == "cancelled"),
            "percent": int((done + skipped + failed + sum(1 for i in items if i["status"] == "cancelled")) * 100 / total) if total else 0,
        }

    # ---------- 查询 ----------
    def list(self) -> List[Dict]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda j: j.get("created_ts", 0), reverse=True)
            out = []
            for j in jobs[:50]:
                out.append({
                    "id": j["id"], "created": j.get("created"), "channel": j.get("channel"),
                    "status": j.get("status"), "stats": j.get("stats"),
                    "created_ts": j.get("created_ts", 0),
                    "device_count": len({i["device_id"] for i in j.get("items", [])}),
                    "file_count": len({i["rel"] for i in j.get("items", [])}),
                })
            return out

    def get(self, jid: str, with_items: bool = True) -> Optional[Dict]:
        with self._lock:
            j = self._jobs.get(jid)
            if not j:
                return None
            d = json.loads(json.dumps(j))
        if not with_items:
            d.pop("items", None)
        return d

    def log_tail(self, jid: str, n: int = 300) -> List[str]:
        return self._log(jid).tail(n)

    # ---------- 执行 ----------
    def start(self, jid: str, smb_defaults: tuple[str, str] | None = None) -> Dict:
        with self._lock:
            job = self._jobs.get(jid)
            if not job:
                raise ValueError("任务不存在")
            if job["status"] != "pending":
                raise ValueError("仅允许启动新建任务，请重新创建任务")
            self._check_protected_dirs(it["rel"] for it in job["items"])
            if any(j["id"] != jid for j in self.active_jobs()):
                raise ValueError("已有活动任务，请等待任务结束")
            if job.get("channel") != "smb":
                # HTTP 通道：置为待拉取，由设备端 agent 主动下载
                job["status"] = "awaiting"
                job["expires_ts"] = now_ts() + 24 * 3600
                job["message"] = "等待设备端拉取"
                try:
                    self._persist(job)
                except Exception:
                    job["status"] = "pending"
                    raise
                return job
            defaults = self.cfg.smb_defaults() if smb_defaults is None else smb_defaults
            device_ids = {item["device_id"] for item in job["items"]}
            devices = {d["id"]: d for d in self.devices.list() if d["id"] in device_ids}
            cancel_ev = threading.Event()
            job["status"] = "running"
            self._cancel[jid] = cancel_ev
            try:
                self._persist(job)
            except Exception:
                job["status"] = "pending"
                raise
        log = self._log(jid)
        log.add("开始执行（SMB 直写，并发 %s）" % self.cfg.get("concurrency", 4))
        t = threading.Thread(target=self._run_smb_guarded, args=(jid, defaults, devices, cancel_ev), daemon=True)
        try:
            t.start()
        except Exception:
            with self._lock:
                job["status"] = "pending"
                try:
                    self._persist(job)
                except Exception:
                    pass
            raise
        return job

    def _run_smb_guarded(self, jid, defaults, devices, cancel_ev):
        try:
            self._run_smb(jid, defaults, devices, cancel_ev)
        except Exception as exc:
            with self._lock:
                job = self._jobs[jid]
                if job["status"] in ACTIVE_STATES:
                    for item in job["items"]:
                        if item["status"] in ("pending", "running"):
                            item["status"] = "failed"
                            item["error"] = str(exc)
                    job["status"] = "partial" if any(i["status"] in ("done", "skipped") for i in job["items"]) else "failed"
                    job["stats"] = self._stats(job["items"], job["channel"])
                    job["message"] = "后台执行异常"
                    job["finished"] = fmt_ts()
                    try:
                        self._persist(job)
                    except Exception:
                        pass
            self._log(jid).add("后台执行异常：%s" % exc, "error")

    def cancel(self, jid: str) -> Dict:
        with self._lock:
            job = self._jobs.get(jid)
            if not job:
                raise ValueError("任务不存在")
            ev = self._cancel.get(jid)
            if ev:
                ev.set()
            if job["status"] not in ACTIVE_STATES:
                return job
            if job["status"] == "cancelling":
                return job
            if job["status"] == "running" and job["channel"] == "smb":
                job["status"] = "cancelling"
                job["message"] = "正在取消，等待后台操作退出"
            else:
                job["status"] = "cancelled"
                job["message"] = "已撤销任务；远端已开始的操作须人工确认停止" if job["channel"] == "http" else "已取消"
                for item in job["items"]:
                    if item["status"] in ("pending", "running"):
                        item["status"] = "cancelled"
                job["stats"] = self._stats(job["items"], job["channel"])
                job["finished"] = fmt_ts()
            self._persist(job)
        self._log(jid).add("用户取消任务", "warn")
        return job

    def _run_smb(self, jid: str, defaults: tuple[str, str], devices: Dict,
                 cancel_ev: threading.Event) -> None:
        job = self._jobs[jid]
        items = job["items"]
        log = self._log(jid)
        concurrency = max(1, min(int(self.cfg.get("concurrency", 4) or 4), 16))
        verify = bool(self.cfg.get("verify_after_copy", True))
        failed_seen = set()
        connection_errors = {}

        def connection_key(item: Dict) -> tuple:
            return (item["device_id"], item["ip"],
                    effective_share(item["target_root"], item.get("share") or ""))

        for did, ip, share in dict.fromkeys(map(connection_key, items)):
            if cancel_ev.is_set():
                break
            try:
                device = devices.get(did)
                if device is None or device["ip"] != ip:
                    raise ValueError("设备已移除或地址已变更，请重新创建任务")
                connect_smb(ip, share, resolve_smb(device, defaults))
            except (OSError, ValueError) as e:
                connection_errors[did, ip, share] = explain(e)

        def run_item(item: Dict) -> None:
            if cancel_ev.is_set():
                item["status"] = "cancelled"
                return
            item["status"] = "running"
            t0 = time.time()
            final = "done"
            try:
                error = connection_errors.get(connection_key(item))
                if error is not None:
                    raise OSError(error)
                final = self._copy_one(
                    item, job.get("source_dir", ""), verify, cancel_ev,
                    job.get("backup", True), job.get("skip_same", True), log,
                )
                item["status"] = final
            except (Cancelled, InterruptedError):
                item["status"] = "cancelled"
                item["error"] = "已取消"
            except Exception as e:
                item["status"] = "failed"
                msg = explain(e)
                item["error"] = msg
                # 同一台设备往往整批栽在同一个原因上，只把第一条说全，其余标"同上"
                code = getattr(e, "winerror", 0) or 0
                if not code:
                    matched = re.search(r"WinError (\d+)", msg)
                    if matched:
                        code = int(matched.group(1))
                key = (item["device_id"], code or msg[:80])
                with self._lock:
                    dup = key in failed_seen
                    failed_seen.add(key)
                if dup:
                    log.add("[%s] %s 失败（同上）" % (item["ip"], item["rel"]), "error")
                else:
                    log.add("[%s] %s 失败：%s" % (item["ip"], item["rel"], msg), "error")
            finally:
                item["ms"] = int((time.time() - t0) * 1000)
                with self._lock:
                    job["stats"] = self._stats(items)
                if item["status"] == "done":
                    log.add("[%s] %s 完成（%d 字节，%d ms）" % (
                        item["ip"], item["rel"], item.get("sent", 0), item["ms"]))
                elif item["status"] == "skipped":
                    log.add("[%s] %s 已一致，跳过" % (item["ip"], item["rel"]))

        try:
            with ThreadPoolExecutor(max_workers=concurrency) as ex:
                list(ex.map(run_item, items))
        finally:
            stats = self._stats(items)
            with self._lock:
                job["stats"] = stats
                if cancel_ev.is_set():
                    job["status"] = "cancelled"
                    job["message"] = "已取消"
                elif stats["failed"]:
                    job["status"] = "partial" if (stats["done"] + stats["skipped"]) else "failed"
                    job["message"] = "%d 项失败" % stats["failed"]
                else:
                    job["status"] = "done"
                    job["message"] = "全部完成"
                job["finished"] = fmt_ts()
                job["finished_ts"] = now_ts()
                self._persist(job)
            log.add("任务结束：%s（成功 %d，跳过 %d，失败 %d）" % (
                job["status"], stats["done"], stats["skipped"], stats["failed"]),
                "warn" if stats["failed"] else "info")

    def _copy_one(self, item: Dict, source_dir: str, verify: bool, cancel_ev: threading.Event,
                  backup: bool, skip_same: bool, log: LogBuffer) -> str:
        """复制单个文件，返回 done / skipped。"""
        source_root = Path(source_dir).resolve()
        src = (source_root / item["rel"].replace("/", os.sep)).resolve()
        if not src.is_relative_to(source_root):
            raise ValueError("源文件超出清单目录")
        if not src.exists():
            raise FileNotFoundError("源文件不存在：%s" % src)

        dst = item["target_path"]
        dst_dir = os.path.dirname(dst)
        try:
            os.makedirs(dst_dir, exist_ok=True)
        except Exception as e:
            raise RuntimeError(explain(e, "无法创建目录 %s：" % dst_dir))

        expect = item.get("sha256") or ""
        # 已一致则跳过
        if not expect:
            raise RuntimeError("源文件清单缺少校验值，请重新扫描")
        if skip_same and os.path.exists(dst):
            try:
                if os.path.getsize(dst) == item.get("size") and sha256_file(dst) == expect:
                    if sha256_file(src, stop_flag=cancel_ev.is_set) == expect:
                        item["sent"] = item.get("size", 0)
                        return "skipped"
            except Exception:
                pass

        fd, tmp = tempfile.mkstemp(prefix=".lanupd-", suffix=TMP_SUFFIX, dir=dst_dir)
        os.close(fd)
        h = hashlib.sha256()
        sent = 0
        try:
            with open(src, "rb") as fi, open(tmp, "wb") as fo:
                while True:
                    if cancel_ev.is_set():
                        raise Cancelled()
                    buf = fi.read(CHUNK)
                    if not buf:
                        break
                    h.update(buf)
                    fo.write(buf)
                    sent += len(buf)
                    item["sent"] = sent
                    # 实际写入的源文件字节，与为兼容进度显示而计入 sent 的跳过文件区分。
                    item["copied_bytes"] = sent
                fo.flush()
                try:
                    os.fsync(fo.fileno())
                except Exception:
                    pass
            digest = h.hexdigest()
            if expect and digest != expect:
                raise RuntimeError("源文件在清单构建后被修改（哈希不符），请重新扫描源目录")
            if verify:
                got = sha256_file(tmp)
                if got != (expect or digest):
                    raise RuntimeError("目标端校验失败（哈希不符）")
            if cancel_ev.is_set():
                raise Cancelled()
            if backup and os.path.exists(dst):
                backup_path = dst + ".lanupd.bak." + uuid.uuid4().hex
                fd, backup_tmp = tempfile.mkstemp(prefix=".lanupd-backup-", suffix=TMP_SUFFIX, dir=dst_dir)
                os.close(fd)
                try:
                    shutil.copy2(dst, backup_tmp)
                    if sha256_file(backup_tmp, stop_flag=cancel_ev.is_set) != sha256_file(dst, stop_flag=cancel_ev.is_set):
                        raise RuntimeError("备份校验失败，未覆盖原文件")
                    os.replace(backup_tmp, backup_path)
                    item["backup_path"] = backup_path
                finally:
                    if os.path.exists(backup_tmp):
                        try:
                            os.remove(backup_tmp)
                        except OSError:
                            pass
            if cancel_ev.is_set():
                raise Cancelled()
            # 替换失败直接报错，绝不删除原件后重试。
            os.replace(tmp, dst)
            return "done"
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass

    # ---------- HTTP 通道（设备端拉取） ----------
    def agent_payload(self, jid: str, ip: str = "") -> Dict:
        """给 agent 的任务详情：只返回该 IP 的项，附带下载地址。"""
        with self._lock:
            job = self._jobs.get(jid)
            if not job or job["channel"] != "http" or job["status"] not in ("awaiting", "running"):
                raise ValueError("任务不存在或已结束")
            if now_ts() >= job.get("expires_ts", 0):
                raise ValueError("任务授权已过期，请核对目标机后重新创建任务")
            if ip:
                items = [i for i in job["items"] if i["ip"] == ip]
            else:
                items = list(job["items"])
            return {
                "id": job["id"],
                "token": job["token"],
                "backup": job.get("backup", True),
                "skip_same": job.get("skip_same", True),
                "source_dir": job.get("source_dir"),
                "files": [{
                    "rel": i["rel"], "size": i["size"], "sha256": i["sha256"],
                    "target_root": i["target_root"], "device_id": i["device_id"],
                } for i in items],
            }

    def authorize_agent(self, jid: str, ip: str, token: str, report: bool = False) -> Dict:
        """Qt 拉取端授权：只接受当前 HTTP 任务中指定设备的令牌。"""
        with self._lock:
            job = self._jobs.get(jid)
            allowed_states = ("awaiting", "running", "done", "partial", "failed") if report else ("awaiting", "running")
            if not job or job["channel"] != "http" or job["status"] not in allowed_states:
                raise ValueError("任务不存在或已结束")
            if now_ts() >= job.get("expires_ts", 0):
                raise ValueError("任务授权已过期")
            expected = job.get("device_tokens", {}).get(ip)
            if not expected or not hmac.compare_digest(expected, token):
                raise ValueError("设备授权失败")
            return self.get(jid)

    def agent_report(self, jid: str, token: str, results: List[Dict]) -> Dict:
        with self._lock:
            job = self._jobs.get(jid)
            if not job:
                raise ValueError("任务不存在")
            if job.get("token") != token:
                raise ValueError("任务令牌不正确")
            if job.get("channel") != "http" or job.get("status") not in ("awaiting", "running", "done", "partial", "failed"):
                raise ValueError("任务不再接受回报")
            if now_ts() >= job.get("expires_ts", 0):
                raise ValueError("任务授权已过期")
            index = {(i["device_id"], i["rel"]): i for i in job["items"]}
            updates = []
            seen = set()
            for r in results or []:
                key = (r.get("device_id"), safe_rel(r.get("rel", "")))
                it = index.get(key)
                status = r.get("status", "failed")
                if not it or key in seen or status not in ("done", "skipped", "failed", "running"):
                    raise ValueError("无效或重复的回报项")
                seen.add(key)
                sent = int(r.get("sent") or 0)
                ms = int(r.get("ms") or 0)
                if not 0 <= sent <= it["size"] or ms < 0:
                    raise ValueError("回报数值无效")
                if it["status"] in ("done", "skipped", "failed"):
                    if it["status"] != status:
                        raise ValueError("已结束的文件项不能改写")
                    continue
                if job["status"] not in ("awaiting", "running"):
                    raise ValueError("任务已结束")
                updates.append((it, status, str(r.get("error", ""))[:4096], sent, ms))
            if not updates:
                self._persist(job)
                return job
            for it, status, error, sent, ms in updates:
                it.update(status=status, error=error, sent=sent, ms=ms)
            job["stats"] = self._stats(job["items"], job.get("channel"))
            st = job["stats"]
            if st["pending"] == 0 and st["running"] == 0:
                job["status"] = ("partial" if st["done"] + st["skipped"] else "failed") if st["failed"] else "done"
                job["finished"] = fmt_ts()
            elif results:
                job["status"] = "running"
                job["message"] = "设备正在拉取"
            self._persist(job)
            return job

    def skip_ready(self, jid: str) -> Dict:
        """HTTP 通道：把任务标记为可拉取。"""
        with self._lock:
            job = self._jobs.get(jid)
            if not job:
                raise ValueError("任务不存在")
            job["status"] = "awaiting"
            job["message"] = "等待设备端拉取"
            self._persist(job)
            return job


manager: Optional[JobManager] = None


def init_manager(cfg: Config, devices: DeviceStore, manifests: ManifestStore) -> JobManager:
    global manager
    manager = JobManager(cfg, devices, manifests)
    return manager
