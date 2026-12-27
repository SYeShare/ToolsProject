"""单件明细与按需图片预览。"""
from __future__ import annotations

from datetime import datetime
import json
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QLabel, QScrollArea, QSplitter, QVBoxLayout, QWidget,
)

from archive import image_field, image_file
from common import Inbox, button, label, put, table
from database import details, finding_details


def load_preview(src, raw):
    path = image_file(src, raw)
    if path.stat().st_size > 150 * 1024 * 1024:
        raise ValueError("图片超过 150 MiB，已停止预览")
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid():
        if size.width() * size.height() > 64000000:
            raise ValueError("图片超过 6400 万像素，已停止预览")
        if max(size.width(), size.height()) > 3000:
            reader.setScaledSize(size.scaled(QSize(3000, 3000), Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        raise ValueError(reader.errorString())
    return image, str(path)


class Detail(QDialog):
    def __init__(self, parent, db, piece, cfg, selected, finding=False):
        super().__init__(parent)
        self.setWindowTitle("异常记录详情" if finding else "工件检测详情")
        self.resize(1060, 710)
        self.setMinimumSize(760, 480)
        self.inbox = Inbox(self)
        self.bindings = cfg.streams()
        self.rows = []
        self.selected = selected
        self.sequence = 0
        self.pixmap = None
        self.scale = 1
        self.loading = False
        box = QVBoxLayout(self)
        head = QHBoxLayout()
        code = label(piece.code or "无条码", "title")
        code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        head.addWidget(code, 1)
        info = (f"{piece.kind}    {piece.note}" if finding else
                f"{piece.quality}    {piece.state}    {piece.hint}")
        if finding and not piece.cycles:
            missing = "、".join(self.bindings[k][1].flow for k in piece.streams)
            info += f" · {piece.station} 未见流程：{missing}"
        head.addWidget(label(info, wrap=True), 2)
        head.addWidget(button("关闭", self.accept))
        box.addLayout(head)
        self.events = table(["工位", "数据源", "流程", "检测时间", "判定", "周期 ID"])
        for i, w in enumerate([125, 115, 145, 200, 76]):
            self.events.setColumnWidth(i, w)
        self.events.itemSelectionChanged.connect(self.select)
        self.events.setMinimumHeight(115)
        self.source_label = label("正在查询本地记录…", wrap=True)
        box.addWidget(self.source_label)
        content = QSplitter(Qt.Orientation.Vertical)
        content.addWidget(self.events)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.cells = table(["自选字段", "检测值"])
        self.cells.setColumnWidth(0, 180)
        self.cells.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        split.addWidget(self.cells)
        right = QWidget()
        side = QVBoxLayout(right)
        side.setContentsMargins(8, 0, 0, 0)
        row = QHBoxLayout()
        self.pictures = QComboBox()
        self.pictures.setMinimumWidth(140)
        self.pictures.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.pictures.currentIndexChanged.connect(self.reset_image)
        row.addWidget(self.pictures, 1)
        self.read_btn = button("读取图片", self.read, True)
        self.read_btn.setEnabled(False)
        row.addWidget(self.read_btn)
        row.addWidget(button("适应", lambda: self.zoom(0)))
        row.addWidget(button("−", lambda: self.zoom(0.8)))
        row.addWidget(button("+", lambda: self.zoom(1.25)))
        side.addLayout(row)
        self.scroll = QScrollArea()
        self.canvas = QLabel()
        self.canvas.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.canvas.setStyleSheet("background: #152b3a; color: #d7e6ee;")
        self.scroll.setStyleSheet("background: #152b3a; border: none;")
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setWidget(self.canvas)
        side.addWidget(self.scroll)
        self.tip = label("点击读取时才会访问图片目录。", wrap=True)
        side.addWidget(self.tip)
        split.addWidget(right)
        split.setSizes([400, 610])
        content.addWidget(split)
        content.setSizes([190, 440])
        box.addWidget(content, 1)
        route = cfg.route()
        self.inbox.run(lambda: finding_details(db, piece, route) if finding
                       else details(db, piece.code, route), self.render)

    def render(self, data, error):
        if error or not data:
            self.source_label.setText(error or "没有对应的明细记录")
            return
        self.rows = data
        self.events.setRowCount(len(data))
        default = 0
        for i, (name, key, e) in enumerate(data):
            source, flow = self.bindings[key]
            for j, value in enumerate((name, source.name, flow.flow, datetime.fromtimestamp(e["at"]).isoformat(" ", timespec="milliseconds"),
                                       e["verdict"], e["cycle"])):
                put(self.events, i, j, value)
            if name == self.selected:
                default = i
        self.events.selectRow(default)

    def select(self):
        i = self.events.currentRow()
        if not 0 <= i < len(self.rows):
            return
        name, key, e = self.rows[i]
        src, binding = self.bindings[key]
        line = f" · 第 {e['line_no']} 行" if "line_no" in e.keys() else ""
        self.source_label.setText(f"{src.name}    /    {e['filename']}{line}    ·    {len(self.rows)} 条检测记录")
        fields = json.loads(e["fields"])
        self.cells.setRowCount(len(fields))
        self.pictures.clear()
        for row, (title, value) in enumerate(fields):
            put(self.cells, row, 0, title)
            put(self.cells, row, 1, value)
            if image_field(title, value):
                self.pictures.addItem(title, (src, value))
        self.reset_image()

    def reset_image(self):
        self.sequence += 1
        self.pixmap = None
        self.canvas.clear()
        self.canvas.resize(0, 0)
        has_images = self.pictures.count() > 0
        self.read_btn.setEnabled(has_images and not self.loading)
        self.tip.setText("选择图片字段后点击读取。" if has_images else
                         "该记录没有图片路径，请检查 072 数据选择列和保存策略。")

    def read(self):
        src, raw = self.pictures.currentData()
        token = self.sequence
        self.loading = True
        self.read_btn.setEnabled(False)
        self.tip.setText("正在读取图片…")

        def show(result, error):
            self.loading = False
            self.read_btn.setEnabled(self.pictures.count() > 0)
            if token != self.sequence:
                return
            if error:
                self.tip.setText("图片不可用，可能已清理或共享中断。 " + error)
                return
            image, path = result
            self.tip.setText(path)
            self.pixmap = QPixmap.fromImage(image)
            QTimer.singleShot(0, self.fit)

        self.inbox.run(lambda: load_preview(src, raw), show)

    def fit(self):
        self.zoom(0)

    def zoom(self, step):
        if self.pixmap is None:
            return
        pix = self.pixmap
        if not step:
            size = self.scroll.viewport().size()
            self.scale = min(1, size.width() / pix.width(), size.height() / pix.height())
        else:
            self.scale = max(0.05, min(2, step * self.scale))
        view = pix.scaled(max(1, round(pix.width() * self.scale)), max(1, round(pix.height() * self.scale)),
                          Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.canvas.setPixmap(view)
        self.canvas.resize(view.size())
