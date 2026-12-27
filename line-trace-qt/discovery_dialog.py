"""数据源发现窗口。搜索与导入均由用户触发，确认后只返回配置增量。"""
from __future__ import annotations

from collections import deque
from functools import partial
from threading import BoundedSemaphore, Event

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog,
    QMessageBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from common import Inbox, button, label, put, table
from discovery import (
    Location, barcode_choice, check_connection, find_projects, network_hosts,
    path_key, plan_import, read_updater,
)

CHECKED = Qt.CheckState.Checked
UNCHECKED = Qt.CheckState.Unchecked
# Windows 离线共享可能在取消后才返回，跨窗口限制仍在等待的系统调用。
SLOTS = BoundedSemaphore(5)


def probe(item, since, stop, search):
    if not SLOTS.acquire(blocking=False):
        raise ValueError("仍有目录等待 Windows 响应，请稍后重试")
    try:
        if stop.is_set():
            return None
        if search:
            return find_projects(item, since, stop)
        return check_connection(item)
    finally:
        SLOTS.release()


class Discovery(QDialog):
    def __init__(self, parent, sources, stations, since):
        super().__init__(parent)
        self.setWindowTitle("查找检测工程与流程")
        self.resize(1060, 690)
        self.sources, self.stations, self.since = sources, stations, since
        self.added, self.stages = [], []
        self.inbox = Inbox(self)
        self.stop = Event()
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(self.cancel_wait)
        self.pending, self.active = deque(), set()
        self.projects = {}
        self.existing = {path_key(s.folder): s for s in sources}
        self.bound = {(b.source, b.flow): s.name for s in stations for b in s.bindings}
        box = QVBoxLayout(self)
        box.addWidget(label("搜索位置", "title"))
        box.addWidget(label("可选应用目录、ResultSave、工程目录或 CSV 目录。远端须已共享且当前账号可读。"
                            "下发路径仅供参考，双击可改为自定义结果路径。", wrap=True))
        self.actions = []
        row = QHBoxLayout()
        for name, action in (("导入更新工具配置", self.import_config), ("扫描局域网", self.network),
                             ("手动添加", self.manual), ("浏览所选位置", self.browse),
                             ("移除位置", self.remove)):
            control = button(name, action)
            self.actions.append(control)
            row.addWidget(control)
        row.addStretch()
        box.addLayout(row)
        self.locations = table(["参与 / 电脑", "地址", "搜索位置（双击编辑）", "检查结果"])
        self.locations.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked |
                                       QAbstractItemView.EditTrigger.EditKeyPressed)
        for i, width in enumerate((155, 135, 400)):
            self.locations.setColumnWidth(i, width)
        self.locations.setMinimumHeight(145)
        box.addWidget(self.locations, 2)
        row = QHBoxLayout()
        self.check = button("批量测试连接", lambda: self.start(False))
        self.scan = button("自动查找检测目录", lambda: self.start(True), True)
        self.cancel = button("停止等待", self.cancel_wait)
        self.cancel.setEnabled(False)
        self.actions.extend([self.check, self.scan])
        for control in (self.check, self.scan, self.cancel):
            row.addWidget(control)
        self.info = label("勾选要检查的位置。连接测试只检查目录能否列出。", wrap=True)
        row.addWidget(self.info, 1)
        box.addLayout(row)
        box.addWidget(label(f"按文件日期从 {since} 起查找。仅勾工程可只加数据源，勾流程会同时加入工程，"
                            "每个新流程生成一个工位。请核对条码列。", wrap=True))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["工程 / 流程", "工程目录 / 条码列", "流程 / CSV", "最近文件修改", "Images / 提示"])
        for i, width in enumerate((220, 320, 110, 152)):
            self.tree.setColumnWidth(i, width)
        self.tree.setAlternatingRowColors(True)
        self.tree.setStyleSheet("QTreeView::item { min-height: 34px; }")
        self.tree.setMinimumHeight(155)
        box.addWidget(self.tree, 3)
        foot = QHBoxLayout()
        foot.addWidget(label("已绑定的流程不重复添加。请在工位页调整顺序和多流程组合。"))
        foot.addStretch()
        foot.addWidget(button("取消", self.reject))
        self.confirm = button("加入产线配置", self.apply, True)
        foot.addWidget(self.confirm)
        box.addLayout(foot)
        for src in sources:
            path = src.folder.replace("/", "\\")
            host = path.split("\\")[2] if path.startswith("\\\\") else ""
            self.add_location(Location(src.name, src.folder, host))
        self.locations.itemChanged.connect(self.changed)
        self.finished.connect(self.close_tasks)

    def close_tasks(self, _result):
        self.stop.set()
        self.deadline.stop()
        self.inbox.timer.stop()

    def busy(self, running):
        for control in self.actions:
            control.setEnabled(not running)
        self.confirm.setEnabled(not running)
        self.locations.setEnabled(not running)
        self.cancel.setEnabled(running)
        if running:
            self.stop = Event()
            self.deadline.start(30000)
        else:
            self.deadline.stop()

    def cancel_wait(self):
        self.stop.set()
        for row in self.active:
            self.status(row, "已停止等待")
        for row, _ in self.pending:
            self.status(row, "未检查")
        self.pending.clear()
        self.active.clear()
        self.busy(False)
        self.info.setText("已停止等待，保留已返回结果。可取消勾选离线位置后重试。")

    def clear_results(self):
        self.tree.clear()
        self.projects.clear()

    def changed(self, item):
        if item.column() == 3 or self.cancel.isEnabled():
            return
        if item.toolTip() != item.text():
            self.locations.blockSignals(True)
            item.setToolTip(item.text())
            self.locations.blockSignals(False)
        if self.projects:
            self.clear_results()
            self.info.setText("搜索位置已变更，请重新查找。")
        self.status(item.row(), "待检查")

    def status(self, row, message):
        cell = put(self.locations, row, 3, message)
        cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)

    def add_location(self, item):
        grid = self.locations
        if item.folder and any(path_key(grid.item(i, 2).text()) == path_key(item.folder)
                               for i in range(grid.rowCount())):
            return False
        row = grid.rowCount()
        grid.blockSignals(True)
        grid.insertRow(row)
        name = put(grid, row, 0, item.name)
        name.setCheckState(CHECKED if item.enabled else UNCHECKED)
        address = put(grid, row, 1, item.host)
        address.setFlags(address.flags() & ~Qt.ItemFlag.ItemIsEditable)
        put(grid, row, 2, item.folder)
        self.status(row, "待检查" if item.enabled else "更新工具中已停用")
        grid.blockSignals(False)
        grid.setCurrentCell(row, 2)
        self.clear_results()
        return True

    def remove(self):
        row = self.locations.currentRow()
        if row >= 0:
            self.locations.removeRow(row)
            self.clear_results()

    def manual(self):
        self.add_location(Location("自定义", ""))
        self.locations.editItem(self.locations.currentItem())

    def browse(self):
        row = self.locations.currentRow()
        if row < 0:
            self.add_location(Location("自定义", ""))
            row = 0
        host = self.locations.item(row, 1).text()
        folder = QFileDialog.getExistingDirectory(self, "选择本地或共享的搜索位置",
                                                  "\\\\" + host if host else "")
        if folder:
            self.locations.item(row, 2).setText(folder)

    def request(self, work, receive):
        self.busy(True)
        stop = self.stop

        def done(result, error):
            if stop.is_set():
                return
            self.busy(False)
            if error:
                self.info.setText(error)
            else:
                receive(result)

        self.inbox.run(work, done)

    def import_config(self):
        directory = QFileDialog.getExistingDirectory(self, "选择更新工具目录或其 data 目录")
        if not directory:
            return
        self.info.setText("正在读取设备清单…")

        def receive(result):
            items, warnings = result
            count = sum(self.add_location(item) for item in items)
            self.info.setText(f"新增 {count} 个位置，重复路径已跳过。请核对主控机和各共享位置。")
            if warnings:
                QMessageBox.information(self, "导入提示", "\n".join(warnings))

        self.request(partial(read_updater, directory), receive)

    def network(self):
        self.info.setText("正在读取 Windows 网络中的电脑列表…")

        def receive(hosts):
            self.info.setText("请选择电脑的共享目录，或双击填写完整共享路径。")
            host, ok = QInputDialog.getItem(self, "Windows 网络", "选择电脑", hosts, 0, False)
            if ok:
                self.add_location(Location(host, "", host))
                self.info.setText("已添加电脑。点“浏览所选位置”选共享目录，或双击填写完整共享路径。")

        self.request(network_hosts, receive)

    def start(self, search):
        grid = self.locations
        for row in range(grid.rowCount()):
            name, host, folder = [grid.item(row, col) for col in range(3)]
            if name.checkState() == CHECKED:
                item = Location(name.text().strip() or "自定义", folder.text(), host.text())
                self.pending.append((row, item))
                self.status(row, "等待检查")
            else:
                self.status(row, "已跳过")
        if not self.pending:
            self.info.setText("请先添加并勾选搜索位置。")
            return
        if search:
            self.clear_results()
        self.busy(True)
        self.search = search
        self.schedule()

    def schedule(self):
        while self.pending and len(self.active) < 5:
            row, item = self.pending.popleft()
            self.active.add(row)
            self.status(row, "检查中…")
            self.inbox.run(partial(probe, item, self.since, self.stop, self.search),
                           partial(self.completed, row, self.stop))
        count = len(self.pending) + len(self.active)
        if count:
            self.info.setText(f"还有 {count} 个位置。30 秒后停止等待，可查看已返回的工程。")
        else:
            self.busy(False)
            message = (f"找到 {len(self.projects)} 个工程。悬停可查看完整路径和异常。"
                       if self.search else "连接检查完成。请查看各位置的检查结果。")
            self.info.setText(message)

    def completed(self, row, stop, result, error):
        if stop.is_set():
            return
        self.active.remove(row)
        if error:
            if "PermissionError" in error:
                error = "权限不足，请检查当前 Windows 用户的共享及文件权限 · " + error
            elif "FileNotFoundError" in error:
                error = "找不到目录，请检查共享名和路径 · " + error
            self.status(row, error)
        elif not self.search:
            self.status(row, result)
        else:
            projects, warnings = result
            for project in sorted(projects, key=lambda p: p.modified, reverse=True):
                self.add_project(row, project)
            message = f"{len(projects)} 个工程" if projects else "无工程，请检查共享路径或自定义目录"
            if warnings:
                message += " · " + " / ".join(warnings)
            self.status(row, message)
        self.schedule()

    def add_project(self, row, project):
        src = project.source
        key = path_key(src.folder)
        if key in self.projects:
            return
        source = self.existing.get(key, src)
        note = "有" if project.images else "未见图片目录"
        if project.issues:
            note += " · " + " / ".join(project.issues)
        node = QTreeWidgetItem([source.name, src.folder, f"{len(project.columns)} / {project.files}",
                                project.modified, note])
        for col in range(node.columnCount()):
            node.setToolTip(col, node.text(col))
        if key in self.existing:
            node.setText(0, source.name + "（已有）")
        else:
            node.setCheckState(0, UNCHECKED)
        # 调用完成顺序受网络影响，显示和加入顺序按位置表排列。
        index = sum(1 for position, *_ in self.projects.values() if position <= row)
        self.tree.insertTopLevelItem(index, node)
        flows = []
        self.projects[key] = (row, node, project, flows)
        for flow, names in sorted(project.columns.items()):
            child = QTreeWidgetItem(node, [flow])
            child.setToolTip(0, flow)
            bound = self.bound.get((source.id, flow))
            if bound:
                child.setText(1, "已绑定 · " + bound)
                continue
            child.setCheckState(0, UNCHECKED)
            picker = QComboBox()
            picker.setPlaceholderText("请选择唯一条码列")
            picker.addItems(names)
            picker.setCurrentIndex(barcode_choice(names))
            self.tree.setItemWidget(child, 1, picker)
            flows.append((child, flow, picker))
        node.setExpanded(True)

    def apply(self):
        selected = []
        for _, node, project, flows in sorted(self.projects.values(), key=lambda item: item[0]):
            bindings = [(flow, picker.currentText()) for child, flow, picker in flows
                        if child.checkState(0) == CHECKED]
            if bindings or node.checkState(0) == CHECKED:
                selected.append((project, bindings))
        try:
            self.added, self.stages = plan_import(self.sources, self.stations, selected)
        except ValueError as exc:
            QMessageBox.information(self, "核对条码列", str(exc))
            return
        if not self.added and not self.stages:
            self.info.setText("请先查找并勾选新工程或未绑定的流程。")
            return
        self.accept()
