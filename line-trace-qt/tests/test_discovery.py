"""只操作临时目录；共享路径只作字符串断言，不连接现场。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from discovery import (
    Location, barcode_choice, check_connection, checked_root, find_projects,
    plan_import, read_updater, remote_path,
)
from domain import Settings
from line072 import make_line


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_updater_paths(self):
        self.assertEqual(remote_path("PC1", r"D:\应用", ""), r"\\PC1\D$\应用")
        self.assertEqual(remote_path("PC2", "d:/应用", "C$"), r"\\PC2\D$\应用")
        self.assertEqual(remote_path("PC3", r"D:\应用", "生产"), r"\\PC3\生产\应用")
        self.assertEqual(remote_path("PC4", "自定义", "归档"), r"\\PC4\归档\自定义")
        self.assertEqual(remote_path("PC4", "", ""), "")
        for target in (r"..\其他", r"\\不同电脑\共享"):
            with self.assertRaises(ValueError):
                remote_path("PC4", target, "")
        for target in (r"D:\应用", r"\\PC2\共享", r"\\PC1", "相对路径"):
            with self.assertRaises(ValueError):
                checked_root(Location("远端", target, "PC1"))

    def test_read_only_config(self):
        data = self.root / "data"
        data.mkdir()
        fixtures = {
            "devices.json": [
                {"name": "一号", "ip": "PC1", "smb_auth": {"password": "dummy-test-only"}},
                {"ip": "PC2", "smb_share": "数据", "target_root": "结果", "enabled": False},
                {"ip": "PC3"}, {"ip": "PC4"}, {"ip": "非法/地址"},
            ],
            "config.json": {"default_target": r"D:\软件", "source_dir": "fallback"},
            "session.json": {"source_dir": str(self.root)},
        }
        for name, obj in fixtures.items():
            (data / name).write_text(json.dumps(obj), encoding="utf-8-sig")
        before = {p.name: p.read_bytes() for p in data.iterdir()}
        items, warnings = read_updater(self.root)
        self.assertEqual((items, warnings), read_updater(data))
        self.assertEqual(len(items), 5)
        self.assertEqual(len(warnings), 1)
        self.assertEqual(items[0].folder, str(self.root))
        self.assertEqual(items[1].folder, r"\\PC1\D$\软件")
        self.assertEqual(items[2].folder, r"\\PC2\数据\结果")
        self.assertFalse(items[2].enabled)
        self.assertNotIn("dummy-test-only", repr((items, warnings)))
        self.assertEqual(before, {p.name: p.read_bytes() for p in data.iterdir()})
        (data / "session.json").write_bytes(b"{")
        self.assertEqual(read_updater(data)[0][0].folder, "fallback")
        (data / "devices.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            read_updater(data)

    def test_five_machines_and_repeat_import(self):
        cfg = make_line(self.root)
        chosen = []
        for i, source in enumerate(cfg.sources):
            item = Location(source.name, str(self.root / f"PC{i}"))
            projects, issues = find_projects(item, cfg.since, Event())
            self.assertEqual(issues, [])
            self.assertEqual(len(projects), 1)
            project = projects[0]
            self.assertEqual(project.source.folder, source.folder)
            self.assertTrue(project.images)
            self.assertEqual(project.files, 6)
            self.assertEqual(len(project.columns), 2)
            self.assertNotEqual(project.modified, "—")
            chosen.append((project, [(f, names[barcode_choice(names)])
                                     for f, names in project.columns.items()]))
        sources, stages = plan_import([], [], chosen + chosen)
        self.assertEqual((len(sources), len(stages)), (5, 10))
        Settings(sources, stages).validate()
        cfg.stations[0].enabled = False
        self.assertEqual(plan_import(cfg.sources, cfg.stations, chosen), ([], []))
        self.assertFalse(cfg.stations[0].enabled)
        self.assertEqual(len(cfg.stations[0].bindings), 2)
        self.assertEqual(len(cfg.timeouts), 1)

    def test_custom_folder_and_header_errors(self):
        parent = self.root / "自定义保存"
        for name in ("工程1", "工程2", "Images/非工程", "子目录/非工程"):
            folder = parent / name / "CSV"
            folder.mkdir(parents=True)
            (folder / "数据选择_测量_2026-12-28_白班_02.csv").write_text(
                "周期ID,检测时间,最终判定,A.条码,B.条码\n", encoding="utf-8-sig")
            (folder / "数据选择_异常_2026-12-28.csv").write_bytes(b"unfinished")
            (folder / "检测结果_测量_2026-12-28.csv").write_bytes(b"ignored")
        projects, _ = find_projects(Location("主控", str(parent)), "2026-12-28", Event())
        self.assertEqual(len(projects), 2)
        project = projects[0]
        self.assertEqual(project.files, 2)
        self.assertFalse(project.images)
        self.assertIn("文件尚未写完", project.issues[0])
        self.assertEqual(barcode_choice(project.columns["测量"]), -1)
        with self.assertRaises(ValueError):
            plan_import([], [], [(project, [("测量", "")])])
        self.assertEqual(len(plan_import([], [], [(project, [])])[1]), 0)
        sources, stages = plan_import([], [], [(p, [("测量", "A.条码")]) for p in projects])
        self.assertNotEqual(stages[0].name, stages[1].name)
        Settings(sources, stages).validate()
        direct = Location("主控", str(parent / "工程1" / "CSV"))
        self.assertIn("可列出", check_connection(direct))
        older, _ = find_projects(direct, "2026-12-29", Event())
        self.assertEqual(older[0].files, 0)
        self.assertIn("起始日", older[0].issues[0])

    def test_error_and_cancellation(self):
        item = Location("本地", str(self.root))
        with patch("discovery.os.scandir", side_effect=PermissionError("禁止读取")):
            with self.assertRaises(PermissionError):
                check_connection(item)
            with self.assertRaises(PermissionError):
                find_projects(item, "2026-12-27", Event())
        (self.root / "CSV").mkdir()
        stop = Event()
        stop.set()
        self.assertEqual(find_projects(item, "2026-12-27", stop), ([], []))
