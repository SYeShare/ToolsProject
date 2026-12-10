"""源目录文件清单：递归扫描、排除规则、SHA256（带缓存）。"""
from __future__ import annotations

import fnmatch
import json
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional

from .utils import data_dir, fmt_ts, now_ts, sha256_file, write_json_atomic


def _match_any(name: str, rel: str, patterns: List[str]) -> bool:
    ln, lr = name.lower(), rel.lower().replace("\\", "/")
    for p in patterns or []:
        pat = str(p or "").strip().lower().replace("\\", "/")
        if not pat:
            continue
        if fnmatch.fnmatch(ln, pat):
            return True
        if fnmatch.fnmatch(lr, pat):
            return True
        # 目录式规则：命中路径中任一段
        if "/" not in pat and pat in lr.split("/"):
            return True
    return False


class ManifestStore:
    def __init__(self):
        self._path = data_dir() / "manifest.json"
        self._cache_path = data_dir() / "hash_cache.json"
        self._lock = threading.RLock()
        self._cache: Dict[str, Dict] = {}
        self._current: Optional[Dict] = None
        self._building = False
        self._progress: Dict = {"building": False, "done": 0, "total": 0, "message": ""}
        self._load_cache()
        self._load_current()

    # ---------- 持久化 ----------
    def _load_cache(self) -> None:
        try:
            if self._cache_path.exists():
                raw = json.loads(self._cache_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._cache = raw
        except Exception:
            self._cache = {}

    def _save_cache(self) -> None:
        try:
            self._cache_path.write_text(
                json.dumps(self._cache, ensure_ascii=False), encoding="utf-8"
            )
        except Exception:
            pass

    def _load_current(self) -> None:
        try:
            if self._path.exists():
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("files") is not None:
                    self._current = raw
        except Exception:
            self._current = None

    def _save_current(self) -> None:
        try:
            write_json_atomic(self._path, self._current)
        except Exception as e:
            raise RuntimeError("文件清单保存失败：%s" % e) from e

    # ---------- 查询 ----------
    def current(self) -> Optional[Dict]:
        with self._lock:
            return json.loads(json.dumps(self._current)) if self._current else None

    def progress(self) -> Dict:
        with self._lock:
            return dict(self._progress)

    def file_map(self) -> Dict[str, Dict]:
        with self._lock:
            if not self._current:
                return {}
            return {f["rel"]: f for f in self._current.get("files", [])}

    # ---------- 构建 ----------
    def build(self, source_dir: str, excludes: List[str], workers: int = 8) -> Dict:
        if self._building:
            raise RuntimeError("清单正在构建中，请稍候")
        src = Path(source_dir).expanduser().resolve()
        if not src.exists() or not src.is_dir():
            raise ValueError("源目录不存在或不是目录: %s" % source_dir)

        self._building = True
        with self._lock:
            self._progress = {"building": True, "done": 0, "total": 0, "message": "正在枚举文件…"}
        try:
            entries: List[Dict] = []
            dirs: List[str] = []
            scan_errors = []
            def scan_error(exc):
                scan_errors.append(str(exc))
            for root, dirnames, filenames in os.walk(src, onerror=scan_error):
                rel_root = os.path.relpath(root, src).replace("\\", "/")
                if rel_root == ".":
                    rel_root = ""
                # 剪枝：排除目录
                keep = []
                for d in dirnames:
                    rel_d = ("%s/%s" % (rel_root, d)) if rel_root else d
                    if _match_any(d, rel_d, excludes):
                        continue
                    keep.append(d)
                    dirs.append(rel_d)
                dirnames[:] = keep

                for fn in filenames:
                    rel = ("%s/%s" % (rel_root, fn)) if rel_root else fn
                    if (fn.lower().endswith(".lanupd.tmp") or ".lanupd.bak." in fn.lower()
                            or (".lanupd." in fn.lower() and fn.lower().endswith(".downloading"))
                            or _match_any(fn, rel, excludes)):
                        continue
                    full = os.path.join(root, fn)
                    try:
                        st = os.stat(full)
                    except OSError as exc:
                        scan_errors.append("%s: %s" % (rel, exc))
                        continue
                    entries.append({
                        "rel": rel.replace("\\", "/"),
                        "size": int(st.st_size),
                        "mtime": int(st.st_mtime),
                        "mtime_ns": st.st_mtime_ns,
                        "_full": full,
                    })

            total = len(entries)
            with self._lock:
                self._progress.update({"total": total, "message": "正在计算校验值…"})

            def work(item: Dict) -> Dict:
                rel = item["rel"]
                key = os.path.normcase(os.path.abspath(item["_full"]))
                cached = self._cache.get(key)
                if cached and cached.get("sha256") and cached.get("size") == item["size"] and cached.get("mtime_ns") == item["mtime_ns"]:
                    digest = cached["sha256"]
                else:
                    try:
                        digest = sha256_file(item["_full"])
                        st = os.stat(item["_full"])
                        if st.st_size != item["size"] or st.st_mtime_ns != item["mtime_ns"]:
                            raise OSError("扫描时源文件发生变化")
                    except Exception as exc:
                        with self._lock:
                            scan_errors.append("%s: %s" % (rel, exc))
                        digest = ""
                    if digest:
                        self._cache[key] = {"size": item["size"], "mtime_ns": item["mtime_ns"], "sha256": digest}
                out = {
                    "rel": rel,
                    "size": item["size"],
                    "mtime": item["mtime"],
                    "mtime_ns": item["mtime_ns"],
                    "sha256": digest,
                    "ext": os.path.splitext(rel)[1].lower(),
                }
                with self._lock:
                    self._progress["done"] += 1
                return out

            files: List[Dict] = []
            if total:
                with ThreadPoolExecutor(max_workers=max(1, min(workers, 16))) as ex:
                    for f in ex.map(work, entries):
                        if f["sha256"]:
                            files.append(f)
            if scan_errors:
                with self._lock:
                    self._current = None
                    self._progress["message"] = "扫描失败"
                self._path.unlink(missing_ok=True)
                raise RuntimeError("有 %d 项扫描失败：\n%s" % (len(scan_errors), "\n".join(scan_errors[:20])))
            files.sort(key=lambda x: x["rel"].lower())

            manifest = {
                "id": uuid.uuid4().hex[:8],
                "source_dir": str(src.resolve()),
                "built_at": fmt_ts(),
                "built_ts": now_ts(),
                "count": len(files),
                "total_size": sum(f["size"] for f in files),
                "dirs": sorted(dirs, key=lambda x: x.lower()),
                "files": files,
            }
            with self._lock:
                self._current = manifest
                self._progress = {"building": False, "done": total, "total": total, "message": "完成"}
            self._save_current()
            self._save_cache()
            return manifest
        finally:
            self._building = False
            with self._lock:
                self._progress["building"] = False

    def clear(self) -> None:
        with self._lock:
            self._current = None
        try:
            self._path.unlink(missing_ok=True)
        except Exception:
            pass


manifest_store = ManifestStore()
