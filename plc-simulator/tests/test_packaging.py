import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class PackageTests(unittest.TestCase):
    def test_release_version(self):
        import json
        from datetime import datetime
        root = Path(__file__).resolve().parents[1]
        stamp = runpy.run_path(str(root / "打包便携版.py"))["stamp_version"]
        tool = stamp.__globals__["toolver"]
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / root.name
            dst = src / "dist" / root.name
            dst.mkdir(parents=True)
            meta = tool.load_version(root)
            meta["version"] = "2000.01.01.1"
            (src / "version.json").write_text(json.dumps(meta), encoding="utf8")
            (dst / "README.md").write_text("demo", encoding="utf8")
            with patch.dict(stamp.__globals__, HERE=src, DIST=dst), patch.object(tool, "TOOLS_ROOT", src.parent):
                for n in (1, 2):
                    stamp()
                    expected = datetime.now().strftime("%Y.%m.%d.") + str(n)
                    self.assertEqual(tool.load_version(src)["version"], expected)
                    self.assertEqual(tool.read_build_info(dst)["version"], expected)
                with patch.object(tool, "verify", return_value={"ok": False}):
                    self.assertRaises(RuntimeError, stamp)
                self.assertEqual(tool.load_version(src)["version"], expected)
                self.assertEqual(tool.load_version(dst)["version"], expected)
                self.assertEqual(tool.read_build_info(dst)["version"], expected)

    def test_sync_preserves_local_scenarios(self):
        root = Path(__file__).resolve().parents[1]
        sync = runpy.run_path(str(root / "打包便携版.py"))["sync_sources"]
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)
            dst = src / "dist"
            (src / "plc_simulator").mkdir()
            (src / "scenarios").mkdir()
            (dst / "scenarios").mkdir(parents=True)
            (dst / "last_session.json").write_bytes(b"session")
            (dst / "scenarios/local.json").write_bytes(b"local")
            (dst / "scenarios/a.json").write_bytes(b"custom")
            (src / "scenarios/a.json").write_bytes(b"default")
            with patch.dict(sync.__globals__, HERE=src, DIST=dst, toolver=None):
                sync()
                (src / "scenarios/new.json").write_bytes(b"new")
                sync()
            self.assertEqual((dst / "scenarios/a.json").read_bytes(), b"custom")
            self.assertEqual((dst / "scenarios/local.json").read_bytes(), b"local")
            self.assertEqual((dst / "scenarios/new.json").read_bytes(), b"new")
            self.assertEqual((dst / "last_session.json").read_bytes(), b"session")
