import hashlib
import json
from pathlib import Path

def verify_release(root):
    manifest=json.loads((root/"manifest.json").read_text(encoding="utf-8"))
    from . import __version__
    if manifest.get("version")!=__version__:
        raise RuntimeError("Manifest version mismatch")
    expected=manifest["sha256"]
    actual={p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and p!=root/"manifest.json"}
    if actual!=set(expected):
        raise RuntimeError("Release file list mismatch")
    for name in sorted(actual):
        path=root/name
        with path.open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()!=expected[name]:
                raise RuntimeError("Release file checksum mismatch: "+name)
    return len(actual)
