"""LAN Updater Qt 版 · 主窗口"""
from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from .appicon import app_icon
from .core import get_core
from .dlg_settings import SettingsDialog
from .page_devices import PageDevices
from .page_environment import PageEnvironment
from .page_files import PageFiles
from .page_history import PageHistory
from .page_run import PageRun
from .toast import ToastHost

STEPS = [
    ("设备", "扫描网段，把要更新的机器加入清单"),
    ("更新内容", "选源目录，勾选这次要下发的文件"),
    ("执行", "选设备与通道，下发并看进度"),
    ("记录", "历史任务的执行结果与日志"),
    ("环境部署", "查询本机状态，管理登录自启与进程看护"),
]

JOB_NAMES = {
    "pending": "等待中", "running": "执行中", "done": "已完成", "partial": "部分失败",
    "failed": "失败", "cancelled": "已取消", "awaiting": "等待设备拉取", "aborted": "中断", "cancelling": "正在取消",
}


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.core = get_core()
        self._base_title = "LAN Updater Qt · 局域网设备更新工具　v%s" % self.core.version
        self._job_status = ""
        self._job_pct = 0
        self._job_line = "空闲"
        self._unread = False

        self._icon_base = app_icon()
        self._icon_badge = app_icon(True)
        self.setWindowTitle(self._base_title)
        self.setWindowIcon(self._icon_base)
        self.resize(1240, 800)
        self.setMinimumSize(1040, 660)

        root = QWidget()
        self.setCentralWidget(root)
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        lay.addWidget(self._build_sidebar())
        lay.addWidget(self._build_content(), 1)
        self._build_statusbar()
        self.toasts = ToastHost(self)

        self.steps.currentRowChanged.connect(self._switch)
        self.steps.setCurrentRow(0)

    # ---------------- 侧栏 ----------------
    def _build_sidebar(self) -> QWidget:
        side = QWidget()
        side.setObjectName("Sidebar")
        side.setFixedWidth(228)
        v = QVBoxLayout(side)
        v.setContentsMargins(12, 16, 12, 12)
        v.setSpacing(10)

        brand = QWidget()
        bh = QHBoxLayout(brand)
        bh.setContentsMargins(4, 0, 0, 12)
        bh.setSpacing(9)

        mark = QLabel("LU")
        mark.setFixedSize(32, 32)
        mark.setAlignment(Qt.AlignCenter)
        mark.setStyleSheet(
            "background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #3b82f6, stop:1 #1e40af);"
            "color:#fff; border-radius:8px; font-weight:700; font-size:13px;"
        )
        bh.addWidget(mark)

        box = QVBoxLayout()
        box.setSpacing(0)
        t1 = QLabel("LAN Updater")
        t1.setObjectName("Brand")
        t2 = QLabel(self.core.version)
        t2.setStyleSheet("color:#6b7486; font-size:11px; font-family:Consolas;")
        box.addWidget(t1)
        box.addWidget(t2)
        bh.addLayout(box)
        bh.addStretch(1)
        v.addWidget(brand)

        self.steps = QListWidget()
        self.steps.setObjectName("Steps")
        self.steps.setFocusPolicy(Qt.NoFocus)
        self.steps.setTextElideMode(Qt.ElideNone)
        for idx, (name, _desc) in enumerate(STEPS):
            if idx == 4:
                # 环境部署独立于设备更新的四步流程，分隔项不参与页面导航。
                separator = QListWidgetItem()
                separator.setFlags(Qt.NoItemFlags)
                separator.setSizeHint(QSize(184, 14))
                self.steps.addItem(separator)
                holder = QWidget()
                holder.setAttribute(Qt.WA_TransparentForMouseEvents)
                divider = QHBoxLayout(holder)
                divider.setContentsMargins(10, 6, 10, 7)
                line = QFrame()
                line.setFixedHeight(1)
                line.setStyleSheet("background:#2f3a4a; border:0;")
                divider.addWidget(line)
                self.steps.setItemWidget(separator, holder)
            item = QListWidgetItem("⚙  %s" % name if idx == 4 else "%d.  %s" % (idx + 1, name))
            item.setData(Qt.UserRole, idx)
            item.setSizeHint(QSize(184, 36))
            self.steps.addItem(item)
        v.addWidget(self.steps, 1)

        tools = QHBoxLayout()
        tools.setSpacing(6)
        b_cfg = QPushButton("设置")
        b_cfg.clicked.connect(self.open_settings)
        b_data = QPushButton("数据目录")
        b_data.clicked.connect(self.open_data_dir)
        tools.addWidget(b_cfg)
        tools.addWidget(b_data)
        v.addLayout(tools)

        foot = QLabel("v%s" % self.core.version)
        foot.setStyleSheet("color:#4b5563; font-size:11px; font-family:Consolas; padding:2px 8px;")
        foot.setToolTip(self.core.version_tip())
        v.addWidget(foot)
        return side

    # ---------------- 内容区 ----------------
    def _build_content(self) -> QWidget:
        wrap = QWidget()
        wrap.setObjectName("Content")
        v = QVBoxLayout(wrap)
        v.setContentsMargins(20, 16, 20, 18)
        v.setSpacing(12)

        head = QHBoxLayout()
        left = QVBoxLayout()
        left.setSpacing(2)
        self.title = QLabel(STEPS[0][0])
        self.title.setObjectName("Title")
        self.hint = QLabel(STEPS[0][1])
        self.hint.setObjectName("Hint")
        left.addWidget(self.title)
        left.addWidget(self.hint)
        head.addLayout(left)
        head.addStretch(1)

        self.stat = QLabel("")
        self.stat.setStyleSheet(
            "background:#ffffff; border:1px solid #e3e8ef; border-radius:11px;"
            "padding:4px 11px; color:#5b6472; font-size:11px; font-family:Consolas;"
        )
        head.addWidget(self.stat, 0, Qt.AlignTop)
        v.addLayout(head)

        self.stack = QStackedWidget()
        self.page_devices = PageDevices(self.core)
        self.page_files = PageFiles(self.core)
        self.page_run = PageRun(self.core)
        self.page_history = PageHistory(self.core)
        self.page_environment = PageEnvironment()
        # 执行页要拿到「更新内容」里勾选的文件
        self.page_run.files_provider = self.page_files.selected_rels
        for p in (self.page_devices, self.page_files, self.page_run, self.page_history, self.page_environment):
            self.stack.addWidget(p)
        v.addWidget(self.stack, 1)
        return wrap

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.lb_job_state = QLabel("空闲")
        self.lb_job_state.setStyleSheet("color:#5b6472; font-size:11px; padding-right:10px;")
        sb.addPermanentWidget(self.lb_job_state)

    # ---------------- 提示 ----------------
    def notify(self, text: str, kind: str = "info", msec: int = 4200) -> None:
        """右下角浮层 + 状态栏，对应 Web 版的 toast。"""
        if not text:
            return
        self.toasts.show(text, kind, msec)
        self.statusBar().showMessage(text, msec)

    def set_status(self, text: str, msec: int = 4000) -> None:
        """只进状态栏，用于「勾了几台」这类高频、轻量的反馈。"""
        if text:
            self.statusBar().showMessage(text, msec)

    # ---------------- 任务状态提醒 ----------------
    def job_state(self, job: dict) -> None:
        """把任务状态同步到标题栏、侧栏第 3 步和状态栏。"""
        status = (job or {}).get("status") or ""
        st = (job or {}).get("stats") or {}
        self._job_status = status
        self._job_pct = int(st.get("percent") or 0)
        name = JOB_NAMES.get(status, status)
        self._job_line = "任务 %s · %d%%（成功 %d · 跳过 %d · 失败 %d / 共 %d）" % (
            name, self._job_pct, st.get("done", 0), st.get("skipped", 0),
            st.get("failed", 0), st.get("total", 0))
        self._sync_shell()

    def job_finished(self, job: dict) -> None:
        """任务收尾：浮层提示 + 任务栏闪烁 + 窗口图标加红点（人不在这一页时）。"""
        st = (job or {}).get("stats") or {}
        status = (job or {}).get("status")
        if status == "done":
            kind, text = "ok", "任务完成：%d 成功 · %d 跳过（共 %d 项）" % (
                st.get("done", 0), st.get("skipped", 0), st.get("total", 0))
        elif status == "partial":
            kind, text = "warn", "部分失败：%d 成功 · %d 失败（共 %d 项）" % (
                st.get("done", 0), st.get("failed", 0), st.get("total", 0))
        elif status == "failed":
            kind, text = "err", "任务失败：%d 项全部未成功" % st.get("total", 0)
        elif status == "cancelled":
            kind, text = "warn", "任务已取消"
        else:
            kind, text = "warn", "任务中断"

        # 人正看着执行页就不打扰，只弹浮层；否则闪任务栏 + 图标红点
        watching = self.isActiveWindow() and self.steps.currentRow() == 2
        self._unread = not watching
        self.job_state(job)
        if not watching:
            QApplication.alert(self, 0)
            self.setWindowIcon(self._icon_badge)
        self.notify(text, kind, 6000)

    def clear_unread(self) -> None:
        if not self._unread:
            return
        self._unread = False
        self.setWindowIcon(self._icon_base)
        self._sync_shell()

    def _sync_shell(self) -> None:
        status = self._job_status
        if status in ("running", "pending"):
            title = "[%d%%] 执行中 · LAN Updater Qt" % self._job_pct
            step = "3.  执行  ·  %d%%" % self._job_pct
        elif status == "cancelling":
            title = "正在取消 · LAN Updater Qt"
            step = "3.  执行  ·  正在取消"
        elif status == "awaiting":
            title = "等待设备拉取 · LAN Updater Qt"
            step = "3.  执行  ·  待拉取"
        elif self._unread:
            title = "● 任务结果待查看 · LAN Updater Qt"
            step = "3.  执行  ·  ●"
        else:
            title = self._base_title
            step = "3.  执行"
        self.setWindowTitle(title)
        self.steps.item(2).setText(step)
        self.lb_job_state.setText(self._job_line)

    # ---------------- 设置 ----------------
    def open_settings(self) -> None:
        dlg = SettingsDialog(self.core, self)
        dlg.saved.connect(self.apply_settings)
        dlg.exec()

    def apply_settings(self) -> None:
        """设置保存后同步到各页（排除规则、服务地址、默认目录提示）。"""
        self.page_files.reload_excludes(force=True)
        self.page_run.on_show()
        self.page_devices.reload()
        self.refresh_stat()
        self.notify("设置已保存", "ok")

    def open_data_dir(self) -> None:
        try:
            os.startfile(str(self.core.data_dir))     # noqa: S606 - 打开数据目录是预期行为
        except Exception as e:
            QMessageBox.warning(self, "打不开", str(e))

    # ---------------- 跳转 ----------------
    def show_job(self, job: dict) -> None:
        """从记录页跳到执行页看某个任务。"""
        self.steps.setCurrentRow(2)
        self.page_run.show_job(job)

    def refresh_stat(self) -> None:
        self._refresh_stat(self.stack.currentIndex())

    # ---------------- 切页 ----------------
    def _switch(self, row: int) -> None:
        if row < 0:
            return
        idx = self.steps.item(row).data(Qt.UserRole)
        if idx is None:
            return
        self.stack.setCurrentIndex(idx)
        self.title.setText(STEPS[idx][0])
        self.hint.setText(STEPS[idx][1])
        page = self.stack.currentWidget()
        if hasattr(page, "on_show"):
            page.on_show()
        self._refresh_stat(idx)
        if idx == 2:
            self.clear_unread()          # 进到执行页就等于看过了

    def _refresh_stat(self, idx: int) -> None:
        core = self.core
        if idx == 0:
            devs = core.devices.list()
            on = sum(1 for d in devs if d.get("online"))
            self.stat.setText("设备 %d · 在线 %d" % (len(devs), on))
            self.steps.item(0).setText("1.  设备" + ("  ·  %d" % len(devs) if devs else ""))
        elif idx == 1:
            mf = core.manifests.current()
            n = mf.get("count", 0) if mf else 0
            self.stat.setText("文件 %d" % n)
            self.steps.item(1).setText("2.  更新内容" + ("  ·  %d" % n if n else ""))
        elif idx == 2:
            http = core.http
            self.stat.setText("拉取服务 %s" % http.port if http.running else "拉取服务 未启动")
        else:
            self.stat.setText("v%s" % core.version)

    # ---------------- 窗口事件 ----------------
    def closeEvent(self, event) -> None:
        if not self.page_environment.controls.isEnabled():
            QMessageBox.information(self, "环境部署", "请等待本机操作完成后再退出。")
            event.ignore()
            return
        if self.core.jobs.active_jobs():
            QMessageBox.warning(self, "更新尚未结束", "请等待当前任务结束或在执行页安全取消后再退出。可以最小化窗口继续执行。")
            event.ignore()
            return
        if self.page_run.has_scheduled_task():
            if QMessageBox.question(self, "存在定时预约",
                                    "关闭工具将取消尚未执行的定时下发。确认取消并退出？",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                event.ignore()
                return
            self.page_run.cancel_scheduled("退出工具，已取消定时预约")
        try:
            self.core.http.stop()
        except Exception as exc:
            QMessageBox.warning(self, "服务停止失败", str(exc))
            event.ignore()
            return
        super().closeEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "toasts"):
            self.toasts.reposition()
