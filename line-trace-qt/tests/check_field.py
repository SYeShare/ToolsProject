"""手动指定现场样本目录，使用临时副本启动 Qt，核对双流程条码关联。只输出汇总。"""
from collections import Counter, defaultdict
import csv
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory

from check_window import QApplication, QFont, Qt, STYLE, pump, wait
from PySide6.QtCore import QDate, QTimer
from detail import Detail
from archive import PATTERN
from common import clock
from database import connection, initialize
from discovery import Location
from discovery_dialog import Discovery
from domain import Settings
from workers import drain_background
import window


def check(root, samples):
    # 独立按原始表头和完整条码统计，不通过被测采集器生成预期值。
    folder = root / "工程" / "CSV"
    folder.mkdir(parents=True)
    codes = defaultdict(dict)
    seen = defaultdict(set)
    skipped = Counter()
    latest = defaultdict(float)
    days = defaultdict(set)
    files = 0
    cycles = defaultdict(list)
    for src in sorted(samples.glob("*.csv")):
        match = PATTERN.fullmatch(src.name)
        if not match:
            continue
        files += 1
        flow = match[1]
        dest = folder / src.name
        copyfile(src, dest)
        with dest.open(encoding="utf-8-sig", newline="") as handle:
            rows = csv.reader(handle)
            header = next(rows)
            if header[0] == "检测总数":
                header = next(rows)
            column = next(i for i, field in enumerate(header) if field.endswith("捕获/写入时为本槽条码"))
            for row in rows:
                when = datetime.fromisoformat(row[1])
                latest[flow] = max(latest[flow], when.timestamp())
                code = row[column].strip()
                cycles[flow].append((when, "" if code.upper() == "NO_CODE" else code, row[0], row[2]))
                if not row[0].strip() or not code or code.upper() == "NO_CODE":
                    skipped[flow] += 1
                    continue
                seen[flow].add(row[0].strip())
                days[when.date()].add(code)
                if codes[flow].get(code) != "NG":
                    codes[flow][code] = row[2]
    assert len(codes) == 2 and files
    all_codes = set.union(*(set(group) for group in codes.values()))
    both = set.intersection(*(set(group) for group in codes.values()))
    assert both
    valid = sum(map(len, seen.values()))
    window.DB = root / "trace.sqlite3"
    initialize(window.DB)
    since = min(days).isoformat()
    dlg = Discovery(None, [], [], since)
    dlg.show()
    try:
        dlg.add_location(Location("测试", str(folder.parent)))
        dlg.scan.click()
        wait(lambda: dlg.scan.isEnabled(), "发现工程")
        assert dlg.tree.topLevelItemCount() == 1
        project = dlg.tree.topLevelItem(0)
        assert project.childCount() == 2
        for i in range(2):
            child = project.child(i)
            picker = dlg.tree.itemWidget(child, 1)
            assert picker.currentText().endswith("捕获/写入时为本槽条码")
            child.setCheckState(0, Qt.CheckState.Checked)
        dlg.confirm.click()
        cfg = Settings(dlg.added, dlg.stages, since=since, interval=2)
        cfg.validate()
    finally:
        dlg.close()
        dlg.deleteLater()

    w = window.Window(cfg, "QA")
    w.show()
    try:
        wait(lambda: w.report and len(w.report.rows) == len(all_codes)
             and sum(t.valid for t in w.report.totals.values()) == valid and not w.busy,
             "完整采集", 45)
        assert w.all_dates.isChecked() and w.pieces.isVisible() and w.pieces.rowCount()
        assert int(w.values[0].text().replace(",", "")) == len(all_codes)
        assert w.pieces.item(0, 0).text() == w.report.rows[0].code
        assert w.report.counts["已到齐"] == len(both)
        assert {p.code for p in w.report.rows} == all_codes
        names = [s.name for s in cfg.stations]
        for piece in w.report.rows:
            assert piece.cells == tuple(codes[name].get(piece.code, "—") for name in names)
        print("files", files, "valid", valid, "skipped", sum(skipped.values()),
              "unique", len(all_codes), "linked", len(both), "metrics", [x.text() for x in w.values])
        w.tabs.setCurrentIndex(2)
        pump(120)
        assert w.sources.isVisible()
        wait(lambda: len(w.synced) == 2 and not w.busy and not w.dirty, "两个流程完成扫描")
        expected_pairs = set()
        for flow, records in cycles.items():
            last = {}
            for when, code, cycle, verdict in sorted(records):
                if code:
                    last.pop("", None)
                if code in last and (when - last[code][0]).total_seconds() <= 2:
                    expected_pairs.add((last[code][1], cycle))
                last[code] = when, cycle
        trace = w.report.trace
        assert trace.counts["无条码"] == sum(skipped.values())
        assert trace.counts["无条码 NG"] == sum(not c and v == "NG" for rs in cycles.values() for _, c, _, v in rs)
        assert trace.counts["NG 检测"] == sum(v == "NG" for rs in cycles.values() for _, _, _, v in rs)
        assert {f.cycles for f in trace.items if len(f.cycles) == 2} == expected_pairs
        assert {f.code for f in trace.items if f.kind == "缺站"} == set(codes[names[1]]) - set(codes[names[0]])
        print("trace", dict(trace.counts), "paired without barcode",
              sum(not x.code and len(x.cycles) == 2 for x in trace.items), flush=True)
        page = w.trace_page
        for name in ("NG 检测", "无条码", "无条码 NG", "缺站工件", "疑似重复触发"):
            w.shortcuts[name].click()
            assert page.isVisible() and len(page.filtered) == trace.counts[name], name
            if not page.block:
                continue
            selected = page.block[0]
            checked = []

            def inspect():
                dialog = QApplication.activeModalWidget()
                try:
                    assert isinstance(dialog, Detail)
                    wait(lambda: bool(dialog.rows), "加载异常详情")
                    assert dialog.cells.rowCount() > 0
                    if selected.cycles:
                        assert tuple(e["cycle"] for _, _, e in dialog.rows) == selected.cycles
                    if not selected.code:
                        assert "行" in dialog.source_label.text()
                    checked.append(True)
                finally:
                    if dialog:
                        dialog.reject()

            QTimer.singleShot(70, inspect)
            page.listing.cellDoubleClicked.emit(0, 0)
            assert checked
        w.tabs.setCurrentWidget(w.inspections)
        assert sum(int(w.inspections.item(i, 2).text()) for i in range(2)) == trace.counts["NG 检测"]
        w.tabs.setCurrentIndex(2)
        previous = w.report.totals
        for i, name in enumerate(names):
            values = [w.sources.item(i, j).text() for j in range(10)]
            assert values[1] == name
            assert list(map(int, values[4:7])) == [len(seen[name]) + skipped[name], len(seen[name]), skipped[name]]
            assert values[7] == clock(latest[name])
            if skipped[name]:
                assert values[2] == "警告" and "条码" in values[9]
            print("flow", i + 1, values[2], values[4:8])
        w.now_btn.click()
        wait(lambda: all(not h.added for h in w.health.values()), "重复轮询")
        w.tabs.setCurrentIndex(0)
        w.all_dates.setChecked(False)
        day = QDate.fromString(max(days).isoformat(), "yyyy-MM-dd")
        w.start.setDate(day.addYears(1).addDays(-2))
        w.end.setDate(day.addYears(1))
        w.search_now()
        wait(lambda: w.empty.isVisible() and not w.busy, "错误年份提示")
        assert "不限日期" in w.empty.text() and since in w.empty.text()
        assert not w.pieces.rowCount() and w.report.totals == previous
        assert not w.report.trace.items
        print("date hint", w.empty.text())
        w.start.setDate(day)
        w.end.setDate(day)
        w.search_now()
        wait(lambda: not w.busy and not w.empty.isVisible(), "指定日期查询")
        assert {p.code for p in w.report.rows} == days[max(days)]
        print("last day", len(w.report.rows), "linked", w.report.counts["已到齐"], dict(w.report.trace.counts))
        w.search.setText("NO-MATCH-FIELD-TEST")
        w.search_now()
        wait(lambda: w.empty.isVisible() and "筛选" in w.empty.text(), "其他条件无匹配")
        w.reset()
        wait(lambda: w.all_dates.isChecked() and len(w.report.rows) == len(all_codes)
             and not w.empty.isVisible(), "重置")
        with connection(window.DB) as con:
            assert con.execute("select count(*) from event").fetchone()[0] == valid
            assert con.execute("pragma integrity_check").fetchone()[0] == "ok"
        print("Qt field validation OK", flush=True)
    finally:
        w.shutdown()
        w.close()
        w.deleteLater()
        pump(200)
        drain_background()


if __name__ == "__main__":
    samples = Path(sys.argv[1])
    assert samples.is_dir()

    def hashes():
        return {p.name: sha256(p.read_bytes()).digest() for p in samples.glob("*.csv")}

    before = hashes()
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(STYLE)
    with TemporaryDirectory(prefix="line-qa-") as tmp:
        check(Path(tmp), samples)
    assert hashes() == before
    print("source hashes unchanged; temporary copy removed")
