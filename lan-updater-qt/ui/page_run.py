"""步骤 3 · 执行：选设备与通道，下发并观察进度。

对照 Web 版补齐的点：
- HTTP 通道会先把内置拉取服务起起来，并给出带 -Server/-Ip/-Target 的完整命令
  （原来只弹半条命令，目标机照抄必然连不上）
- 目标目录旁有「浏览目标机」，不用手敲路径
- 通道、目标目录、选项、设备勾选实时写进会话，下次打开原样恢复
- 日志可清屏，进度区显示任务号与按设备的失败原因
"""
from __future__ import annotations

import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QDateTime, QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QCheckBox, QDateTimeEdit, QGroupBox, QHBoxLayout, QHeaderView,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QRadioButton, QTableWidget, QVBoxLayout, QWidget,
)

from .common import C_ERR, C_OK, C_TEXT3, color_item, human_size, item, label
from .dlg_agent import AgentCmdDialog
from .dlg_remote import RemoteBrowseDialog, is_admin_share, write_preview


class PageRun(QWidget):
    def __init__(self, core, parent=None):
        super().__init__(parent)
        self.core = core
        self.job = None
        self.files_provider = None      # 由 MainWindow 注入：返回选中文件 rel 列表
        self._loading = False
        self._job_restored = False      # 只在首次进页面时恢复上次任务，别覆盖用户刚改的勾选
        self._session_loaded = False
        self._loaded_defaults = None
        self._last_status = ""          # 用来识别任务状态跳变，做一次性提醒
        self._speed_job_id = None
        self._speed_samples = deque()   # 单调时钟 + 各设备实际传输字节，约 2 秒滚动窗口
        self._timer = QTimer(self)
        self._timer.setInterval(600)
        self._timer.timeout.connect(self._tick)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(800)
        self._save_timer.timeout.connect(self._save_session)
        # 预约仅保存在当前进程，退出或超出触发窗口不补发。
        self._schedule = None
        self._schedule_timer = QTimer(self)
        self._schedule_timer.setInterval(1000)
        self._schedule_timer.timeout.connect(self._schedule_tick)
        self._build()

    # ---------------- UI ----------------
    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(12)

        # 左：配置
        cfg_box = QGroupBox()
        cv = QVBoxLayout(cfg_box)
        cv.setSpacing(8)
        cv.addWidget(label("下发配置", "caption"))

        cv.addWidget(label("目标设备", "hint"))
        self.lst_dev = QListWidget()
        self.lst_dev.setMaximumHeight(140)
        self.lst_dev.itemChanged.connect(self._on_pick_changed)
        cv.addWidget(self.lst_dev)

        row = QHBoxLayout()
        b1 = QPushButton("全选")
        b1.setObjectName("Small")
        b1.clicked.connect(lambda: self._check_all(True))
        b2 = QPushButton("全不选")
        b2.setObjectName("Small")
        b2.clicked.connect(lambda: self._check_all(False))
        row.addWidget(b1)
        row.addWidget(b2)
        self.lb_pick = label("已选 0 台", "dim")
        row.addWidget(self.lb_pick)
        row.addStretch(1)
        cv.addLayout(row)

        cv.addWidget(label("传输通道", "hint"))
        ch_row = QHBoxLayout()
        self.rb_smb = QRadioButton("SMB 直写")
        self.rb_smb.setChecked(True)
        self.rb_http = QRadioButton("HTTP 拉取")
        ch_row.addWidget(self.rb_smb)
        ch_row.addWidget(self.rb_http)
        ch_row.addStretch(1)
        cv.addLayout(ch_row)
        self.lb_svc = label("", "dim")
        self.lb_svc.setWordWrap(True)
        cv.addWidget(self.lb_svc)

        cv.addWidget(label("SMB 全局默认（仅用于选择继承的设备）", "hint"))
        cred = QHBoxLayout()
        cred.setSpacing(6)
        self.ed_user = QLineEdit()
        self.ed_user.setPlaceholderText("留空 = 当前 Windows 账号")
        self.ed_user.textChanged.connect(self._update_cred_hint)
        cred.addWidget(self.ed_user, 1)
        self.ed_pwd = QLineEdit()
        self.ed_pwd.setPlaceholderText("留空 = 空密码")
        self.ed_pwd.textChanged.connect(self._update_cred_hint)
        cred.addWidget(self.ed_pwd, 1)
        save_creds = QPushButton("保存全局默认")
        save_creds.setObjectName("Small")
        save_creds.clicked.connect(self._save_creds)
        cred.addWidget(save_creds)
        cv.addLayout(cred)
        self.lb_cred = label("", "dim")
        self.lb_cred.setWordWrap(True)
        cv.addWidget(self.lb_cred)
        self.rb_smb.toggled.connect(self._on_channel_changed)
        self.rb_http.toggled.connect(self._on_channel_changed)

        cv.addWidget(label("目标目录覆盖（留空用各设备配置）", "hint"))
        trow = QHBoxLayout()
        trow.setSpacing(6)
        self.ed_target = QLineEdit()
        self.ed_target.setPlaceholderText("D:\\EbsVisionFlowMaster")
        self.ed_target.textChanged.connect(self._save_soon)
        trow.addWidget(self.ed_target, 1)
        b_browse = QPushButton("浏览目标机")
        b_browse.setObjectName("Small")
        b_browse.clicked.connect(self.browse_remote)
        trow.addWidget(b_browse)
        cv.addLayout(trow)

        self.cb_skip = QCheckBox("目标文件哈希一致时跳过")
        self.cb_skip.setChecked(True)
        self.cb_skip.toggled.connect(
            lambda on: self._option_changed("目标文件哈希一致时跳过", on))
        self.cb_bak = QCheckBox("覆盖前备份为 .lanupd.bak")
        self.cb_bak.setChecked(True)
        self.cb_bak.toggled.connect(
            lambda on: self._option_changed("覆盖前备份 .lanupd.bak", on))
        cv.addWidget(self.cb_skip)
        cv.addWidget(self.cb_bak)

        cv.addWidget(label("定时下发（SMB 单次）", "hint"))
        schedule_row = QHBoxLayout()
        schedule_row.setSpacing(6)
        self.dt_schedule = QDateTimeEdit(QDateTime.currentDateTime().addSecs(600))
        self.dt_schedule.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.dt_schedule.setCalendarPopup(True)
        self.dt_schedule.setToolTip("使用中心机本地日期和时间")
        schedule_row.addWidget(self.dt_schedule, 1)
        self.btn_schedule = QPushButton("预约下发")
        self.btn_schedule.setObjectName("Small")
        self.btn_schedule.clicked.connect(self._toggle_schedule)
        schedule_row.addWidget(self.btn_schedule)
        cv.addLayout(schedule_row)
        self.lb_schedule = label("需保持中心机及工具运行；到点不会自动停止远端程序。", "dim")
        self.lb_schedule.setWordWrap(True)
        cv.addWidget(self.lb_schedule)

        act = QHBoxLayout()
        self.btn_start = QPushButton("开始下发")
        self.btn_start.setObjectName("Primary")
        self.btn_start.setMinimumHeight(34)
        self.btn_start.clicked.connect(self.start)
        self.btn_stop = QPushButton("停止")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop)
        self.btn_agent = QPushButton("拉取命令")
        self.btn_agent.setEnabled(False)
        self.btn_agent.clicked.connect(self.show_agent)
        act.addWidget(self.btn_start, 2)
        act.addWidget(self.btn_stop, 1)
        act.addWidget(self.btn_agent, 1)
        cv.addLayout(act)
        self.lb_hint = label("SMB 直写需要目标机开启管理共享并有管理员权限。", "dim")
        self.lb_hint.setWordWrap(True)
        cv.addWidget(self.lb_hint)
        cv.addStretch(1)
        cfg_box.setMaximumWidth(380)
        top.addWidget(cfg_box)

        # 右：进度
        pg_box = QGroupBox()
        pv = QVBoxLayout(pg_box)
        pv.setSpacing(8)
        pv.addWidget(label("进度", "caption"))

        jrow = QHBoxLayout()
        self.lb_job = label("—", "dim")
        jrow.addWidget(self.lb_job)
        jrow.addStretch(1)
        pv.addLayout(jrow)

        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        pv.addWidget(self.bar)
        self.lb_stat = label("等待开始", "hint")
        pv.addWidget(self.lb_stat)
        self.lb_speed = label("当前拷贝速度：—", "hint")
        self.lb_speed.setToolTip("约 2 秒内实际传输字节增量 / 时间；不计跳过文件")
        pv.addWidget(self.lb_speed)

        self.tbl = QTableWidget(0, 5)
        self.tbl.setHorizontalHeaderLabels(["设备", "完成", "字节", "速度", "状态"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionMode(QAbstractItemView.NoSelection)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for i, w in ((1, 80), (2, 90), (3, 100), (4, 80)):
            self.tbl.setColumnWidth(i, w)
            hh.setSectionResizeMode(i, QHeaderView.Fixed)
        pv.addWidget(self.tbl, 1)

        lhead = QHBoxLayout()
        lhead.addWidget(label("日志", "hint"))
        lhead.addStretch(1)
        b_clear = QPushButton("清屏")
        b_clear.setObjectName("Small")
        b_clear.clicked.connect(lambda: self.log.clear())
        lhead.addWidget(b_clear)
        pv.addLayout(lhead)
        self.log = QPlainTextEdit()
        self.log.setObjectName("Log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(600)
        pv.addWidget(self.log, 1)
        top.addWidget(pg_box, 1)

        v.addLayout(top, 1)

    # ---------------- 数据 ----------------
    def on_show(self) -> None:
        # 设备可能增减，重建列表；但本次已勾选的设备要保住，别每次切页都重置
        if self._loaded_defaults is None or self._smb_defaults() == self._loaded_defaults:
            self._loaded_defaults = self.core.cfg.smb_defaults()
            with QSignalBlocker(self.ed_user), QSignalBlocker(self.ed_pwd):
                self.ed_user.setText(self._loaded_defaults[0])
                self.ed_pwd.setText(self._loaded_defaults[1])
        self._load_devices(set(self._picked()) if self._session_loaded else None)
        if not self._session_loaded:
            self._session_loaded = True
            self._load_session()
        self._update_cred_hint()
        self._update_svc_label()
        if not self._job_restored:
            self._job_restored = True
            self._load_last_job()

    def _load_devices(self, checked=None) -> None:
        devs = self.core.devices.list()
        if checked is None:
            checked = set(self.core.session.get().get("device_ids") or [])
        self._loading = True
        self.lst_dev.clear()
        for d in devs:
            text = "%s　%s%s" % (d.get("note") or d.get("name") or d["ip"], d["ip"],
                                 "" if d.get("online") is not False else "（离线）")
            if d.get("group"):
                text = "［%s］%s" % (d["group"], text)
            it = QListWidgetItem(text)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if d["id"] in checked else Qt.Unchecked)
            it.setData(Qt.UserRole, d["id"])
            it.setData(Qt.UserRole + 1, text)
            self.lst_dev.addItem(it)
        self._loading = False
        self._update_pick()

    def _load_session(self) -> None:
        s = self.core.session.get()
        picked = set(s.get("device_ids") or [])
        self._loading = True
        for i in range(self.lst_dev.count()):
            it = self.lst_dev.item(i)
            it.setCheckState(Qt.Checked if it.data(Qt.UserRole) in picked else Qt.Unchecked)
        if s.get("target"):
            self.ed_target.setText(s["target"])
        if s.get("channel") == "http":
            self.rb_http.setChecked(True)
        else:
            self.rb_smb.setChecked(True)
        self.cb_skip.setChecked(s.get("skip_same") is not False)
        self.cb_bak.setChecked(s.get("backup") is not False)
        self._loading = False

        self._update_pick()
        # 只是把界面刷成会话里的状态，别顺手写盘（否则打开页面就覆盖了上次的会话）
        self._loading = True
        self._on_channel_changed()
        self._loading = False

    def _smb_defaults(self) -> tuple[str, str]:
        return self.ed_user.text().strip(), self.ed_pwd.text()

    def _save_creds(self) -> None:
        user, password = self._smb_defaults()
        try:
            self.core.cfg.update({"smb_user": user, "smb_password": password})
        except OSError as e:
            QMessageBox.warning(self, "保存失败", str(e))
            return
        self._loaded_defaults = (user, password)
        self._update_cred_hint()
        self._notify("已保存 SMB 全局默认凭据", "ok")

    def _on_pick_changed(self, _item=None) -> None:
        self._update_pick()
        if not self._loading:
            self._save_soon()
            self._set_status("已勾选 %d 台设备" % len(self._picked()))

    def _update_pick(self) -> None:
        self.lb_pick.setText("已选 %d 台" % len(self._picked()))

    def _picked(self) -> list:
        out = []
        for i in range(self.lst_dev.count()):
            it = self.lst_dev.item(i)
            if it.checkState() == Qt.Checked:
                out.append(it.data(Qt.UserRole))
        return out

    def _update_cred_hint(self) -> None:
        defaults = self._smb_defaults()
        smb = self.rb_smb.isChecked()
        devices = {d["id"]: d for d in self.core.devices.list()} if smb else {}
        with QSignalBlocker(self.lst_dev):
            for i in range(self.lst_dev.count()):
                it = self.lst_dev.item(i)
                base = it.data(Qt.UserRole + 1)
                device = devices.get(it.data(Qt.UserRole))
                identity = self.core.smb_identity_label(device, defaults) if smb and device else ""
                text = "%s · %s" % (base, identity) if identity else base
                it.setText(text)
                it.setToolTip(text)
        if not smb:
            self.lb_cred.setText("HTTP 拉取不使用 SMB 凭据。浏览目标机仍通过 SMB。")
        elif defaults != self.core.cfg.smb_defaults():
            self.lb_cred.setText("本次输入用于浏览和下发。点「保存全局默认」可供以后使用。")
        else:
            self.lb_cred.setText("清空密码后保存即使用空密码。")

    def _on_channel_changed(self, checked: bool = False) -> None:
        self._update_cred_hint()
        self._update_svc_label()
        if self.rb_smb.isChecked():
            self.lb_hint.setText(
                "SMB 直写：把文件写到 \\\\目标IP\\盘符$\\目录。需要目标机开启管理共享、"
                "所选账号具备共享和目录写入权限。")
        else:
            self.lb_hint.setText(
                "HTTP 拉取：中心机只提供下载，需在目标设备上以管理员身份跑 pull.ps1。"
                "地址必须是目标机能访问到的本机 IP。")
        if not self._loading:
            self._save_soon()
            if checked:      # toggled 会来两次（关一个、开一个），只在选中时提示
                if self.rb_http.isChecked():
                    self._notify("通道：HTTP 拉取（点「开始下发」时自动启动拉取服务）", "info", 3000)
                else:
                    self._notify("通道：SMB 直写", "info", 2400)

    def _update_svc_label(self) -> None:
        http = self.core.http
        if self.rb_http.isChecked():
            if http.running:
                self.lb_svc.setText("拉取服务：%s" % http.url)
                self.lb_svc.setStyleSheet("color:%s; font-size:12px;" % C_OK)
            else:
                self.lb_svc.setText("拉取服务未启动，点「开始下发」会自动启动（端口 %d）"
                                    % int(self.core.cfg.get("port") or 8787))
                self.lb_svc.setStyleSheet("color:%s; font-size:12px;" % C_TEXT3)
        else:
            self.lb_svc.setText("")

    def _load_last_job(self) -> None:
        jobs = self.core.jobs.list()
        if not jobs:
            return
        j = jobs[0]
        active = j.get("status") in ("running", "awaiting", "pending", "cancelling")
        fresh = j.get("status") == "aborted" or (time.time() - float(j.get("created_ts") or 0)) < 600
        if not (active or fresh):
            return
        job = self.core.jobs.get(j["id"])
        if not job:
            return
        self.job = job
        self._last_status = job.get("status") or ""
        self._render(job)
        self._sync_shell()
        # 把任务里的设备补勾上，方便直接再跑一次
        ids = {it["device_id"] for it in (job.get("items") or [])}
        self._loading = True
        for i in range(self.lst_dev.count()):
            it = self.lst_dev.item(i)
            if it.data(Qt.UserRole) in ids:
                it.setCheckState(Qt.Checked)
        self._loading = False
        self._update_pick()
        lines = self.core.jobs.log_tail(job["id"], 200)
        if lines:
            self.log.setPlainText("\n".join(lines))
        if active:
            self._timer.start()

    def _check_all(self, on: bool) -> None:
        self._loading = True
        for i in range(self.lst_dev.count()):
            self.lst_dev.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self._loading = False
        self._update_pick()
        self._save_soon()
        self._set_status(("已全选 %d 台" % self.lst_dev.count()) if on else "已清空设备选择")

    def _option_changed(self, name: str, on: bool) -> None:
        self._save_soon()
        if not self._loading:
            self._set_status("%s：%s" % (name, "开" if on else "关"))

    # ---------------- 浏览 ----------------
    def browse_remote(self) -> None:
        if not self.core.devices.list():
            QMessageBox.information(self, "提示", "设备清单为空，先在第 1 步扫描或添加设备")
            return
        dev_id = (self._picked() or [""])[0]
        dlg = RemoteBrowseDialog(self.core, self, device_id=dev_id, purpose="run",
                                 smb_defaults=self._smb_defaults())
        if dlg.exec() != RemoteBrowseDialog.Accepted or not dlg.target:
            return
        self.ed_target.setText(dlg.target)
        share = dlg.share or ""
        dev = self.core.devices.get(dlg.selected_device_id) if share else None
        lines = ["本次下发目标：%s%s" % (
            dlg.target or "（共享根）",
            "" if is_admin_share(share) else "（共享内路径）")]
        if dev:
            old = dev.get("smb_share") or ""
            if old.lower() != share.lower():
                ans = QMessageBox.question(
                    self, "同步共享名",
                    "本次目标在共享 %s 下，这台设备当前配置的是 %s。\n\n"
                    "只有把共享名同步过去，下发才会写到这里（否则仍按旧共享拼路径）。\n"
                    "同步到设备「%s」吗？" % (share, old or "（按盘符自动）",
                                            dev.get("name") or dev["ip"]))
                if ans == QMessageBox.Yes:
                    dev = self.core.devices.upsert({
                        "id": dev["id"], "ip": dev["ip"],
                        # 盘符共享留空，按目标目录盘符自动推导
                        "smb_share": "" if is_admin_share(share) else share})
                    lines.append("共享名已同步为 %s" % share)
                else:
                    lines.append("共享名未改（下发可能仍走旧共享）")
            lines.append("写入：%s" % write_preview(dev["ip"], share, dlg.target))
            others = [i for i in self._picked() if i != dev["id"]]
            if others:
                lines.append("其余 %d 台仍用各自的共享配置。" % len(others))
        self._notify("\n".join(lines), "ok", 7000)
        self._set_status("本次下发目标：%s" % (dlg.target or "（共享根）"))

    # ---------------- 会话 ----------------
    def _collect_session(self) -> dict:
        return {
            "source_dir": (self.core.manifests.current() or {}).get("source_dir", ""),
            "files": list(self.files_provider() if self.files_provider else []),
            "device_ids": self._picked(),
            "channel": "http" if self.rb_http.isChecked() else "smb",
            "target": self.ed_target.text().strip(),
            "skip_same": self.cb_skip.isChecked(),
            "backup": self.cb_bak.isChecked(),
        }

    def _save_soon(self) -> None:
        if not self._loading:
            self._save_timer.start()

    def _save_session(self) -> None:
        try:
            self.core.save_session(self._collect_session())
        except Exception:
            pass

    # ---------------- 提示 ----------------
    def _notify(self, text: str, kind: str = "info", msec: int = 4200) -> None:
        w = self.window()
        if hasattr(w, "notify"):
            w.notify(text, kind, msec)

    def _set_status(self, text: str) -> None:
        w = self.window()
        if hasattr(w, "set_status"):
            w.set_status(text)

    def _sync_shell(self) -> None:
        """把当前任务状态同步到标题栏 / 侧栏 / 状态栏。"""
        w = self.window()
        if self.job and hasattr(w, "job_state"):
            w.job_state(self.job)

    # ---------------- 单次定时下发 ----------------
    def has_scheduled_task(self) -> bool:
        return self._schedule is not None

    def _sync_schedule_controls(self) -> None:
        pending = self.has_scheduled_task()
        active = bool(self.core.jobs.active_jobs())
        self.dt_schedule.setEnabled(not pending)
        self.btn_schedule.setText("取消预约" if pending else "预约下发")
        self.btn_schedule.setEnabled(pending or not active)
        self.btn_start.setEnabled(not pending and not active)

    def _schedule_snapshot(self) -> dict:
        """保存预约时的清单、选项、目标和 SMB 身份；仅驻留内存，不写入会话。"""
        from app.jobs import build_unc
        from app.smb import resolve_smb

        request = self._collect_session()
        if request["channel"] != "smb":
            raise ValueError("当前仅支持 SMB 直写定时下发；HTTP 需要目标机主动拉取。")
        if not request["files"] or not request["device_ids"]:
            raise ValueError("请先勾选下发文件和目标设备。")
        manifest = self.core.manifests.current()
        if (not manifest or not manifest.get("id") or not manifest.get("source_dir")
                or self.core.manifests.progress().get("building") or manifest.get("scan_errors")
                or manifest["source_dir"] != request["source_dir"]):
            raise ValueError("请先完成有效的源文件清单扫描。")
        files_page = getattr(self.window(), "page_files", None)
        if files_page is not None:
            entered = files_page.ed_src.text().strip()
            if (not entered or not files_page.btn_build.isEnabled()
                    or Path(entered).expanduser().resolve() != Path(manifest["source_dir"]).resolve()
                    or (files_page.manifest or {}).get("id") != manifest["id"]):
                raise ValueError("源目录或清单尚未同步，请完成扫描并确认文件。")
        excludes = tuple(files_page._excludes()) if files_page is not None else ()
        fmap = {f["rel"]: f for f in manifest.get("files", [])}
        request["files"] = sorted(set(request["files"]))
        request["device_ids"] = sorted(set(request["device_ids"]))
        if any(rel not in fmap or not fmap[rel].get("sha256") for rel in request["files"]):
            raise ValueError("所选文件清单已失效，请重新扫描。")
        defaults = self._smb_defaults()
        targets = []
        devices = []
        for did in request["device_ids"]:
            d = self.core.devices.get(did)
            if not d or d.get("enabled") is False:
                raise ValueError("所选设备已删除或禁用，请重新确认。")
            target = (request["target"] or d.get("target_root") or self.core.cfg.get("default_target") or "").strip()
            if not target:
                raise ValueError("目标设备未配置更新目录：" + d["ip"])
            share = d.get("smb_share") or ""
            unc = build_unc(d["ip"], share, target)
            targets.append("%s → %s" % (d["ip"], unc))
            devices.append((did, d["ip"], target, share, resolve_smb(d, defaults)))
        return {
            "request": request,
            "manifest_id": manifest["id"],
            "excludes": excludes,
            "files": [(rel, fmap[rel].get("size"), fmap[rel].get("mtime_ns"), fmap[rel]["sha256"])
                      for rel in request["files"]],
            "devices": devices,
            "targets": targets,
            "defaults": defaults,
            "execution": (self.core.cfg.get("concurrency", 4),
                          self.core.cfg.get("verify_after_copy", True)),
        }

    def _toggle_schedule(self) -> None:
        if self.has_scheduled_task():
            self.cancel_scheduled()
            return
        if self.core.jobs.active_jobs():
            self._notify("已有活动任务，暂不能预约下发", "warn")
            return
        try:
            due = self.dt_schedule.dateTime().toSecsSinceEpoch()
            if due <= time.time():
                raise ValueError("请选择未来的下发时间。")
            snapshot = self._schedule_snapshot()
        except Exception as exc:
            QMessageBox.warning(self, "无法预约", str(exc))
            return
        req = snapshot["request"]
        when = self.dt_schedule.dateTime().toString("yyyy-MM-dd HH:mm:ss")
        targets = snapshot["targets"]
        message = ("预约 %s（中心机本地时间）自动下发：%d 台 × %d 个文件。\n\n"
                   "源目录：%s\n%s\n\n"
                   "请确保目标设备处于允许更新的维护窗口，远端程序不会自动停止或启动。"
                   "本工具必须保持运行，退出后预约取消；配置变化或错过时间不会自动补发。"
                   "已替换文件不会自动回滚。") % (
                       when, len(req["device_ids"]), len(req["files"]), req["source_dir"],
                       "\n".join(targets[:20]) + ("\n…其余 %d 台" % (len(targets) - 20) if len(targets) > 20 else ""))
        if QMessageBox.question(self, "确认定时下发", message, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        if due <= time.time():
            QMessageBox.warning(self, "无法预约", "所选时间已过，请重新选择。")
            return
        self._schedule = (due, snapshot, when, time.time(), time.monotonic())
        self._schedule_timer.start()
        self.lb_schedule.setText("已预约：%s · %d 台 / %d 文件" % (
            when, len(req["device_ids"]), len(req["files"])))
        self._sync_schedule_controls()
        self._notify("定时下发已预约：" + when, "ok")

    def cancel_scheduled(self, message: str = "已取消定时预约", kind: str = "info") -> None:
        if not self.has_scheduled_task():
            return
        self._schedule_timer.stop()
        self._schedule = None
        self.lb_schedule.setText(message)
        self._sync_schedule_controls()
        self._notify(message, kind, 6000)

    def _schedule_tick(self) -> None:
        if not self.has_scheduled_task():
            self._schedule_timer.stop()
            return
        due, expected, when, wall_start, mono_start = self._schedule
        now = time.time()
        if abs((now - wall_start) - (time.monotonic() - mono_start)) > 30:
            self.cancel_scheduled("中心机时间发生较大变化，请重新预约", "warn")
            return
        late = now - due
        if late < 0:
            return
        if late > 30:
            self.cancel_scheduled("已错过预约时间，不自动补发：" + when, "warn")
            return
        if self.core.jobs.active_jobs() or QApplication.activeModalWidget() is not None:
            self.cancel_scheduled("到点时有活动任务或对话框，已取消预约", "warn")
            return
        env_page = getattr(self.window(), "page_environment", None)
        if env_page is not None and not env_page.controls.isEnabled():
            self.cancel_scheduled("本机环境部署操作尚未结束，已取消预约", "warn")
            return
        try:
            if self._schedule_snapshot() != expected:
                raise ValueError("预约后设备、文件清单或下发配置已变化，请重新预约。")
            if time.time() - due > 30:
                raise ValueError("已超过预约触发窗口，不自动补发。")
        except Exception as exc:
            self.cancel_scheduled("定时下发未执行：" + str(exc), "warn")
            return

        # 先消费预约，确保任何失败都不会再次自动启动。
        self._schedule_timer.stop()
        self._schedule = None
        self._sync_schedule_controls()
        req = expected["request"]
        try:
            if self._execute(req["files"], req["device_ids"], "smb", scheduled=(due, expected)):
                self.lb_schedule.setText("已触发定时下发：" + when)
        except Exception as exc:
            self.lb_schedule.setText("定时下发失败，请核对任务记录后手动处理。")
            self._notify("定时下发失败：" + str(exc), "err", 8000)
        finally:
            self._sync_schedule_controls()

    # ---------------- 执行 ----------------
    def start(self) -> None:
        if self.has_scheduled_task():
            self._notify("已有定时预约，请先取消再手动下发", "warn")
            return
        if self.core.jobs.active_jobs():
            self._notify("已有活动任务，请等待结束", "warn")
            return
        files = list(self.files_provider() if self.files_provider else [])
        devs = self._picked()
        if not files:
            self._notify("先在「更新内容」里勾选要下发的文件", "warn")
            return
        if not devs:
            self._notify("先勾选目标设备", "warn")
            return
        channel = "http" if self.rb_http.isChecked() else "smb"

        targets = []
        for did in devs:
            d = self.core.devices.get(did)
            if d:
                target = self.ed_target.text().strip() or d.get("target_root") or self.core.cfg.get("default_target")
                if channel == "smb":
                    from app.jobs import build_unc
                    target = build_unc(d["ip"], d.get("smb_share") or "", target)
                targets.append("%s → %s" % (d["ip"], target))
        if QMessageBox.question(self, "确认下发", "将向 %d 台设备下发 %d 个文件。\n\n%s\n\n请确认目标位置和现场程序状态。已替换文件不会自动回滚。" % (
                len(devs), len(files), "\n".join(targets[:20]) + ("\n…" if len(targets) > 20 else "")), QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return

        self._execute(files, devs, channel)

    def _execute(self, files, devs, channel, scheduled=None) -> bool:
        # HTTP 通道先把服务起起来，起不来就别建任务，否则任务永远停在"等待拉取"
        if channel == "http":
            try:
                port = self.core.ensure_http()
            except Exception as e:
                QMessageBox.critical(self, "HTTP 拉取服务启动失败",
                                     "%s\n\n可以在「设置」里换一个端口，或改用 SMB 直写。" % e)
                return False
            if port != int(self.core.cfg.get("port") or 8787):
                self.lb_svc.setText("端口 %d 被占用，本次使用 %d" % (
                    int(self.core.cfg.get("port") or 8787), port))
            self._update_svc_label()

        job = None
        try:
            job = self.core.jobs.create(
                files=files, device_ids=devs, channel=channel,
                target_override=self.ed_target.text().strip(),
                skip_same=self.cb_skip.isChecked(), backup=self.cb_bak.isChecked())
            self._save_timer.stop()
            self.core.save_session(self._collect_session())
            defaults = self._smb_defaults() if channel == "smb" else None
            if scheduled is not None:
                due, expected = scheduled
                from app.jobs import build_unc
                expected_items = {
                    (did, ip, target, share, rel, size, mtime, digest,
                     build_unc(ip, share, target, rel))
                    for did, ip, target, share, _identity in expected["devices"]
                    for rel, size, mtime, digest in expected["files"]
                }
                actual_items = {
                    (it["device_id"], it["ip"], it["target_root"], it["share"],
                     it["rel"], it["size"], it.get("mtime_ns"), it["sha256"], it["target_path"])
                    for it in job["items"]
                }
                if (job.get("manifest_id") != expected["manifest_id"]
                        or job.get("source_dir") != expected["request"]["source_dir"]
                        or actual_items != expected_items
                        or len(job["items"]) != len(expected_items)
                        or self._schedule_snapshot() != expected):
                    raise ValueError("任务创建期间配置发生变化，已禁止启动。")
                if not 0 <= time.time() - due <= 30:
                    raise ValueError("已超出预约时间窗口，已禁止启动。")
            self.core.jobs.start(job["id"], smb_defaults=defaults)
        except Exception as e:
            if job:
                try:
                    current = self.core.jobs.get(job["id"])
                    if current and current.get("status") == "pending":
                        self.core.jobs.cancel(job["id"])
                except Exception:
                    pass
            if scheduled:
                self.lb_schedule.setText("定时下发未启动：" + str(e))
                self._notify("定时下发未启动：" + str(e), "err", 8000)
            else:
                QMessageBox.critical(self, "创建任务失败", str(e))
            return False

        self.job = self.core.jobs.get(job["id"])
        self.log.clear()
        self._render(self.job)
        self._last_status = self.job.get("status") if self.job else ""
        self._sync_shell()
        self._notify("开始下发：%d 台 × %d 个文件" % (len(devs), len(files)), "ok")
        self._timer.start()

        if channel == "http":
            self._open_agent()
        return True

    def stop(self) -> None:
        if not self.job:
            return
        msg = "停止当前任务？已复制的文件不会回滚。"
        if self.job.get("channel") == "http":
            msg = "请先在所有目标机停止正在运行的 pull.ps1，并确认不再进行文件替换。确认后撤销任务授权，已替换文件不会回滚。"
        if QMessageBox.question(self, "确认", msg) \
                != QMessageBox.Yes:
            return
        try:
            self.core.jobs.cancel(self.job["id"])
        except Exception as e:
            QMessageBox.critical(self, "取消失败", str(e))
        self._tick()

    def show_agent(self) -> None:
        if not self.job or self.job.get("channel") != "http":
            QMessageBox.information(self, "提示", "当前任务不是 HTTP 拉取通道")
            return
        self._open_agent()

    def show_job(self, job: dict) -> None:
        """从记录页跳到某个历史任务。"""
        active = self.core.jobs.active_jobs()
        if active and active[0]["id"] != job["id"]:
            QMessageBox.information(self, "任务执行中", "请先等待当前任务结束，再查看其他历史任务。")
            return
        self.job = job
        self._last_status = job.get("status") or ""
        self._render(job)
        lines = self.core.jobs.log_tail(job["id"], 200)
        self.log.setPlainText("\n".join(lines) if lines else "")
        self._update_svc_label()
        self._sync_shell()
        if job.get("status") in ("running", "awaiting", "pending", "cancelling"):
            self._timer.start()

    def _open_agent(self) -> None:
        job = self.core.jobs.get(self.job["id"]) if self.job else None
        if not job:
            return
        AgentCmdDialog(self.core, job, self).exec()
        self._update_svc_label()

    def _tick(self) -> None:
        if not self.job:
            self._timer.stop()
            return
        job = self.core.jobs.get(self.job["id"])
        if not job:
            self._timer.stop()
            return
        prev = self._last_status
        self.job = job
        self._render(job)
        if job.get("status") != prev:
            self._last_status = job.get("status") or ""
            self._on_status_change(job, prev)
        else:
            self._sync_shell()          # 进度百分比同步到标题栏
        lines = self.core.jobs.log_tail(job["id"], 200)
        if lines:
            sb = self.log.verticalScrollBar()
            at_bottom = sb.value() >= sb.maximum() - 24
            self.log.setPlainText("\n".join(lines))
            if at_bottom:
                sb.setValue(sb.maximum())
        if job.get("status") not in ("running", "awaiting", "pending", "cancelling"):
            self._timer.stop()

    def _on_status_change(self, job: dict, prev: str) -> None:
        """任务状态跳变时只提醒一次（浮层 / 任务栏 / 图标红点）。"""
        status = job.get("status") or ""
        w = self.window()
        if status == "awaiting" and prev in ("", "pending"):
            self._notify("任务已就绪，等待设备端拉取（点「拉取命令」可再看命令）", "info", 6000)
        if status in ("done", "partial", "failed", "cancelled", "aborted"):
            if hasattr(w, "job_finished"):
                w.job_finished(job)
                return
        if hasattr(w, "job_state"):
            w.job_state(job)

    # ---------------- 渲染 ----------------
    def _sample_copy_speed(self, job, counters: dict) -> dict:
        """每次进度刷新复用任务快照，按设备计算近 2 秒的字节增量。"""
        active = job.get("status") in ("running", "pending", "awaiting", "cancelling")
        jid = job.get("id")
        if jid != self._speed_job_id or not active:
            self._speed_samples.clear()
            self._speed_job_id = jid if active else None
        if not active:
            return {}
        now = time.monotonic()
        samples = self._speed_samples
        samples.append((now, counters))
        while len(samples) > 1 and samples[1][0] <= now - 2.0:
            samples.popleft()
        t0, before = samples[0]
        elapsed = now - t0
        if elapsed <= 0:
            return {}
        return {did: max(0, count - before.get(did, count)) / elapsed
                for did, count in counters.items()}

    def _render(self, job) -> None:
        st = job.get("stats") or {}
        status = job.get("status")
        names = {"pending": "等待中", "running": "执行中", "done": "已完成", "partial": "部分失败",
                 "failed": "失败", "cancelled": "已取消", "awaiting": "等待设备拉取",
                 "aborted": "中断", "cancelling": "正在取消"}
        self.bar.setValue(int(st.get("percent") or 0))
        color = C_OK if status == "done" else (C_ERR if st.get("failed") else "#2563eb")
        self.bar.setStyleSheet(
            "QProgressBar{border:1px solid #e3e8ef;border-radius:4px;background:#eef2f8;height:8px;}"
            "QProgressBar::chunk{background:%s;border-radius:3px;}" % color)
        self.lb_stat.setText("%s　成功 %d · 跳过 %d · 失败 %d · 取消 %d / 共 %d　%s / %s" % (
            names.get(status, status), st.get("done", 0), st.get("skipped", 0),
            st.get("failed", 0), st.get("cancelled", 0), st.get("total", 0),
            human_size(st.get("bytes_done")), human_size(st.get("bytes_total"))))
        self.lb_job.setText("#%s · %s · %s" % (
            job.get("id", ""), "HTTP 拉取" if job.get("channel") == "http" else "SMB 直写",
            job.get("created", "")))
        running = status in ("running", "pending", "awaiting", "cancelling")
        self.btn_stop.setEnabled(running and status != "cancelling")
        self._sync_schedule_controls()
        self.btn_agent.setEnabled(job.get("channel") == "http" and status in ("awaiting", "running"))

        groups = {}
        order = []
        is_http = job.get("channel") == "http"
        for it in job.get("items") or []:
            did = it["device_id"]
            if did not in groups:
                groups[did] = {"name": it["device_name"], "ip": it["ip"],
                               "total": 0, "fin": 0, "fail": 0, "sent": 0, "copied": 0, "errors": []}
                order.append(did)
            g = groups[did]
            g["total"] += 1
            g["sent"] += it.get("sent") or 0
            if it["status"] != "skipped":
                # HTTP 端仅在文件完成后回报，不能视为实时网络吞吐。
                g["copied"] += (it.get("sent") if is_http else it.get("copied_bytes")) or 0
            if it["status"] in ("done", "skipped"):
                g["fin"] += 1
            elif it["status"] == "failed":
                g["fin"] += 1
                g["fail"] += 1
                if it.get("error"):
                    g["errors"].append("%s: %s" % (it["rel"], it["error"]))

        rates = self._sample_copy_speed(job, {did: g["copied"] for did, g in groups.items()})
        speed_text = human_size(sum(rates.values())) + "/s" if running else "—"
        speed_label = "HTTP 回报速率（非实时）" if is_http else "当前拷贝速度"
        self.lb_speed.setText("%s：%s" % (speed_label, speed_text))
        speed_tip = ("HTTP 按文件回报字节，显示近 2 秒的回报速率，"
                     "大文件下载期间可能为 0，非实时网速。" if is_http else
                     "近 2 秒实际写入的源文件字节 / 时间；多设备合计，不计跳过、备份及校验。")
        self.lb_speed.setToolTip(speed_tip)
        self.tbl.horizontalHeaderItem(3).setText("回报速率" if is_http else "速度")
        self.tbl.horizontalHeaderItem(3).setToolTip(speed_tip)
        self.tbl.setRowCount(len(order))
        for r, did in enumerate(order):
            g = groups[did]
            name_it = item("%s  %s" % (g["name"], g["ip"]))
            if g["errors"]:
                name_it.setToolTip("\n".join(g["errors"][:3]))
            self.tbl.setItem(r, 0, name_it)
            self.tbl.setItem(r, 1, item("%d/%d" % (g["fin"], g["total"]),
                                        align=Qt.AlignRight | Qt.AlignVCenter))
            self.tbl.setItem(r, 2, color_item(human_size(g["sent"]), C_TEXT3))
            rate = human_size(rates.get(did, 0)) + "/s" if running else "—"
            speed_it = color_item(rate, C_TEXT3)
            speed_it.setToolTip(speed_tip)
            self.tbl.setItem(r, 3, speed_it)
            if g["fail"]:
                st_it = color_item("%d 失败" % g["fail"], C_ERR)
                if g["errors"]:
                    st_it.setToolTip("\n".join(g["errors"][:3]))
                self.tbl.setItem(r, 4, st_it)
            elif g["fin"] == g["total"]:
                self.tbl.setItem(r, 4, color_item("正常", C_OK))
            else:
                self.tbl.setItem(r, 4, color_item("进行中", C_TEXT3))
