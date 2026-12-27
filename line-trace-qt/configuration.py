"""工位、流程与相邻区间编辑。所有修改先作用于副本，保存时一次性切换。"""
from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QDoubleSpinBox, QFileDialog,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QSpinBox,
    QTabWidget, QVBoxLayout, QWidget,
)

from archive import discover
from discovery import barcode_choice
from discovery_dialog import Discovery
from common import Inbox, button, label, put, table
from domain import Binding, Settings, Source, Station, new_id, pair, project_root


class StationEdit(QDialog):
    def __init__(self, parent, sources, station, since):
        super().__init__(parent)
        self.setWindowTitle("工位与检测流程")
        self.resize(800, 520)
        self.station = deepcopy(station)
        self.sources, self.since = sources, since
        self.inbox = Inbox(self)
        self.catalog = {}
        self.token = 0
        box = QVBoxLayout(self)
        box.setSpacing(10)
        self.name = QLineEdit(station.name)
        self.name.setPlaceholderText("例如  盖板焊后")
        self.device, self.flow, self.column = QComboBox(), QComboBox(), QComboBox()
        for src in sources:
            self.device.addItem(src.name, src)
        self.flow.setEditable(True)
        self.column.setEditable(True)
        self.flow.lineEdit().setPlaceholderText("读取表头后选择，或填文件名中的流程部分")
        self.column.lineEdit().setPlaceholderText("完整列名，例如 工位会话.条码")
        self.scan = button("读取流程和表头", self.inspect, True)
        row = QHBoxLayout()
        row.addWidget(self.device, 1)
        row.addWidget(self.scan)
        form = QFormLayout()
        form.addRow("工位名称", self.name)
        form.addRow("数据源", row)
        form.addRow("检测流程", self.flow)
        form.addRow("条码列", self.column)
        box.addLayout(form)
        self.info = label("", wrap=True)
        box.addWidget(self.info)
        actions = QHBoxLayout()
        actions.addWidget(button("加入或更新绑定", self.bind))
        actions.addWidget(button("移除所选绑定", self.remove))
        actions.addStretch()
        box.addLayout(actions)
        self.listing = table(["数据源", "检测流程", "条码列"])
        self.listing.setColumnWidth(0, 170)
        self.listing.setColumnWidth(1, 220)
        self.listing.cellDoubleClicked.connect(self.pick)
        box.addWidget(self.listing)
        foot = QHBoxLayout()
        foot.addWidget(label("同一工位绑定多个流程时，全部有记录才算到齐。双击绑定可修改条码列。"))
        foot.addStretch()
        foot.addWidget(button("取消", self.reject))
        foot.addWidget(button("确认工位", self.apply, True))
        box.addLayout(foot)
        self.device.currentIndexChanged.connect(self.clear_fields)
        self.flow.currentTextChanged.connect(self.columns)
        self.render()
        self.clear_fields()
        if station.bindings:
            self.pick(0, 0)

    def clear_fields(self):
        self.token += 1
        self.scan.setEnabled(True)
        self.catalog = {}
        self.flow.clear()
        self.column.clear()
        self.info.setText("只读取数据选择表头，不会修改远端文件。可手工填写离线工位。")

    def inspect(self):
        src = self.device.currentData()
        since = self.since
        self.token += 1
        token = self.token
        self.scan.setEnabled(False)
        self.info.setText("正在读取工程的 CSV 目录…")

        def show(result, error):
            if token != self.token:
                return
            self.scan.setEnabled(True)
            if error:
                self.info.setText("读取失败  " + error)
                return
            old = self.flow.currentText()
            old_column = self.column.currentText()
            self.catalog, errors = result
            self.flow.clear()
            self.flow.addItems(sorted(self.catalog))
            if old in self.catalog:
                self.flow.setCurrentText(old)
                if old_column in self.catalog[old]:
                    self.column.setCurrentText(old_column)
            msg = f"读到 {len(self.catalog)} 个流程，请核对条码列并加入绑定。"
            if not self.catalog:
                msg = f"从 {since} 起未找到有效数据选择文件，请检查工程目录和起始日。"
            self.info.setText(msg + "  " + " / ".join(errors[:2]))

        self.inbox.run(lambda: discover(src, since), show)

    def columns(self, flow):
        names = self.catalog.get(flow, [])
        self.column.clear()
        self.column.addItems(names)
        self.column.setCurrentIndex(barcode_choice(names))

    def render(self):
        names = {s.id: s.name for s in self.sources}
        self.listing.setRowCount(len(self.station.bindings))
        for i, binding in enumerate(self.station.bindings):
            put(self.listing, i, 0, names.get(binding.source, "数据源已移除"))
            put(self.listing, i, 1, binding.flow)
            put(self.listing, i, 2, binding.barcode)

    def pick(self, row, _col):
        binding = self.station.bindings[row]
        for i, s in enumerate(self.sources):
            if s.id == binding.source:
                self.device.setCurrentIndex(i)
                self.flow.setCurrentText(binding.flow)
                self.column.setCurrentText(binding.barcode)
                break

    def bind(self):
        src = self.device.currentData()
        name = self.flow.currentText().strip()
        code = self.column.currentText().strip()
        if not name or not code:
            QMessageBox.information(self, "绑定流程", "请填写检测流程和完整的条码列名。")
            return
        if name in self.catalog and self.catalog[name].count(code) != 1:
            QMessageBox.warning(self, "核对条码列", "最近的表头中该列不存在或重名，请选择唯一字段。")
            return
        self.station.bindings = [b for b in self.station.bindings
                                 if not (b.source == src.id and b.flow == name)]
        self.station.bindings.append(Binding(src.id, name, code))
        self.render()

    def remove(self):
        i = self.listing.currentRow()
        if i >= 0:
            self.station.bindings.pop(i)
            self.render()

    def apply(self):
        self.station.name = self.name.text().strip()
        if not self.station.name or not self.station.bindings:
            QMessageBox.information(self, "工位设置", "请填写工位名称，并将至少一个流程加入绑定列表。")
            return
        self.accept()


