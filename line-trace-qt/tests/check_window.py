"""显式启动真实 Qt 窗口，在独立测试目录验证采集、配置、查询和看图。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtGui import QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget, QMessageBox
from common import STYLE
from configuration import Setup, StationEdit
from database import initialize
from detail import Detail
from domain import Settings
from line072 import code, make_line, deliver_late
import window
import startup


def pump(ms):
    # 使用和正式窗口相同的事件循环，让后台 Python 采集线程有机会处理每一行。
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait(predicate, message, seconds=16):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        pump(35)
        if predicate():
            return
    raise AssertionError(message)


def grab(widget, name):
    pump(120)
    view = widget.grab().toImage()
    if view.width() > 1150:
        view = view.scaledToWidth(1150, Qt.TransformationMode.SmoothTransformation)
    out = ROOT / "build" / "ui-check"
    out.mkdir(parents=True, exist_ok=True)
    for quality in (86, 73, 57, 42):
        dest = out / (name + ".jpg")
        assert view.save(str(dest), "JPG", quality)
        if dest.stat().st_size < 65000:
            break
    print("render", name, widget.size().toTuple(), dest.stat().st_size, flush=True)


def check(app, root):
    data = root / "trace"
    data.mkdir()
    startup.SETTINGS = data / "settings.json"
    window.DB = data / "trace.sqlite3"
    initialize(window.DB)
    cfg = make_line(root / "sim")
    cfg.save(startup.SETTINGS)
    w = window.Window(Settings(), "QA")
    w.show()
    try:
        wait(lambda: w.isVisible() and w.onboard.isVisible(), "首次使用")
        grab(w, "start")
        editor = Setup(w, cfg, lambda c: c.save(startup.SETTINGS))
        editor.show()
        assert editor.roots.rowCount() == 5
        editor.tabs.setCurrentIndex(1)
        editor.stages.selectRow(1)
        editor.shift_station(-1)
        assert editor.settings.active()[0].name == "壳底焊前"
        editor.shift_station(1)
        editor.stages.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
        editor.tabs.setCurrentIndex(2)
        assert editor.pairs.rowCount() == 3 and editor.pairs.cellWidget(0, 2).value() == 0
        editor.tabs.setCurrentIndex(1)
        editor.stages.item(1, 0).setCheckState(Qt.CheckState.Checked)
        entry = StationEdit(editor, editor.sources(), cfg.stations[0], cfg.since)
        entry.show()
        entry.scan.click()
        wait(lambda:entry.scan.isEnabled(), "读取表头")
        assert entry.flow.count() == 2 and entry.column.currentText() == "工位会话.条码", entry.info.text()
        entry.bind()
        assert entry.listing.rowCount() == 2
        grab(entry, "binding")
        entry.reject()
        editor.tabs.setCurrentIndex(2)
        assert editor.pairs.cellWidget(0, 2).value() == 30
        assert editor.infer.isChecked()
        grab(editor, "route")
        editor.tabs.setCurrentIndex(3)
        assert not editor.tray.isChecked() and not editor.autorun.isChecked()
        editor.apply()
        assert Settings.load(startup.SETTINGS) == cfg
        began = time.monotonic()
        w.install(Settings.load(startup.SETTINGS))
        w.all_dates.setChecked(True)
        w.search_now()
        wait(lambda: w.report and len(w.report.rows) == 200 and w.report.counts["疑似剔除"] == 10,
             "五机汇总")
        print("sync seconds", round(time.monotonic() - began, 2), flush=True)
        assert len(w.healthy) == 10
        metrics = [x.text() for x in w.values]
        print("summary", metrics, w.sync.text(), flush=True)
        assert metrics == ["200", "140", "30", "170", "10"]
        grab(w, "dashboard")
        w.next.click()
        assert w.pieces.rowCount() == 50
        w.prev.click()
        assert w.pieces.rowCount() == 150
        w.tabs.setCurrentIndex(1)
        assert w.stats.item(1, 3).text() == "20"
        grab(w, "statistics")
        w.tabs.setCurrentIndex(2)
        assert all(w.sources.item(i, 2).text() == "正常" for i in range(10))
        grab(w, "sources")
        w.tabs.setCurrentIndex(0)
        w.quality.setCurrentText("NG")
        w.search_now()
        wait(lambda: w.pieces.rowCount() == 30, "NG 过滤")
        w.quality.setCurrentIndex(0)
        w.search.setText(code(7))
        QTest.keyClick(w.search, Qt.Key.Key_Return)
        wait(lambda: w.pieces.rowCount() == 1 and w.pieces.item(0, 0).text() == code(7), "条码查询")
        checked = []

        def inspect():
            dialog = app.activeModalWidget()
            try:
                assert isinstance(dialog, Detail)
                wait(lambda: len(dialog.rows) == 10, "工件详情")
                assert dialog.pictures.count() == 2 and dialog.pixmap is None
                for i in (0, 1):
                    dialog.pictures.setCurrentIndex(i)
                    dialog.read_btn.click()
                    wait(lambda: not dialog.loading, "图片预览")
                    assert dialog.pixmap is not None, dialog.tip.text()
                    checked.append(dialog.pixmap.toImage().pixelColor(150, 90).name())
                grab(dialog, "picture")
            finally:
                if dialog:
                    dialog.reject()

        QTimer.singleShot(120, inspect)
        w.pieces.cellDoubleClicked.emit(0, 2)
        assert checked == ["#999999", "#31bba1"], checked
        print("detail + images", checked, flush=True)
        w.pause_btn.click()
        assert w.paused
        w.search.setText(code(170))
        w.search_now()
        wait(lambda: w.report and len(w.report.rows) == 1 and w.report.rows[0].state == "待同步", "暂停")
        w.pause_btn.click()
        wait(lambda: w.report.rows and w.report.rows[0].state == "疑似剔除", "恢复")
        deliver_late(cfg)
        w.now_btn.click()
        wait(lambda: w.report.rows and w.report.rows[0].state == "已到齐", "自动修正")
        assert w.report.rows[0].quality == "NG"
        print("recovery", w.report.rows[0], flush=True)
    finally:
        w.shutdown()
        w.close()
        w.deleteLater()
        pump(250)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(STYLE)
    errors = []

    def guard():
        for modal in app.topLevelWidgets():
            if isinstance(modal, QMessageBox) and modal.isVisible():
                errors.append(modal.text())
                modal.reject()

    def trap(*error):
        errors.append("".join(traceback.format_exception(*error)))
        traceback.print_exception(*error)

    sys.excepthook = trap
    watchdog = QTimer()
    watchdog.timeout.connect(guard)
    watchdog.start(250)
    print("platform", app.platformName(), flush=True)
    try:
        with TemporaryDirectory(prefix="line-trace-qa-") as tmp:
            check(app, Path(tmp))
        assert not errors, errors
        print("Qt validation OK")
    except Exception:
        traceback.print_exc()
        sys.exit(1)
