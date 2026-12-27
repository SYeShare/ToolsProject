"""主控机追溯窗口。归档读取和本地查询都不占用 GUI 线程。"""
from __future__ import annotations

from datetime import datetime, time as midnight, timedelta
from queue import Empty
import time

from PySide6.QtCore import QDate, QTimer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDateEdit, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMenu, QSystemTrayIcon, QTabWidget, QVBoxLayout, QWidget,
)

from common import Inbox, button, clock, label, put, table, GREEN, AMBER, RED
from configuration import Setup
from database import Query, Totals, report
from detail import Detail
from domain import Health
from startup import DB, persist
from workers import Collectors
from trace_page import TracePage

PAGE = 150


def choice(items):
    combo = QComboBox()
    combo.addItems(items)
    return combo


def day_picker():
    picker = QDateEdit(QDate.currentDate())
    picker.setDisplayFormat("yyyy-MM-dd")
    picker.setCalendarPopup(True)
    return picker


class Window(QMainWindow):
    def __init__(self, settings, version):
        super().__init__()
        self.setWindowTitle("产线工件追溯")
        self.resize(1250, 785)
        self.inbox = Inbox(self)
        self.cfg = settings
        self.collectors = None
        self.generation = 0
        self.busy = False
        self.dirty = False
        self.exiting = False
        self.paused = False
        self.today = QDate.currentDate()
        self.last_query = 0
        self.query = None
        self.report = None
        self.build(version)
        self.make_tray()
        self.install(settings)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(750)

    def build(self, version):
        central = QWidget()
        self.setCentralWidget(central)
        main = QVBoxLayout(central)
        main.setContentsMargins(20, 15, 20, 12)
        main.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label("产线工件追溯", "title"))
        top.addSpacing(10)
        self.sync = label("")
        top.addWidget(self.sync)
        top.addStretch()
        self.pause_btn = button("暂停采集", self.pause)
        self.now_btn = button("立即采集", self.collect)
        for btn in (self.pause_btn, self.now_btn, button("产线配置", self.setup, True)):
            top.addWidget(btn)
        main.addLayout(top)
        metrics = QHBoxLayout()
        self.values = []
        for title, color in (("工件总数", "#193446"), ("全站 OK", GREEN),
                             ("含 NG 工件", RED), ("记录到齐", "#156e8b"), ("疑似剔除", AMBER)):
            card = QFrame()
            card.setObjectName("card")
            items = QVBoxLayout(card)
            items.setContentsMargins(15, 10, 12, 10)
            items.addWidget(label(title))
            metric = label("—", "metric")
            metric.setStyleSheet(f"color: {color}")
            items.addWidget(metric)
            self.values.append(metric)
            metrics.addWidget(card)
        main.addLayout(metrics)
        shortcuts = QHBoxLayout()
        self.shortcuts = {}
        shortcuts.addWidget(label("按检测日期"))
        for name in ("NG 检测", "无条码", "无条码 NG", "缺站工件", "疑似重复触发"):
            control = button(name, lambda checked=False, key=name: self.focus_trace(key))
            self.shortcuts[name] = control
            shortcuts.addWidget(control, 1)
        main.addLayout(shortcuts)
        filters = QGridLayout()
        filters.setHorizontalSpacing(8)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("输入条码，回车查询")
        self.search.returnPressed.connect(self.search_now)
        self.start, self.end = day_picker(), day_picker()
        self.all_dates = QCheckBox("不限日期")
        self.all_dates.toggled.connect(self.start.setDisabled)
        self.all_dates.toggled.connect(self.end.setDisabled)
        first = QHBoxLayout()
        for w in (self.search, self.start, QLabel("至"), self.end, self.all_dates,
                  button("查询", self.search_now, True), button("重置", self.reset)):
            first.addWidget(w)
        first.setStretch(0, 1)
        filters.addLayout(first, 0, 0)
        self.quality = choice(["全部质量", "OK", "NG", "NA", "待定"])
        self.states = choice(["全部流转状态", "流转中", "已到齐", "疑似剔除", "工位未齐", "缺站记录", "待同步"])
        self.station = QComboBox()
        self.station_value = choice(["所有已到结果", "OK", "NG", "NA", "部分", "部分NG", "—"])
        self.station.currentIndexChanged.connect(lambda i: self.station_value.setEnabled(i > 0))
        second = QHBoxLayout()
        for w in (self.quality, self.states, self.station, self.station_value):
            w.setMinimumWidth(110)
            second.addWidget(w)
        second.addStretch()
        self.policy = label("")
        second.addWidget(self.policy)
        filters.addLayout(second, 1, 0)
        main.addLayout(filters)
        self.empty = label("", wrap=True)
        self.empty.setStyleSheet("background: #fff4da; color: #7a460c; padding: 8px; border-radius: 5px;")
        self.empty.hide()
        main.addWidget(self.empty)
        self.tabs = QTabWidget()
        self.pieces = table([])
        self.pieces.cellDoubleClicked.connect(self.open_piece)
        self.stats = table(["工位", "已见工件", "OK", "NG", "NA", "部分", "未见", "有效良率"])
        self.stats.setColumnWidth(0, 150)
        self.inspections = table(["工位", "检测次数", "NG 次数", "无条码", "无条码 NG", "缺站工件", "疑似重复触发", "检测良率"])
        for i, width in enumerate((155, 120, 114, 115, 125, 120, 150)):
            self.inspections.setColumnWidth(i, width)
        self.trace_page = TracePage()
        self.sources = table(["数据源", "检测流程", "采集", "本轮新增", "累计采集", "有效记录",
                              "异常记录", "最近检测时间", "最近轮询", "文件 / 诊断"])
        for i, width in enumerate((118, 118, 86, 86, 86, 86, 86, 165, 165, 260)):
            self.sources.setColumnWidth(i, width)
        self.tabs.addTab(self.pieces, "工件记录")
        self.tabs.addTab(self.stats, "工位统计")
        self.tabs.addTab(self.sources, "采集状态")
        self.tabs.addTab(self.trace_page, "异常记录")
        self.tabs.addTab(self.inspections, "检测统计")
        self.tabs.currentChanged.connect(self.tab_hint)
        main.addWidget(self.tabs, 1)
        self.onboard = button("首次使用  ·  配置工程目录和工位流程", self.setup, True)
        main.addWidget(self.onboard)
        bottom = QHBoxLayout()
        self.info = label("")
        self.info.setWordWrap(True)
        bottom.addWidget(self.info, 1)
        self.prev = button("上一页", lambda: self.change_page(-1))
        self.next = button("下一页", lambda: self.change_page(1))
        self.page_no = label("")
        bottom.addWidget(self.prev)
        bottom.addWidget(self.page_no)
        bottom.addWidget(self.next)
        bottom.addSpacing(10)
        bottom.addWidget(label("v" + version))
        main.addLayout(bottom)

    def make_tray(self):
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip("产线工件追溯")
        self.tray_menu = QMenu(self)
        self.tray_menu.addAction("打开追溯窗口", self.restore)
        self.tray_menu.addAction("完全退出", self.quit_all)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.activate)

    def activate(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self.restore()

    def restore(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def in_tray(self):
        return self.cfg.tray and self.tray.isVisible() and QSystemTrayIcon.isSystemTrayAvailable()

    def quit_all(self):
        self.exiting = True
        QApplication.quit()

    def closeEvent(self, event):
        if not self.exiting and self.in_tray():
            event.ignore()
            self.hide()
        else:
            self.shutdown()
            event.accept()

    def shutdown(self):
        self.exiting = True
        self.timer.stop()
        self.inbox.timer.stop()
        if self.collectors:
            self.collectors.close()
        self.tray.hide()

    def setup(self):
        dlg = Setup(self, self.cfg, lambda after: persist(self.cfg, after))
        if dlg.exec():
            self.install(dlg.settings)
        dlg.deleteLater()

    def install(self, settings):
        self.cfg = settings
        self.route = settings.route()
        self.streams = settings.streams()
        self.tray.setVisible(settings.tray and QSystemTrayIcon.isSystemTrayAvailable())
        self.onboard.setVisible(not bool(self.route))
        names = [s.name for s in self.route]
        self.station.clear()
        self.station.addItems(["全部工位", *names])
        self.station_value.setCurrentIndex(0)
        self.station_value.setEnabled(False)
        self.pieces.setRowCount(0)
        headers = ["工件条码", *names, "质量", "流转状态", "最近检测时间", "说明"]
        self.pieces.setColumnCount(len(headers))
        self.pieces.setHorizontalHeaderLabels(headers)
        self.pieces.setColumnWidth(0, 190)
        for i, text in enumerate(names, 1):
            self.pieces.setColumnWidth(i, max(93, self.fontMetrics().horizontalAdvance(text) + 38))
        for i, w in enumerate((82, 110, 172, 240), len(names) + 1):
            self.pieces.setColumnWidth(i, w)
        active = sum(s.seconds > 0 for s in self.route)
        self.policy.setText(f"{len(names)} 个工位    ·    {active} 个超时区间" if active else
                            f"{len(names)} 个工位    ·    超时推断未启用")
        self.report = None
        self.empty.hide()
        self.stats.setRowCount(0)
        self.inspections.setRowCount(0)
        self.trace_page.configure(DB, settings)
        for name, control in self.shortcuts.items():
            control.setText(name + "   —")
        self.reset(defer=True)
        self.begin(False)

    def begin(self, paused):
        if self.collectors:
            self.collectors.close()
        self.paused = paused
        self.collectors = None if paused else Collectors(DB, self.cfg)
        self.health = {}
        self.synced = set()
        self.healthy = {}
        self.now_btn.setEnabled(bool(self.streams) and not paused)
        self.pause_btn.setEnabled(bool(self.streams))
        self.pause_btn.setText("继续采集" if paused else "暂停采集")
        self.generation += 1
        self.dirty = True
        self.status_token = None
        self.sync_status()
        self.refresh()

    def pause(self):
        self.begin(not self.paused)

    def collect(self):
        if self.collectors:
            self.collectors.request()

    def sync_status(self):
        now = time.time()
        token = tuple((k, h, h.ready(now, self.cfg.interval)) for k, h in self.health.items())
        if self.status_token == token:
            return
        self.status_token = token
        self.sources.setRowCount(len(self.streams))
        ready = {}
        for i, (key, (src, b)) in enumerate(self.streams.items()):
            h = self.health.get(key, Health())
            if h.ready(now, self.cfg.interval):
                ready[key] = h.scanned
            status = "暂停" if self.paused else "正常" if key in ready else h.kind or "需关注"
            note = "已暂停" if self.paused else h.problem or (h.filename if key in ready else "轮询超时，等待恢复")
            totals = self.report.totals.get(key, Totals()) if self.report else Totals()
            counts = (totals.valid + totals.rejected, totals.valid, totals.rejected)
            values = (src.name, b.flow, status, h.added, *counts, clock(totals.latest), clock(h.scanned), note)
            for j, v in enumerate(values):
                hint = src.folder if j == 0 else note if j in (2, 6) else ""
                put(self.sources, i, j, v, hint, center=2 <= j <= 8)
        # 空码等警告仍允许核对已完成扫描的文件，但不恢复超时剔除推断。
        synced = set(ready) | {k for k, h in self.health.items()
                               if h.kind == "警告" and 0 <= now - h.scanned <= max(20, self.cfg.interval * 3)}
        if self.healthy.keys() != ready.keys() or self.synced != synced:
            self.dirty = True
        self.healthy = ready
        self.synced = synced
        count = len(self.streams)
        warnings = sum(h.kind == "警告" for h in self.health.values())
        warning_text = f"   ·   警告 {warnings}" if warnings else ""
        self.sync.setText("采集暂停" if self.paused else
                          f"正常 {len(ready)} / {count} 个流程{warning_text}   ·   每 {self.cfg.interval} 秒采集"
                          if count else "尚未配置数据源")
        self.sync.setStyleSheet(f"color: {GREEN if count and len(ready) == count else AMBER}")
        self.tabs.setTabText(2, "采集状态" if len(ready) == count else f"采集状态  ·  {count-len(ready)}")

        self.show_empty()

    def show_empty(self):
        result = self.report
        if self.tabs.currentIndex() >= 2 or not self.route or not result or result.rows:
            self.empty.hide()
            return
        states = {h.kind for h in self.health.values()}
        if result.trace.counts["无条码"] and not (result.trace.counts["检测次数"] - result.trace.counts["无条码"]):
            msg = "当前日期只有无条码记录，无法关联工件。点击上方“无条码”查看检测明细。"
        elif result.available_dates:
            first, last = result.available_dates
            msg = (f"所选日期没有检测记录。当前路线已有数据从 {clock(first)[:10]} 到 {clock(last)[:10]}，"
                   "请勾选“不限日期”后查询，或点击“重置”。")
        elif any(t.valid for t in result.totals.values()):
            msg = "已采集数据，当前筛选没有匹配工件。请核对条码、质量、流转状态和工位，或点击“重置”。"
        elif self.paused:
            msg = "采集已暂停，当前路线暂无本地记录。点击“继续采集”后查看。"
        elif "读取失败" in states:
            msg = "读取失败，请在“采集状态”核对目录、共享权限及文件格式。"
        elif "列异常" in states:
            msg = "条码列缺失或重名，请在“工位与顺序”核对绑定的完整列名。"
        elif any(t.rejected for t in result.totals.values()):
            msg = "已读到异常记录，尚无可关联工件。请在“采集状态”检查条码列、空码和数据格式。"
        elif "无文件" in states:
            msg = "未找到匹配文件，请检查工程的 CSV 目录、流程名称和读取文件起始日。"
        elif len(self.health) < len(self.streams) or "补采中" in states:
            msg = "正在采集，等待首批有效记录。"
        else:
            msg = "尚未采集到有效记录，请查看“采集状态”并确认数据选择 CSV 已写入检测结果。"
        self.empty.setText(msg)
        self.empty.show()

    def tick(self):
        if self.exiting:
            return
        if self.today != QDate.currentDate():
            if (self.start.date() == self.end.date() == self.today
                    and not self.all_dates.isChecked()):
                self.start.setDate(QDate.currentDate())
                self.end.setDate(QDate.currentDate())
                self.search_now()
            self.today = QDate.currentDate()
        if self.collectors:
            while True:
                try:
                    data = self.collectors.results.get_nowait()
                except Empty:
                    break
                if any(h.added or h.changed for h in data.values()):
                    self.dirty = True
                self.health.update(data)
        self.sync_status()
        elapsed = time.monotonic() - self.last_query
        if (not self.paused and any(s.seconds for s in self.route)
                and elapsed >= self.cfg.interval and self.report and self.report.waiting):
            self.dirty = True
        if self.dirty and self.isVisible() and elapsed >= 1.5:
            self.refresh()

    def reset(self, _checked=False, *, defer=False):
        self.start.setDate(QDate.currentDate())
        self.end.setDate(QDate.currentDate())
        self.all_dates.setChecked(True)
        self.trace_page.reset()
        self.search.clear()
        for combo in (self.quality, self.states, self.station, self.station_value):
            combo.setCurrentIndex(0)
        self.search_now(defer=defer)

    def search_now(self, _checked=False, *, defer=False):
        if self.all_dates.isChecked():
            start, end = -1e15, 1e15
        else:
            days = self.start.date().toPython(), self.end.date().toPython()
            if days[0] > days[1]:
                self.info.setText("起始日不能晚于结束日")
                return
            start = datetime.combine(days[0], midnight.min).timestamp()
            end = datetime.combine(days[1] + timedelta(days=1), midnight.min).timestamp()

        def selected(combo):
            return combo.currentText() if combo.currentIndex() > 0 else ""

        self.query = Query(start, end, self.search.text().strip(), selected(self.quality),
                           selected(self.states), self.station.currentIndex() - 1, selected(self.station_value))
        self.generation += 1
        self.dirty = True
        self.page = 0
        if not defer:
            self.refresh()

    def refresh(self):
        if self.busy or not self.query:
            return
        self.last_query = time.monotonic()
        self.busy = True
        self.dirty = False
        gen = self.generation
        query, stages, healthy = self.query, self.route, self.healthy
        repeat_ms, synced = self.cfg.repeat_ms, self.synced

        def show(data, error):
            self.busy = False
            if gen != self.generation:
                self.refresh()
                return
            if error:
                self.info.setText(f"查询失败，请重试。 {error}")
                return
            self.report = data
            self.status_token = None
            self.sync_status()
            counts = data.counts
            for field, value in zip(self.values, [len(data.rows), counts["OK"], counts["NG"],
                                                  counts["已到齐"], counts["疑似剔除"]]):
                field.setText(f"{value:,}")
            trace = data.trace
            for name, control in self.shortcuts.items():
                count = trace.counts[name]
                control.setText(f"{name}   {count:,}")
                color = RED if "NG" in name else AMBER
                control.setStyleSheet(f"color: {color};" if count else "")
            self.trace_page.update_items(trace.items)
            self.inspections.setRowCount(len(stages))
            self.stats.setRowCount(len(stages))
            for i, (station, group) in enumerate(zip(stages, data.stations)):
                station_counts = trace.stations[station.name]
                total = station_counts["OK"] + station_counts["NG"]
                yield_text = f'{station_counts["OK"] / total:.2%}' if total else "—"
                metrics = (station.name, station_counts["检测次数"], station_counts["NG"],
                           station_counts["无条码"], station_counts["无条码 NG"], station_counts["缺站"],
                           station_counts["疑似重复触发"], yield_text)
                for j, value in enumerate(metrics):
                    put(self.inspections, i, j, value, center=j > 0)
                valid = group["OK"] + group["NG"]
                rate = f'{group["OK"] / valid:.2%}' if valid else "—"
                values = (station.name, len(data.rows) - group["—"], group["OK"], group["NG"],
                          group["NA"], group["部分"] + group["部分NG"], group["—"], rate)
                for j, v in enumerate(values):
                    put(self.stats, i, j, v, center=j > 0)
            self.render()
            self.tab_hint()

        self.inbox.run(lambda: report(DB, stages, healthy, query, repeat_ms, synced), show)

    def focus_trace(self, name):
        self.tabs.setCurrentWidget(self.trace_page)
        self.trace_page.select_kind("缺站" if name == "缺站工件" else name)

    def tab_hint(self):
        tab = self.tabs.currentIndex()
        self.show_empty()
        if tab == 3:
            threshold = f"{self.cfg.repeat_ms / 1000:g} 秒" if self.cfg.repeat_ms else "关闭"
            self.info.setText(f"仅共用查询日期 · 重复阈值 {threshold}。缺站按工件计数、按工位展开。请核对归档覆盖范围，缺记录不等于漏检。")
        elif tab == 4:
            self.info.setText("按查询日期统计原始周期，含无条码。检测良率 = OK / (OK + NG)。缺站和重复触发不增加检测次数。")
        elif tab == 2:
            self.info.setText("累计采集 = 有效周期 + 异常行，不受查询筛选影响。悬停查看诊断。警告与读取失败时暂停该流程的超时推断。")
        elif tab == 1:
            self.info.setText("按筛选范围内的条码去重。部分含部分 NG，有效良率 = OK / (OK + NG)。")
        else:
            self.info.setText("双击查看检测明细和图片。质量与流转单独统计，疑似剔除只代表超时未见后站记录。")
        for item in (self.prev, self.page_no, self.next):
            item.setVisible(tab == 0)

    def change_page(self, step):
        if self.report:
            self.page += step
            self.render()

    def render(self):
        all_rows = self.report.rows
        pages = max(1, (len(all_rows) + PAGE - 1) // PAGE)
        self.page = min(max(0, self.page), pages - 1)
        self.prev.setEnabled(self.page > 0)
        self.next.setEnabled(self.page + 1 < pages)
        self.page_no.setText(f"{self.page+1} / {pages}")
        block = all_rows[self.page * PAGE:(self.page + 1) * PAGE]
        view = self.pieces
        current = view.item(view.currentRow(), 0)
        selected = current.text() if current else None
        view.setUpdatesEnabled(False)
        try:
            view.setRowCount(len(block))
            view.clearSelection()
            for i, p in enumerate(block):
                note = p.hint + ("  ·  同流程多周期，待核对" if p.repeated else "")
                if p.code in self.report.trace.repeated:
                    note += "  ·  疑似重复触发"
                values = (p.code, *p.cells, p.quality, p.state, clock(p.at), note)
                for j, value in enumerate(values):
                    put(view, i, j, value, center=0 < j <= len(self.route) + 2)
                if p.code == selected:
                    view.selectRow(i)
        finally:
            view.setUpdatesEnabled(True)

    def open_piece(self, row, col):
        if not self.report:
            return
        index = self.page * PAGE + row
        if index >= len(self.report.rows):
            return
        station = self.route[col - 1].name if 1 <= col <= len(self.route) else ""
        dlg = Detail(self, DB, self.report.rows[index], self.cfg, station)
        dlg.exec()
        dlg.deleteLater()