class Setup(QDialog):
    def __init__(self, parent, saved: Settings, persist):
        super().__init__(parent)
        self.settings = deepcopy(saved)
        self.persist = persist
        self.setWindowTitle("产线配置")
        self.resize(925, 600)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.addWidget(label("配置产线", "title"))
        self.tabs = QTabWidget()
        box.addWidget(self.tabs)
        self.source_tab()
        self.station_tab()
        self.timeout_tab()
        self.options_tab()
        self.tabs.currentChanged.connect(self.changed)
        foot = QHBoxLayout()
        foot.addWidget(label("保存后按新路线重新汇总，已采集的原始记录保留。"))
        foot.addStretch()
        foot.addWidget(button("取消", self.reject))
        foot.addWidget(button("保存并采集", self.apply, True))
        box.addLayout(foot)

    def page(self, name, hint):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(12)
        layout.addWidget(label(hint, wrap=True))
        self.tabs.addTab(page, name)
        return layout

    def source_tab(self):
        page = self.page("1  数据源", "每个数据源填一个工程归档目录，目录下应有 CSV 和 Images。"
                         "主控机填本地路径，其他电脑填共享路径。双击可编辑，空白目录不保存。")
        self.placeholders = {}
        self.roots = table(["电脑 / 工程", "归档目录（本地或 UNC）"])
        self.roots.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked |
                                   QAbstractItemView.EditTrigger.EditKeyPressed |
                                   QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.roots.setColumnWidth(0, 175)
        self.roots.itemChanged.connect(self.source_hint)
        for src in self.settings.sources:
            self.append(src)
        if not self.settings.sources:
            for name in ("主控机", "工控机 1", "工控机 2", "工控机 3", "工控机 4"):
                uid = new_id()
                self.placeholders[uid] = name
                self.append(Source(uid, name, ""))
        row = QHBoxLayout()
        row.addWidget(button("导入设备与查找工程", self.find_sources, True))
        row.addWidget(button("手动添加数据源", lambda: self.append(Source(new_id(), "", ""))))
        row.addWidget(button("浏览所选目录", self.browse))
        row.addWidget(button("移除", self.remove_source))
        row.addStretch()
        page.addLayout(row)
        page.addWidget(self.roots)
        page.addWidget(label(r"示例   D:\ResultSave\工程_12345678     或     \\设备名\检测结果\工程_12345678"))
        self.since = QDateEdit(QDate.fromString(self.settings.since, "yyyy-MM-dd"))
        self.since.setCalendarPopup(True)
        self.since.setDisplayFormat("yyyy-MM-dd")
        self.since.setMaximumDate(QDate.currentDate())
        line = QHBoxLayout()
        line.addWidget(QLabel("读取文件起始日"))
        line.addWidget(self.since)
        line.addWidget(label("按文件日期补采。夜班跨日时需包含前一天。"))
        line.addStretch()
        page.addLayout(line)

    @staticmethod
    def source_hint(item):
        if item.toolTip() != item.text():
            item.setToolTip(item.text())

    def append(self, src):
        i = self.roots.rowCount()
        self.roots.insertRow(i)
        put(self.roots, i, 0, src.name).setData(Qt.ItemDataRole.UserRole, src.id)
        put(self.roots, i, 1, src.folder)
        self.roots.setCurrentCell(i, 1)

    def find_sources(self):
        dlg = Discovery(self, self.sources(), self.settings.stations,
                        self.since.date().toString("yyyy-MM-dd"))
        if dlg.exec():
            # 仅清除首次打开时的空白示例行，保留手工输入、原有编号及绑定。
            if dlg.added:
                for i in reversed(range(self.roots.rowCount())):
                    cell = self.roots.item(i, 0)
                    uid = cell.data(Qt.ItemDataRole.UserRole)
                    if (self.placeholders.get(uid) == cell.text()
                            and not self.roots.item(i, 1).text().strip()
                            and not any(b.source == uid for s in self.settings.stations for b in s.bindings)):
                        self.roots.removeRow(i)
            for source in dlg.added:
                self.append(source)
            if dlg.stages:
                self.settings.stations.extend(dlg.stages)
                self.tabs.setCurrentIndex(1)
                self.render(len(self.settings.stations) - len(dlg.stages))
        dlg.deleteLater()

    def browse(self):
        i = self.roots.currentRow()
        if i >= 0:
            path = QFileDialog.getExistingDirectory(self, "选择归档工程目录或其 CSV 目录")
            if path:
                put(self.roots, i, 1, project_root(path))

    def remove_source(self):
        i = self.roots.currentRow()
        if i < 0:
            return
        uid = self.roots.item(i, 0).data(Qt.ItemDataRole.UserRole)
        if any(b.source == uid for s in self.settings.stations for b in s.bindings):
            QMessageBox.information(self, "保留绑定", "请先在工位页移除这个数据源的流程绑定。")
            return
        self.roots.removeRow(i)

    def sources(self):
        result = []
        for i in range(self.roots.rowCount()):
            name = self.roots.item(i, 0)
            path = self.roots.item(i, 1).text().strip()
            if path:
                result.append(Source(name.data(Qt.ItemDataRole.UserRole),
                                     name.text().strip(), project_root(path)))
        return result

    def station_tab(self):
        page = self.page("2  工位与顺序", "从上到下即实际流转顺序。勾选参加统计的工位，"
                         "每台电脑支持多个检测流程。双击工位可调整数据源和条码列。")
        row = QHBoxLayout()
        for title, action in (("新增工位", lambda: self.edit(True)), ("编辑", lambda: self.edit(False)),
                              ("上移", lambda: self.shift_station(-1)), ("下移", lambda: self.shift_station(1)),
                              ("移除", self.remove_station)):
            row.addWidget(button(title, action))
        row.addStretch()
        page.addLayout(row)
        self.stages = table(["启用", "工位", "数据源 / 流程"])
        self.stages.setColumnWidth(0, 76)
        self.stages.setColumnWidth(1, 175)
        self.stages.cellDoubleClicked.connect(lambda i, c: self.edit(False) if c else None)
        self.stages.itemChanged.connect(self.toggle)
        page.addWidget(self.stages)
        self.render()

    def render(self, selected=0):
        self.stages.blockSignals(True)
        names = {s.id: s.name for s in self.sources()}
        self.stages.setRowCount(len(self.settings.stations))
        for i, s in enumerate(self.settings.stations):
            flag = put(self.stages, i, 0, "")
            flag.setFlags(flag.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            flag.setCheckState(Qt.CheckState.Checked if s.enabled else Qt.CheckState.Unchecked)
            put(self.stages, i, 1, s.name)
            put(self.stages, i, 2, "    ·    ".join(
                f"{names.get(b.source, '缺少目录')} / {b.flow}" for b in s.bindings))
        self.stages.blockSignals(False)
        if self.settings.stations:
            self.stages.selectRow(min(max(selected, 0), len(self.settings.stations) - 1))

    def toggle(self, item):
        if item.column() == 0:
            self.settings.stations[item.row()].enabled = item.checkState() == Qt.CheckState.Checked

    def edit(self, create):
        sources = self.sources()
        if not sources or any(not s.name for s in sources):
            QMessageBox.information(self, "数据源", "请先为数据源填写名称和工程目录。")
            self.tabs.setCurrentIndex(0)
            return
        i = self.stages.currentRow()
        if i < 0 and not create:
            return
        station = Station(new_id(), "") if create else self.settings.stations[i]
        dlg = StationEdit(self, sources, station, self.since.date().toString("yyyy-MM-dd"))
        if dlg.exec():
            if create:
                self.settings.stations.append(dlg.station)
                i = len(self.settings.stations) - 1
            else:
                self.settings.stations[i] = dlg.station
            self.render(i)
        dlg.deleteLater()

    def shift_station(self, step):
        i = self.stages.currentRow()
        target = i + step
        items = self.settings.stations
        if i >= 0 and 0 <= target < len(items):
            items.insert(target, items.pop(i))
            self.render(target)

    def remove_station(self):
        i = self.stages.currentRow()
        if i >= 0:
            self.settings.stations.pop(i)
            self.render(i)

    def timeout_tab(self):
        page = self.page("3  超时与重复触发", "超时只提示疑似剔除，不控制 PLC。停机检测时可取消勾选。"
                         "后站未同步时暂停推断，迟到数据会自动修正。")
        line = QHBoxLayout()
        self.repeat = QDoubleSpinBox()
        self.repeat.setDecimals(3)
        self.repeat.setRange(0, 3600)
        self.repeat.setSingleStep(0.1)
        self.repeat.setSuffix(" 秒")
        self.repeat.setSpecialValueText("关闭")
        self.repeat.setValue(self.settings.repeat_ms / 1000)
        line.addWidget(QLabel("疑似重复触发阈值"))
        line.addWidget(self.repeat)
        line.addWidget(label("同流程同码或连续无条码，间隔不超过阈值时提示。0 关闭，不合并记录。", wrap=True), 1)
        page.addLayout(line)
        self.infer = QCheckBox("启用相邻工位超时推断")
        self.infer.setChecked(self.settings.infer)
        page.addWidget(self.infer)
        self.pairs = table(["起点工位", "下一工位", "超时秒数"])
        self.pairs.setColumnWidth(0, 255)
        self.pairs.setColumnWidth(1, 255)
        page.addWidget(self.pairs)
        page.addWidget(label("0 表示该区间不判断。变更工位顺序后请核对新的相邻组合，末站不判断。"))

    def changed(self, index):
        if index == 1:
            self.render(self.stages.currentRow())
        if index != 2:
            return
        active = self.settings.active()
        self.pairs.setRowCount(0)
        for i, (a, b) in enumerate(zip(active, active[1:])):
            self.pairs.insertRow(i)
            put(self.pairs, i, 0, a.name)
            put(self.pairs, i, 1, b.name)
            key = pair(a, b)
            spin = QSpinBox()
            spin.setRange(0, 604800)
            spin.setSpecialValueText("不判断")
            spin.setSuffix(" 秒")
            spin.setValue(self.settings.timeouts.get(key, 0))
            spin.valueChanged.connect(lambda n, k=key: self.settings.timeouts.update({k: n}))
            self.pairs.setCellWidget(i, 2, spin)

    def options_tab(self):
        page = self.page("4  采集与启动", "使用当前 Windows 账号读取共享。请确认此账号对各目录有读取权限。")
        self.interval = QSpinBox()
        self.interval.setRange(2, 3600)
        self.interval.setSuffix(" 秒")
        self.interval.setValue(self.settings.interval)
        form = QFormLayout()
        form.addRow("轮询间隔", self.interval)
        page.addLayout(form)
        self.tray = QCheckBox("关闭窗口后在系统托盘继续采集")
        self.tray.setChecked(self.settings.tray)
        self.autorun = QCheckBox("当前 Windows 用户登录时自动启动并采集")
        self.autorun.setChecked(self.settings.autorun)
        page.addWidget(self.tray)
        page.addWidget(self.autorun)
        page.addWidget(label("两项都开启时，登录后从托盘启动。右击托盘图标可完全退出。"
                             "自动启动只在本机保存设置时生效，移动工具前请先取消。", wrap=True))
        page.addStretch()

    def apply(self):
        cfg = self.settings
        cfg.sources = self.sources()
        cfg.since = self.since.date().toString("yyyy-MM-dd")
        cfg.interval = self.interval.value()
        cfg.repeat_ms = round(self.repeat.value() * 1000)
        cfg.infer, cfg.autorun, cfg.tray = self.infer.isChecked(), self.autorun.isChecked(), self.tray.isChecked()
        try:
            cfg.validate()
            self.persist(cfg)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "未保存设置", str(exc))
            return
        self.accept()
