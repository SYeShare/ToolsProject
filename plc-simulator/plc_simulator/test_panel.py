"""Long-test controls; all widget updates run on the GUI thread."""
import time
from collections import deque
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QCheckBox,
                                QSpinBox, QTableWidget, QTableWidgetItem, QAbstractItemView)
from .core.endurance import Archive
from PySide6.QtWidgets import QComboBox
from .monitor import Trend
from .core.stats import Event
from .core.timing import HEADERS, timing_rows


class TestPanel(QDialog):
    def __init__(self, owner, root):
        super().__init__(owner)
        self.root = root
        self.bus = owner.engine.events
        self.setWindowTitle("长测与耗时统计")
        self.resize(1040, 480)
        self.running = False
        self.deadline = None
        self.archives = []
        self.errors = deque(maxlen=4)
        layout = QVBoxLayout(self)
        options = QHBoxLayout()
        self.record = QCheckBox("自动记录并导出")
        self.strict = QCheckBox("严格匹配 JSON seq")
        self.strict.setToolTip("每条指令需包含 {seq}，所有回复含 BUSY 均需返回对应 seq。普通文本协议请勿勾选。")
        self.duration = QSpinBox()
        self.duration.setRange(0, 525600)
        self.duration.setSpecialValueText("不限时")
        self.duration.setSuffix(" 分钟")
        self.slow = QSpinBox()
        self.slow.setRange(0, 600000)
        self.slow.setValue(1000)
        self.slow.setSpecialValueText("关闭")
        self.slow.setSuffix(" ms")
        for w in (self.record, QLabel("慢回复阈值"), self.slow, QLabel("运行时长"), self.duration, self.strict):
            options.addWidget(w)
        layout.addLayout(options)
        controls = QHBoxLayout()
        self.sync_mode = QComboBox()
        self.sync_mode.addItems(["独立循环", "同步启动", "每组同步"])
        self.sync_mode.setToolTip("仅适用于启动全部。首次从启动起计时，后续从首个连接就绪计时。每组同步时停止一组将结束整批同步。")
        self.sync_timeout = QSpinBox()
        self.sync_timeout.setRange(1, 3600)
        self.sync_timeout.setValue(30)
        self.sync_timeout.setSuffix(" 秒")
        self.fault = QSpinBox()
        self.fault.setRange(0, 1000000)
        self.fault.setSpecialValueText("关闭")
        self.fault.setSuffix(" 组")
        self.fault.setToolTip("仅等回复，模拟每 N 组忽略一次首条业务回复，可能造成超时。仅供隔离测试。")
        self.monitor = QCheckBox("资源监控")
        self.pid = QSpinBox()
        self.pid.setRange(0, 2147483647)
        self.pid.setSpecialValueText("仅本进程")
        for w in (self.sync_mode, QLabel("同步超时"), self.sync_timeout,
                  QLabel("模拟漏收首条 · 每"), self.fault, self.monitor, QLabel("目标 PID"), self.pid):
            controls.addWidget(w)
        layout.addLayout(controls)
        self.trend = Trend()
        layout.addWidget(self.trend)
        self.resources = QLabel()
        self.resources.setWordWrap(True)
        layout.addWidget(self.resources)
        layout.addWidget(QLabel("启动前设置，作用于本次所有连接。到时按主界面的停止选项执行。双击列分隔线可调整列宽。"))
        layout.addWidget(QLabel("整组仅统计等回复模式。正常指通信成功，含业务 NG。耗时只计正常样本，P95 / P99 取最近 2048 次。"))
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setColumnWidth(0, 160)
        for i in range(1, len(HEADERS)):
            self.table.setColumnWidth(i, 76)
        layout.addWidget(self.table)
        self.info = QLabel()
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.path_label = QLabel("输出目录：" + str(root))
        self.path_label.setWordWrap(True)
        layout.addWidget(self.path_label)

    def set_running(self, value):
        self.running = value
        for w in (self.duration, self.record, self.strict, self.slow, self.sync_mode,
                  self.sync_timeout, self.fault, self.monitor, self.pid):
            w.setEnabled(not value)

    def begin(self):
        if self.running:
            return
        self.set_running(True)
        self.bus.lost = 0
        self.bus.strict = self.strict.isChecked()
        self.bus.fault_every = self.fault.value()
        self.trend.clear()
        self.resources.clear()
        minutes = self.duration.value()
        self.deadline = time.monotonic() + minutes*60 if minutes else None
        if self.record.isChecked():
            log = Archive(self.root, self.slow.value())
            self.archives.append(log)
            self.bus.archive = log
            self.path_label.setText(str(log.path))
            log.start()

    def finish(self, rows):
        self.set_running(False)
        self.deadline = None
        if self.bus.archive:
            log, self.bus.archive = self.bus.archive, None
            log.close_run(rows)

    def shutdown(self):
        for log in self.archives:
            log.join(timeout=5)

    def update_rows(self, rows):
        if self.running:
            self.trend.record(rows)
            if self.monitor.isChecked():
                note = self.trend.resource_text(self.pid.value())
                if note:
                    self.resources.setText(note)
                    self.bus.put(Event(time.time(), "", "系统", "resources", -1, -1., 0, note))
        if self.running and not self.parent().engine.running_workers():
            self.finish(rows)
        if self.deadline and time.monotonic() >= self.deadline:
            self.deadline = None
            self.parent()._stop_all()
        for log in self.archives[:]:
            if not log.is_alive():
                self.archives.remove(log)
                if log.error or log.lost:
                    self.errors.append(f"{log.path.name} · 漏记 {log.lost} · {log.error}")
        lost = sum(log.lost for log in self.archives)
        warnings = list(self.errors)
        if lost:
            warnings.append(f"写入漏记 {lost}")
        if self.bus.lost:
            warnings.append(f"界面队列丢弃 {self.bus.lost}")
        issue = " / ".join(warnings)
        self.parent().btn_timing.setText("长测与耗时 ⚠" if issue else "长测与耗时")
        self.parent().btn_timing.setToolTip(issue)
        if not self.isVisible():
            return
        total = sum(s.get("unmatched", 0) for _, _, s in rows)
        late = sum(s.get("overruns", 0) for _, _, s in rows)
        worst = max((s.get("max_overrun", 0) for _, _, s in rows), default=0)
        self.info.setText(f"节拍超限 {late} · 最大超限 {worst:.1f} ms · 未匹配 {total} · 显示排队 {self.bus.qsize()} · 写入线程 {len(self.archives)}  {issue}")
        values = list(timing_rows(rows))
        self.table.setRowCount(len(values))
        for i, row in enumerate(values):
            for j, val in enumerate(row):
                item = self.table.item(i, j)
                if not item:
                    self.table.setItem(i, j, QTableWidgetItem(str(val)))
                elif item.text() != str(val):
                    item.setText(str(val))
