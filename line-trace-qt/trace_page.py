"""异常追溯列表。只在双击时载入该工件或所选周期的全部原始字段。"""
from datetime import datetime
from math import ceil

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from common import button, label, put, table
from detail import Detail


class TracePage(QWidget):
    LIMIT = 120

    def __init__(self):
        super().__init__()
        self.items, self.filtered, self.block = [], [], []
        self.page = 0
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.kind, self.station, self.flow, self.verdict = (QComboBox() for _ in range(4))
        self.kind.addItems(["全部类型", "无条码", "无条码 NG", "缺站", "疑似重复触发", "判定冲突",
                            "NG 检测", "待同步", "工位未齐", "疑似剔除"])
        self.verdict.addItems(["全部判定", "NG", "OK", "NA"])
        self.keyword = QLineEdit()
        self.keyword.setPlaceholderText("条码或周期 ID")
        self.keyword.setClearButtonEnabled(True)
        for combo in (self.kind, self.station, self.flow, self.verdict):
            combo.setMaximumWidth(250)
            row.addWidget(combo)
            combo.currentIndexChanged.connect(self.apply)
        self.keyword.textChanged.connect(self.apply)
        row.addWidget(self.keyword, 1)
        row.addWidget(button("清除条件", self.reset))
        layout.addLayout(row)
        self.listing = table(["时间", "类型", "工位", "流程", "条码", "判定", "说明"])
        for i, width in enumerate((192, 130, 112, 122, 175, 72, 330)):
            self.listing.setColumnWidth(i, width)
        self.listing.cellDoubleClicked.connect(self.open)
        layout.addWidget(self.listing)
        foot = QHBoxLayout()
        self.caption = label("", wrap=True)
        foot.addWidget(self.caption, 1)
        self.prev = button("上一页", lambda: self.move(-1))
        self.next = button("下一页", lambda: self.move(1))
        self.position = label("")
        for widget in (self.prev, self.position, self.next):
            foot.addWidget(widget)
        layout.addLayout(foot)

    def configure(self, db, cfg):
        self.db, self.cfg = db, cfg
        self.items = []
        self.streams = cfg.streams()
        self.station.clear()
        self.station.addItems(["全部工位", *(s.name for s in cfg.active())])
        self.flow.clear()
        self.flow.addItem("全部流程")
        for key, (src, binding) in self.streams.items():
            self.flow.addItem(f"{src.name} / {binding.flow}", key)
        self.reset()

    def reset(self):
        self.select_kind("全部类型")

    def select_kind(self, kind):
        for combo in (self.station, self.flow, self.verdict):
            combo.setCurrentIndex(0)
        self.keyword.clear()
        self.kind.setCurrentText(kind)
        self.apply()

    def update_items(self, items):
        self.items = items
        self.apply(keep_page=True)

    def apply(self, *_args, keep_page=False):
        def value(combo):
            return combo.currentText() if combo.currentIndex() > 0 else ""

        kind, station, verdict = map(value, (self.kind, self.station, self.verdict))
        key = self.flow.currentData()
        term = self.keyword.text().strip()
        self.filtered = [x for x in self.items if x.matches(kind)
                         and (not station or x.station == station)
                         and (not key or key in x.streams)
                         and (not verdict or x.verdict == verdict)
                         and (not term or term in x.code or any(term in c for c in x.cycles))]
        if not keep_page:
            self.page = 0
        self.move(0)

    def move(self, delta):
        size = len(self.filtered)
        pages = max(1, ceil(size / self.LIMIT))
        self.page = min(pages - 1, max(0, self.page + delta))
        self.prev.setEnabled(self.page > 0)
        self.next.setEnabled(self.page + 1 < pages)
        self.position.setText(f"{self.page+1} / {pages}")
        self.caption.setText(f"{size:,} 条明细 · 同一周期可同时属于多个异常类型。双击查看原始记录。"
                             if size else "当前日期和筛选条件下没有匹配记录。")
        start = self.page * self.LIMIT
        self.block = self.filtered[start:start + self.LIMIT]
        self.listing.setRowCount(len(self.block))
        for i, item in enumerate(self.block):
            flows = "、".join(self.streams[k][1].flow for k in item.streams)
            stamp = datetime.fromtimestamp(item.at).isoformat(" ", timespec="milliseconds")
            for j, value in enumerate((stamp, item.kind, item.station, flows,
                                       item.code or "无条码", item.verdict, item.note)):
                put(self.listing, i, j, value)

    def open(self, row, _column):
        if 0 <= row < len(self.block):
            item = self.block[row]
            dialog = Detail(self, self.db, item, self.cfg, item.station, finding=True)
            dialog.exec()
            dialog.deleteLater()
