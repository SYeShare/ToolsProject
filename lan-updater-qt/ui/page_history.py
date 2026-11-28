"""步骤 4 · 记录：历史任务列表。

对照 Web 版补齐：进度条 + 成功/跳过/失败明细、设备数与文件数，
点「查看」或双击回到执行页看那次的日志。
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QPushButton, QTableWidget,
    QVBoxLayout, QWidget,
)

from .common import C_ERR, C_OK, C_TEXT3, C_WARN, color_item, item, label

STATUS = {
    "pending": ("等待中", C_TEXT3), "running": ("执行中", "#2563eb"),
    "done": ("已完成", C_OK), "partial": ("部分失败", C_WARN),
    "failed": ("失败", C_ERR), "cancelled": ("已取消", C_TEXT3),
    "awaiting": ("待拉取", "#2563eb"), "aborted": ("中断", C_ERR), "cancelling": ("正在取消", C_WARN),
}

COL_JOB, COL_CH, COL_SCOPE, COL_STATE, COL_PROG, COL_TIME, COL_OP = range(7)


class PageHistory(QWidget):
    def __init__(self, core, parent=None):
        super().__init__(parent)
        self.core = core
        self._build()
        self.reload()

    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)

        row = QHBoxLayout()
        self.lb = label("", "dim")
        row.addWidget(self.lb)
        row.addStretch(1)
        b = QPushButton("刷新")
        b.setObjectName("Small")
        b.clicked.connect(self.reload)
        row.addWidget(b)
        v.addLayout(row)

        self.tbl = QTableWidget(0, 7)
        self.tbl.setHorizontalHeaderLabels(
            ["任务", "通道", "规模", "状态", "进度", "时间", "操作"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        hh = self.tbl.horizontalHeader()
        for i, w in ((0, 100), (1, 80), (2, 100), (3, 80), (6, 70)):
            self.tbl.setColumnWidth(i, w)
            hh.setSectionResizeMode(i, QHeaderView.Fixed)
        hh.setSectionResizeMode(COL_PROG, QHeaderView.Stretch)
        self.tbl.setColumnWidth(COL_TIME, 150)
        hh.setSectionResizeMode(COL_TIME, QHeaderView.Fixed)
        self.tbl.cellDoubleClicked.connect(self._open)
        v.addWidget(self.tbl, 1)

        self.lb_empty = label("还没有执行过任务：在「执行」里点「开始下发」后会记在这里。", "dim")
        v.addWidget(self.lb_empty)

    def on_show(self) -> None:
        self.reload()

    def reload(self) -> None:
        jobs = self.core.jobs.list()
        self.lb.setText("共 %d 条任务记录" % len(jobs))
        self.lb_empty.setVisible(not jobs)
        self.tbl.setVisible(bool(jobs))
        self.tbl.setRowCount(len(jobs))
        for r, j in enumerate(jobs):
            name, color = STATUS.get(j.get("status"), (j.get("status"), C_TEXT3))
            st = j.get("stats") or {}
            self.tbl.setItem(r, COL_JOB, item("#" + j["id"]))
            self.tbl.setItem(r, COL_CH, item("SMB 直写" if j.get("channel") == "smb" else "HTTP 拉取"))
            self.tbl.setItem(r, COL_SCOPE, color_item(
                "%d 台 / %d 项" % (j.get("device_count") or 0, st.get("total") or 0), C_TEXT3))
            self.tbl.setItem(r, COL_STATE, color_item(name, color))
            self.tbl.setItem(r, COL_PROG, item("%d%%　%d 成功 · %d 跳过 · %d 失败 / %d 项" % (
                st.get("percent") or 0, st.get("done", 0), st.get("skipped", 0),
                st.get("failed", 0), st.get("total", 0))))
            self.tbl.setItem(r, COL_TIME, color_item(j.get("created", ""), C_TEXT3))
            btn = QPushButton("查看")
            btn.setObjectName("Small")
            btn.clicked.connect(lambda _=False, jid=j["id"]: self._show_job(jid))
            self.tbl.setCellWidget(r, COL_OP, btn)

    def _open(self, row: int, _col: int) -> None:
        it = self.tbl.item(row, COL_JOB)
        if it:
            self._show_job(it.text().lstrip("#"))

    def _show_job(self, jid: str) -> None:
        job = self.core.jobs.get(jid)
        if not job:
            return
        w = self.window()
        if hasattr(w, "show_job"):
            w.show_job(job)
