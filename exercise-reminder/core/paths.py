"""路径约定：数据落在 %APPDATA%/DeskMove，代码与模板留在工作区。"""
import os
from pathlib import Path

APP_NAME = "DeskMove"
ROOT = Path(__file__).resolve().parent.parent          # exercise-reminder/
WORKSPACE = ROOT.parent                                # 工作区根目录


def data_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    d = Path(base) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return data_dir() / "data.db"


def config_path() -> Path:
    return data_dir() / "config.json"


def export_dir() -> Path:
    d = data_dir() / "exports"
    d.mkdir(parents=True, exist_ok=True)
    return d


DEFAULT_TEMPLATE = WORKSPACE / "办公室锻炼训练记录表.xlsx"
