"""配置持久化。"""
from __future__ import annotations

import json
import os
import threading
import copy
from pathlib import Path
from typing import Any, Dict

from .utils import app_root, data_dir, write_json_atomic

PRESET_NAME = "preset.json"
PROTECTED_DIRS = ("log", "logs", "_logs", "ResultSave")
_EXCLUDE_REVISION_KEY = "_exclude_defaults_revision"
_EXCLUDE_REVISION = 1

DEFAULT_EXCLUDES = [
    "__pycache__", "*.pyc", "*.pyo", ".git", ".svn", ".idea", ".vscode",
    "*.log", "*.tmp", "*.bak", "*.swp", "Thumbs.db", ".DS_Store", "desktop.ini",
    *PROTECTED_DIRS,
]

DEFAULTS: Dict[str, Any] = {
    "bind": "0.0.0.0",
    "port": 8787,
    "scan_cidr": "",
    "scan_tcp_timeout": 0.35,
    "scan_workers": 96,
    "concurrency": 4,
    "source_dir": "",
    "default_target": "D:\\App",
    "exclude": list(DEFAULT_EXCLUDES),
    "smb_share": "C$",
    "smb_user": "",
    "smb_password": "",
    "backup_before_overwrite": True,
    "verify_after_copy": True,
    "create_tx_backup": True,
}


def _migrate_excludes(rules, revision) -> list:
    """旧配置只补齐新增默认目录；新版明确保存的自定义列表不再自动补齐。"""
    if not isinstance(rules, list) or not all(isinstance(rule, str) for rule in rules):
        return list(DEFAULT_EXCLUDES)
    result = list(rules)
    if revision != _EXCLUDE_REVISION:
        existing = {rule.strip().lower() for rule in result}
        result.extend(name for name in PROTECTED_DIRS if name.lower() not in existing)
    return result


def protected_dir_excluded(rel: str, rules) -> bool:
    """旧清单兜底：按当前启用的默认保护目录规则阻止误下发。"""
    names = {name.lower() for name in PROTECTED_DIRS}
    enabled = {str(rule).strip().lower() for rule in (rules or [])} & names
    return bool(enabled.intersection(rel.replace("\\", "/").lower().split("/")[:-1]))


def preset_values(raw: dict) -> dict:
    """筛选预设的全局字段，避免带入设备数据或异常嵌套对象。"""
    if not isinstance(raw, dict):
        raise ValueError("预设配置应为 JSON 对象")
    values = {}
    for key, default in DEFAULTS.items():
        value = raw.get(key)
        if type(value) is type(default) or (type(default) is float and type(value) is int):
            if key != "exclude" or all(isinstance(rule, str) for rule in value):
                values[key] = value
    return values


class Config:
    def __init__(self, path: Path | None = None):
        self._path = path or (data_dir() / "config.json")
        self._lock = threading.RLock()
        self._data: Dict[str, Any] = copy.deepcopy(DEFAULTS)
        self._preset_applied = False
        self.load()

    # ---------- 预设 ----------
    def preset_path(self) -> Path:
        """预设文件位置：默认 exe/程序根目录旁的 preset.json，可用环境变量覆盖。"""
        env = os.environ.get("LANUPD_PRESET")
        return Path(env) if env else (app_root() / PRESET_NAME)

    @property
    def preset_applied(self) -> bool:
        return self._preset_applied

    def _apply_preset(self) -> bool:
        """首次运行（还没有 config.json）时，用 preset.json 初始化配置。

        只认已存在的键，写坏的文件直接忽略；一旦 data\\config.json 存在就不再读它，
        免得用户清空密码后又被预设填回去。退出码/界面里通过 preset_applied 反映。
        """
        p = self.preset_path()
        try:
            if not p.exists():
                return False
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return False
        if not isinstance(raw, dict):
            return False
        self._data.update(preset_values(raw))
        self._data["exclude"] = _migrate_excludes(self._data["exclude"], raw.get(_EXCLUDE_REVISION_KEY))
        self._preset_applied = True
        return True

    def export_preset(self, path: Path | None = None, include_password: bool = True) -> Path:
        """把当前配置导出成预设文件，供其他机器首次运行使用。"""
        target = Path(path) if path else self.preset_path()
        with self._lock:
            data = preset_values(self._data)
            data[_EXCLUDE_REVISION_KEY] = _EXCLUDE_REVISION
        if not include_password:
            data.pop("smb_password", None)
        target.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(target, data)
        return target

    # ---------- 读写 ----------
    def load(self) -> Dict[str, Any]:
        with self._lock:
            if self._path.exists():
                try:
                    raw = json.loads(self._path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        for k, v in raw.items():
                            if k in DEFAULTS:
                                self._data[k] = v
                        self._data["exclude"] = _migrate_excludes(
                            self._data["exclude"], raw.get(_EXCLUDE_REVISION_KEY))
                except Exception:
                    pass
            else:
                self._apply_preset()
            return copy.deepcopy(self._data)

    def save(self) -> None:
        with self._lock:
            write_json_atomic(self._path, {**self._data, _EXCLUDE_REVISION_KEY: _EXCLUDE_REVISION})

    def get(self, key: str, default=None):
        with self._lock:
            return self._data.get(key, DEFAULTS.get(key, default))

    def all(self) -> Dict[str, Any]:
        with self._lock:
            d = copy.deepcopy(self._data)
        d["smb_password_set"] = bool(d.pop("smb_password", None))
        return d

    def smb_defaults(self) -> tuple[str, str]:
        with self._lock:
            return (str(self._data.get("smb_user") or "").strip(),
                    str(self._data.get("smb_password") or ""))

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            before = self._data
            self._data = {**before, **{k: v for k, v in (patch or {}).items() if k in DEFAULTS}}
            try:
                self.save()
            except OSError:
                self._data = before
                raise
        return self.all()

    def reset(self, *keys: str) -> Dict[str, Any]:
        """把指定键恢复默认值。"""
        return self.update({k: copy.deepcopy(DEFAULTS[k]) for k in keys if k in DEFAULTS})
