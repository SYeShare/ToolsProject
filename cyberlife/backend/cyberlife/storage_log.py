"""Bounded local storage diagnostics; never log request bodies or raw exceptions."""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import shutil

MAX_BYTES=1024*1024
BACKUP_COUNT=3
EVENTS={"DISK_FULL","STORAGE_BUSY","STORAGE_ERROR","STORAGE_UNAVAILABLE","DISK_LOW"}


class QuietHandler(RotatingFileHandler):
    def handleError(self,record):
        # Diagnostics must not expose paths/exception details or fail requests.
        pass


def record(root,code):
    if code not in EVENTS:
        return
    try:
        # Do not spend the emergency reserve when the volume is actually full.
        if shutil.disk_usage(root).free<2*MAX_BYTES:
            return
        folder=Path(root)/"logs"
        folder.mkdir(exist_ok=True)
        handler=QuietHandler(folder/"storage.log",maxBytes=MAX_BYTES,backupCount=BACKUP_COUNT,encoding="utf-8")
        try:
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            handler.handle(logging.LogRecord("cyberlife.storage",logging.WARNING,"",0,code,(),None))
        finally:
            handler.close()
    except (OSError,ValueError):
        pass
