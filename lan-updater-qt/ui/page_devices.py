"""步骤 1 · 设备：扫描网段、维护设备清单。

对照 Web 版补齐的点：
- 设备清单有「分组」「SMB 共享」两列（普通共享替代 D$ 的现场做法全靠它）
- 每行「测」按钮：真写一个探针文件，状态列直接显示可写 / 不可写
- 每行「浏览」按钮：进目标机看真实目录，选中的路径写回目标目录
- 手动添加走完整表单（IP / 名称 / 分组 / 共享 / 目标目录），不再只问一个 IP
- 表格可全选 / 全不选，扫描结果给出「在线几台、几台仅 ARP、几台未加入」
- 在线检测和可写测试放后台线程，不再卡住窗口
"""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLineEdit, QMessageBox,
    QProgressBar, QPushButton, QSizePolicy, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from .common import C_ERR, C_OK, C_TEXT2, C_TEXT3, C_WARN, Worker, check_item, color_item, item, label
from .dlg_device import DeviceDialog
from .dlg_remote import RemoteBrowseDialog, is_admin_share, norm_share, write_preview

COL_PICK, COL_EN, COL_NAME, COL_IP, COL_NOTE, COL_GROUP, COL_TARGET, COL_SHARE, COL_STATE, COL_OP = range(10)


class PageDevices(QWidget):
    def __init__(self, core, parent=None):
        super().__init__(parent)
        self.core = core
        self._loading = False
        self._probe = {}                  # dev_id -> {"ok": bool, "msg": str}
        self._probing = set()             # 正在测的，避免连点排队
        self._op_cache = {}               # dev_id -> 操作列按钮容器（复用，避免重复创建）
        self._workers = []
        self._timer = QTimer(self)
        self._timer.setInterval(700)
        self._timer.timeout.connect(self._poll_scan)
        self._build()
        self.reload()

    # ---------------- UI ----------------
    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)

        # --- 扫描 ---
        top = QWidget()
        top.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        tv = QVBoxLayout(top)
        tv.setContentsMargins(0, 0, 0, 0)
        tv.setSpacing(8)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(label("网段"))
        self.ed_cidr = QLineEdit()
        self.ed_cidr.setPlaceholderText("192.168.1.0/24 或 192.168.1.10-80")
        self.ed_cidr.setMinimumWidth(250)
        row.addWidget(self.ed_cidr)
        self.btn_scan = QPushButton("开始扫描")
        self.btn_scan.setObjectName("Primary")
        self.btn_scan.clicked.connect(self.start_scan)
        row.addWidget(self.btn_scan)
        self.btn_online = QPushButton("刷新在线状态")
        self.btn_online.clicked.connect(self.refresh_online)
        row.addWidget(self.btn_online)
        self.lb_scan = label("", "dim")
        row.addWidget(self.lb_scan)
        row.addStretch(1)
        tv.addLayout(row)

        self.pg_scan = QProgressBar()
        self.pg_scan.setRange(0, 100)
        self.pg_scan.setValue(0)
        self.pg_scan.setVisible(False)
        tv.addWidget(self.pg_scan)

        self.lb_scan_sum = label("", "dim")
        self.lb_scan_sum.setVisible(False)
        tv.addWidget(self.lb_scan_sum)

        self.tbl_scan = QTableWidget(0, 6)
        self.tbl_scan.setHorizontalHeaderLabels(["", "IP", "主机名", "备注名", "开放端口", "状态"])
        self._setup_table(self.tbl_scan, [30, 130, 160, 150, 160, 80])
        self.tbl_scan.setVisible(False)
        self.tbl_scan.setMaximumHeight(180)
        tv.addWidget(self.tbl_scan)

        act = QHBoxLayout()
        self.btn_import = QPushButton("加入选中设备")
        self.btn_import.setObjectName("Primary")
        self.btn_import.clicked.connect(self.import_scan)
        self.btn_import.setVisible(False)
        self.btn_scan_all = QPushButton("全选可加入")
        self.btn_scan_all.setObjectName("Small")
        self.btn_scan_all.clicked.connect(self._select_all_scan)
        self.btn_scan_all.setVisible(False)
        act.addWidget(self.btn_import)
        act.addWidget(self.btn_scan_all)
        act.addStretch(1)
        tv.addLayout(act)

        v.addWidget(top)

        # --- 设备清单 ---
        head = QHBoxLayout()
        head.addWidget(label("设备清单", "title"))
        head.addStretch(1)
        self.lb_dev = label("", "dim")
        head.addWidget(self.lb_dev)
        v.addLayout(head)

        tools = QHBoxLayout()
        tools.setSpacing(6)
        tools.addWidget(label("批量目标目录"))
        self.ed_bulk = QLineEdit()
        self.ed_bulk.setPlaceholderText("D:\\EbsVisionFlowMaster")
        self.ed_bulk.setMinimumWidth(200)
        tools.addWidget(self.ed_bulk)
        self.ed_bulk_share = QLineEdit()
        self.ed_bulk_share.setPlaceholderText("共享名（可空）")
        self.ed_bulk_share.setMaximumWidth(130)
        self.ed_bulk_share.setToolTip(
            "填普通共享（如 DeployShare）时，目标目录按「共享内路径」解释；\n"
            "盘符共享（D$）不用填，留空即可")
        tools.addWidget(self.ed_bulk_share)
        b = QPushButton("应用到勾选")
        b.clicked.connect(self.apply_bulk)
        tools.addWidget(b)
        b_pick_all = QPushButton("全选")
        b_pick_all.setObjectName("Small")
        b_pick_all.clicked.connect(lambda: self._check_all(True))
        tools.addWidget(b_pick_all)
        b_pick_none = QPushButton("全不选")
        b_pick_none.setObjectName("Small")
        b_pick_none.clicked.connect(lambda: self._check_all(False))
        tools.addWidget(b_pick_none)
        tools.addStretch(1)
        b_browse = QPushButton("浏览目录")
        b_browse.clicked.connect(self.browse_selected)
        tools.addWidget(b_browse)
        b_add = QPushButton("＋ 手动添加")
        b_add.clicked.connect(self.add_manual)
        tools.addWidget(b_add)
        v.addLayout(tools)

        self.lb_empty = label("还没有设备：填好网段点「开始扫描」，或点「＋ 手动添加」填一个 IP。", "dim")
        self.lb_empty.setAlignment(Qt.AlignCenter)
        self.lb_empty.setMinimumHeight(120)

        self.tbl_dev = QTableWidget(0, 10)
        self.tbl_dev.setHorizontalHeaderLabels(
            ["下发", "启用", "名称", "IP", "备注名", "分组", "目标目录", "SMB共享", "状态", "操作"])
        self.tbl_dev.horizontalHeaderItem(COL_NOTE).setToolTip(
            "双击编辑备注名，留空则执行页显示原设备名称")
        self.tbl_dev.horizontalHeaderItem(COL_TARGET).setToolTip(
            "盘符共享（D$）填 D:\\App；普通共享（DeployShare）填共享内路径，如 App，共享根填 \\")
        self.tbl_dev.horizontalHeaderItem(COL_SHARE).setToolTip(
            "留空 = 按目标目录盘符自动用 D$；普通共享填共享名，如 DeployShare")
        self._setup_table(self.tbl_dev, [44, 44, 128, 116, 150, 78, 240, 90, 68, 172])
        hh = self.tbl_dev.horizontalHeader()
        hh.setSectionResizeMode(COL_TARGET, QHeaderView.Stretch)
        hh.setSectionResizeMode(COL_NAME, QHeaderView.Interactive)
        self.tbl_dev.itemChanged.connect(self._on_dev_changed)

        devbox = QWidget()
        dv = QVBoxLayout(devbox)
        dv.setContentsMargins(0, 0, 0, 0)
        dv.setSpacing(8)
        dv.addWidget(self.lb_empty)
        dv.addWidget(self.tbl_dev, 1)
        v.addWidget(devbox, 1)

    @staticmethod
    def _setup_table(tbl: QTableWidget, widths) -> None:
        tbl.verticalHeader().setVisible(False)
        tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        tbl.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                            | QAbstractItemView.SelectedClicked)
        tbl.setAlternatingRowColors(False)
        hh = tbl.horizontalHeader()
        for i, w in enumerate(widths):
            tbl.setColumnWidth(i, w)
        hh.setStretchLastSection(False)
        hh.setSectionResizeMode(len(widths) - 1, QHeaderView.Fixed)

    # ---------------- 数据 ----------------
    def on_show(self) -> None:
        self.reload()

    def reload(self) -> None:
        self._loading = True
        if not self.ed_cidr.text():
            guess = self.core.cfg.get("scan_cidr") or ""
            if not guess:
                try:
                    guess = self.core.guess_cidr()
                except Exception:
                    guess = "192.168.1.0/24"
            self.ed_cidr.setText(guess)
        if not self.ed_bulk.text():
            self.ed_bulk.setText(self.core.cfg.get("default_target") or "")

        devs = self.core.devices.list()
        # 先决定可见性再填行：表格隐藏时创建的单元格按钮会拿不到位图坐标，
        # 再次显示时按钮会挤在左上角（Qt 的已知行为），所以顺序不能反。
        self.lb_empty.setVisible(not devs)
        self.tbl_dev.setVisible(bool(devs))
        self.tbl_dev.setRowCount(len(devs))
        for r, d in enumerate(devs):
            self.tbl_dev.setItem(r, COL_PICK, check_item(False))
            self.tbl_dev.setItem(r, COL_EN, check_item(d.get("enabled", True)))
            self.tbl_dev.setItem(r, COL_NAME, item(d.get("name") or "", editable=True))
            self.tbl_dev.setItem(r, COL_IP, item(d.get("ip") or "", editable=True))
            self.tbl_dev.setItem(r, COL_NOTE, item(d.get("note") or "", editable=True))
            self.tbl_dev.setItem(r, COL_GROUP, item(d.get("group") or "", editable=True))
            self.tbl_dev.setItem(r, COL_TARGET, item(d.get("target_root") or "", editable=True))
            self.tbl_dev.setItem(r, COL_SHARE, item(d.get("smb_share") or "", editable=True))
            self._set_state_cell(r, d)
            self.tbl_dev.setCellWidget(r, COL_OP, self._op_cell(d))
            self.tbl_dev.item(r, COL_IP).setData(Qt.UserRole, d["id"])

        self.lb_dev.setText("%d 台设备" % len(devs))
        self._refresh_scan_notes()
        self._loading = False
        # 已删除设备的按钮容器不再留引用，否则下次同 id 复用时是个空壳
        ids = {d["id"] for d in devs}
        for dev_id in list(self._op_cache):
            if dev_id in ids:
                continue
            w = self._op_cache.pop(dev_id)
            try:
                w.setParent(None)
                w.deleteLater()
            except RuntimeError:
                pass
        self.tbl_dev.viewport().update()
        self._refresh_stat()

    def _set_state_cell(self, r: int, d: dict) -> None:
        pr = self._probe.get(d.get("id"))
        ports = ", ".join(str(p) for p in (d.get("ports") or [])) or "-"
        base_tip = "IP %s\n开放端口 %s\nSMB %s\n最后检测 %s" % (
            d.get("ip"), ports, "可用" if d.get("smb") else "未确认",
            d.get("checked_at") or "未检测")
        if pr is not None:
            it = color_item("可写" if pr.get("ok") else "不可写", C_OK if pr.get("ok") else C_ERR)
            it.setToolTip("%s\n%s" % (base_tip, pr.get("msg") or ""))
        elif d.get("online") is True:
            it = color_item("在线", C_OK)
            it.setToolTip(base_tip)
        elif d.get("checked_at"):
            it = color_item("离线", C_ERR)
            it.setToolTip(base_tip)
        else:
            it = color_item("未知", C_TEXT3)
            it.setToolTip(base_tip)
        self.tbl_dev.setItem(r, COL_STATE, it)

    def _op_cell(self, d: dict) -> QWidget:
        """操作列按钮容器。按设备 id 缓存复用：

        每次 reload 都新建按钮的话，旧控件要等 deleteLater 才消失，
        中间会叠在视图上（截图和快速操作时能看到重影）。
        """
        dev_id = d["id"]
        cached = self._op_cache.get(dev_id)
        if cached is not None:
            try:
                cached.objectName()      # 访问底层对象：已被 Qt 删掉会抛 RuntimeError
                return cached
            except RuntimeError:
                self._op_cache.pop(dev_id, None)

        box = QWidget()
        bl = QHBoxLayout(box)
        bl.setContentsMargins(2, 0, 2, 0)
        bl.setSpacing(3)

        b_test = QPushButton("测")
        b_test.setObjectName("Small")
        b_test.setFixedSize(30, 22)
        b_test.setToolTip("在目标目录写一个探针文件，确认能不能写进去")
        b_test.clicked.connect(lambda _=False, i=dev_id: self.probe_device(i))
        b_browse = QPushButton("浏览")
        b_browse.setObjectName("Small")
        b_browse.setFixedSize(44, 22)
        b_browse.setToolTip("打开目标机目录浏览，选中后写回这一行的目标目录")
        b_browse.clicked.connect(lambda _=False, i=dev_id: self.browse_device(i))
        b_edit = QPushButton("编辑")
        b_edit.setObjectName("Small")
        b_edit.setFixedSize(44, 22)
        b_edit.setToolTip("编辑设备及其 SMB 凭据")
        b_edit.clicked.connect(lambda _=False, i=dev_id: self.edit_device(i))
        b_del = QPushButton("删")
        b_del.setObjectName("Small")
        b_del.setFixedSize(30, 22)
        b_del.clicked.connect(lambda _=False, i=dev_id: self.delete_device(i))
        bl.addWidget(b_test)
        bl.addWidget(b_browse)
        bl.addWidget(b_edit)
        bl.addWidget(b_del)
        self._op_cache[dev_id] = box
        return box

    def _row_of(self, dev_id: str):
        for r in range(self.tbl_dev.rowCount()):
            it = self.tbl_dev.item(r, COL_IP)
            if it and it.data(Qt.UserRole) == dev_id:
                return r
        return -1

    def _run_bg(self, fn, on_ok, on_err) -> None:
        w = Worker(fn)
        w.done.connect(on_ok)
        w.failed.connect(on_err)
        self._workers.append(w)
        w.start()

    def _notify(self, text: str, kind: str = "info", msec: int = 4200) -> None:
        w = self.window()
        if hasattr(w, "notify"):
            w.notify(text, kind, msec)

    def _set_status(self, text: str) -> None:
        w = self.window()
        if hasattr(w, "set_status"):
            w.set_status(text)

    def _refresh_stat(self) -> None:
        w = self.window()
        if hasattr(w, "refresh_stat"):
            w.refresh_stat()

    # ---------------- 扫描 ----------------
    def start_scan(self) -> None:
        cidr = self.ed_cidr.text().strip()
        if not cidr:
            self._notify("请填写网段", "warn")
            return
        try:
            self.core.scan(cidr, float(self.core.cfg.get("scan_tcp_timeout") or 0.35),
                           int(self.core.cfg.get("scan_workers") or 48))
            self.core.cfg.update({"scan_cidr": cidr})
        except Exception as e:
            self._notify("扫描失败：%s" % e, "err", 6000)
            return
        self.btn_scan.setEnabled(False)
        self.pg_scan.setVisible(True)
        self.pg_scan.setValue(0)
        self.tbl_scan.setVisible(True)
        self.lb_scan_sum.setVisible(True)
        self.btn_import.setVisible(True)
        self.btn_scan_all.setVisible(True)
        self._timer.start()

    def _poll_scan(self) -> None:
        st = self.core.scan_status()
        self.pg_scan.setValue(int(st.get("percent") or 0))
        found = st.get("found") or []
        self.lb_scan.setText(
            "%s %d/%d　发现 %d 台　%.0fs" % (
                "扫描中" if st.get("running") else "完成",
                st.get("done", 0), st.get("total", 0), len(found), st.get("elapsed") or 0)
        )
        self._render_scan(found)
        if not st.get("running"):
            self._timer.stop()
            self.btn_scan.setEnabled(True)
            if st.get("error"):
                self.lb_scan_sum.setText("扫描出错：%s" % st["error"])
                self.lb_scan_sum.setStyleSheet("color:%s; font-size:12px;" % C_ERR)
            else:
                arp = sum(1 for f in found if f.get("via") == "arp")
                known = {d.get("ip") for d in self.core.devices.list()}
                new = sum(1 for f in found if f["ip"] not in known)
                txt = "在线 %d 台" % len(found)
                if arp:
                    txt += "（其中 %d 台仅 ARP 发现，端口未响应）" % arp
                txt += "，%d 台未加入清单" % new
                self.lb_scan_sum.setText(txt)
                self.lb_scan_sum.setStyleSheet("color:%s; font-size:12px;" % C_TEXT3)

    def _render_scan(self, found) -> None:
        known = {d.get("ip"): d for d in self.core.devices.list()}
        self.tbl_scan.setRowCount(len(found))
        for r, f in enumerate(found):
            cb = check_item(False)
            if f["ip"] in known:
                cb.setFlags(Qt.ItemIsEnabled)
                cb.setCheckState(Qt.Unchecked)
            self.tbl_scan.setItem(r, 0, cb)
            self.tbl_scan.setItem(r, 1, item(f["ip"]))
            self.tbl_scan.setItem(r, 2, item(f.get("hostname") or "-"))
            self.tbl_scan.setItem(r, 3, item((known.get(f["ip"]) or {}).get("note") or ""))
            ports = ", ".join(str(p) for p in (f.get("ports") or [])) or (
                "仅 ARP" if f.get("via") == "arp" else "-")
            self.tbl_scan.setItem(r, 4, color_item(ports, C_TEXT3))
            if f["ip"] in known:
                tag = color_item("已加入", C_TEXT2)
            elif f.get("via") == "arp":
                tag = color_item("待确认", C_WARN)
            else:
                tag = color_item("可加入", C_OK)
            self.tbl_scan.setItem(r, 5, tag)

    def _refresh_scan_notes(self) -> None:
        """同步已登记备注，不重建扫描结果或改变其勾选状态。"""
        notes = {d.get("ip"): d.get("note") or "" for d in self.core.devices.list()}
        for r in range(self.tbl_scan.rowCount()):
            ip = self.tbl_scan.item(r, 1)
            if ip is not None:
                self.tbl_scan.setItem(r, 3, item(notes.get(ip.text(), "")))

    def _select_all_scan(self) -> None:
        for r in range(self.tbl_scan.rowCount()):
            it = self.tbl_scan.item(r, 0)
            if it and (it.flags() & Qt.ItemIsEnabled):
                it.setCheckState(Qt.Checked)

    def import_scan(self) -> None:
        picks = []
        for r in range(self.tbl_scan.rowCount()):
            it = self.tbl_scan.item(r, 0)
            if it and it.checkState() == Qt.Checked:
                ip = self.tbl_scan.item(r, 1).text()
                host = self.tbl_scan.item(r, 2).text()
                picks.append({"ip": ip, "name": ip if host in ("", "-") else host})
        if not picks:
            self._notify("先勾选要加入的设备", "warn")
            return
        r = self.core.devices.bulk_add(picks)
        self.reload()
        self._notify("已加入 %d 台设备%s" % (
            len(r["added"]), "，跳过 %d 台（已存在）" % len(r["skipped"]) if r["skipped"] else ""),
            "ok")

    # ---------------- 设备操作 ----------------
    def refresh_online(self) -> None:
        if not self.core.devices.list():
            self._notify("设备清单还是空的", "warn")
            return
        self.btn_online.setEnabled(False)
        self.btn_online.setText("检测中…")
        timeout = float(self.core.cfg.get("scan_tcp_timeout") or 0.35)

        def ok(devs):
            self.btn_online.setEnabled(True)
            self.btn_online.setText("刷新在线状态")
            self.reload()
            on = sum(1 for d in devs if d.get("online"))
            self.lb_dev.setText("%d 台设备 · 在线 %d" % (len(devs), on))
            self._notify("在线 %d / %d 台" % (on, len(devs)), "ok")

        def fail(msg):
            self.btn_online.setEnabled(True)
            self.btn_online.setText("刷新在线状态")
            self._notify("检测失败：%s" % msg, "err", 6000)

        self._run_bg(lambda: self.core.devices.refresh_online(timeout), ok, fail)

    def probe_device(self, dev_id: str) -> None:
        d = self.core.devices.get(dev_id)
        if not d or dev_id in self._probing:
            return
        self._probing.add(dev_id)
        r = self._row_of(dev_id)
        if r >= 0:
            self.tbl_dev.setItem(r, COL_STATE, color_item("测试中…", C_TEXT3))
        self.lb_dev.setText("正在测试 %s 的目标目录…（共享名或凭据不对时可能要等十几秒）" % d["ip"])
        self._notify("正在测试 %s 的目标目录…" % d["ip"], "info", 2500)

        def ok(res):
            self._probe[dev_id] = {
                "ok": bool(res.get("writable")),
                "msg": ("%s（%d ms）" % (res.get("unc"), res.get("elapsed_ms") or 0))
                if res.get("writable") else
                ("%s 不可写：%s" % (res.get("unc"), res.get("error") or "未知原因")),
            }
            self._probe_row(dev_id)
            pr = self._probe.get(dev_id) or {}
            self._notify(pr.get("msg") or "", "ok" if pr.get("ok") else "err", 7000)

        def fail(msg):
            self._probe[dev_id] = {"ok": False, "msg": "测试失败：%s" % msg}
            self._probe_row(dev_id)
            self._notify(self._probe[dev_id]["msg"], "err", 6000)

        def done(_=None):
            self._probing.discard(dev_id)

        w = Worker(lambda: self.core.probe_device(d))
        w.done.connect(ok)
        w.done.connect(done)
        w.failed.connect(fail)
        w.failed.connect(done)
        self._workers.append(w)
        w.start()

    def _probe_row(self, dev_id: str) -> None:
        d = self.core.devices.get(dev_id)
        r = self._row_of(dev_id)
        if d and r >= 0:
            self._set_state_cell(r, d)
        pr = self._probe.get(dev_id) or {}
        self.lb_dev.setText(pr.get("msg") or "")

    def browse_device(self, dev_id: str) -> None:
        self._open_remote(dev_id, purpose="device")

    def browse_selected(self) -> None:
        dev_id = ""
        for r in range(self.tbl_dev.rowCount()):
            cb = self.tbl_dev.item(r, COL_PICK)
            if cb and cb.checkState() == Qt.Checked:
                ip_it = self.tbl_dev.item(r, COL_IP)
                if ip_it:
                    dev_id = ip_it.data(Qt.UserRole)
                    break
        self._open_remote(dev_id, purpose="device")

    def _open_remote(self, dev_id: str, purpose: str) -> None:
        if not self.core.devices.list():
            self._notify("设备清单为空，先扫描或手动添加一台", "warn")
            return
        dlg = RemoteBrowseDialog(self.core, self, device_id=dev_id, purpose=purpose)
        if dlg.exec() != RemoteBrowseDialog.Accepted or not dlg.target:
            return
        if dlg.mode == "dev":
            target_id = dlg.selected_device_id or dev_id
            dev = self._apply_remote_pick(target_id, dlg.target, dlg.share)
            self.reload()
            self._notify(self._pick_summary(dev, dlg.share), "ok", 7000)

    @staticmethod
    def _pick_summary(dev: dict, share: str) -> str:
        if not dev:
            return ""
        target = dev.get("target_root") or ""
        share = share or dev.get("smb_share") or ""
        kind = "盘符共享" if is_admin_share(share) else "普通共享"
        return ("目标目录：%s%s\n共享：%s（%s）\n写入：%s" % (
            target or "（共享根）",
            "" if is_admin_share(share) else "（共享内路径）",
            share or "-", kind,
            write_preview(dev.get("ip") or "", share, target)))

    def _apply_remote_pick(self, dev_id: str, target: str, share: str) -> dict:
        """把浏览结果写回设备：目标目录 + 共享名一起写，否则下发仍会走默认盘符共享。"""
        d = self.core.devices.get(dev_id)
        if not d:
            return {}
        patch = {"id": dev_id, "ip": d["ip"], "target_root": target}
        if share:
            # 盘符共享留空，让程序按目标目录的盘符自动推导（D:\... → D$）
            patch["smb_share"] = "" if is_admin_share(share) else share
        return self.core.devices.upsert(patch)

    def _on_dev_changed(self, it: QTableWidgetItem) -> None:
        if self._loading:
            return
        r, c = it.row(), it.column()
        ip_item = self.tbl_dev.item(r, COL_IP)
        if not ip_item:
            return
        dev_id = ip_item.data(Qt.UserRole)
        if not dev_id:
            return
        field = {COL_EN: "enabled", COL_NAME: "name", COL_IP: "ip",
                 COL_NOTE: "note", COL_GROUP: "group", COL_TARGET: "target_root",
                 COL_SHARE: "smb_share"}.get(c)
        if not field:
            return
        value = it.checkState() == Qt.Checked if c == COL_EN else it.text().strip()
        patch = {"id": dev_id, "ip": ip_item.text().strip()}
        patch[field] = value
        try:
            d = self.core.devices.upsert(patch)
        except Exception as e:
            if c == COL_NOTE:
                with QSignalBlocker(self.tbl_dev):
                    it.setText((self.core.devices.get(dev_id) or {}).get("note") or "")
            QMessageBox.warning(self, "保存失败", str(e))
            return
        if c == COL_NOTE:
            with QSignalBlocker(self.tbl_dev):
                it.setText(d.get("note") or "")
        if c in (COL_IP, COL_NOTE):
            self._refresh_scan_notes()
        # IP / 名称变了会影响执行页显示，刷新一下统计；这里不整表重绘，避免打断输入
        if c in (COL_IP, COL_NAME):
            ip_item.setData(Qt.UserRole, d["id"])
            self._refresh_stat()
        label = {COL_EN: "启用状态", COL_NAME: "名称", COL_IP: "IP",
                 COL_NOTE: "备注名", COL_GROUP: "分组", COL_TARGET: "目标目录",
                 COL_SHARE: "SMB 共享"}.get(c, "修改")
        self._set_status("已保存 %s 的%s" % (d.get("name") or d["ip"], label))

    def delete_device(self, dev_id: str) -> None:
        d = self.core.devices.get(dev_id)
        if not d:
            return
        if QMessageBox.question(self, "确认", "从清单中删除 %s ？" % (d.get("name") or d["ip"])) \
                != QMessageBox.Yes:
            return
        self.core.devices.delete(dev_id)
        self._probe.pop(dev_id, None)
        self.reload()

    def _check_all(self, on: bool) -> None:
        self._loading = True
        for r in range(self.tbl_dev.rowCount()):
            cb = self.tbl_dev.item(r, COL_PICK)
            if cb:
                cb.setCheckState(Qt.Checked if on else Qt.Unchecked)
        self._loading = False

    def apply_bulk(self) -> None:
        target = self.ed_bulk.text().strip()
        if not target:
            self._notify("先填目标目录", "warn")
            return
        share = norm_share(self.ed_bulk_share.text())
        n = 0
        for r in range(self.tbl_dev.rowCount()):
            cb = self.tbl_dev.item(r, COL_PICK)
            if cb and cb.checkState() == Qt.Checked:
                dev_id = self.tbl_dev.item(r, COL_IP).data(Qt.UserRole)
                patch = self._bulk_patch(dev_id, target, share)
                if patch:
                    self.core.devices.upsert(patch)
                    n += 1
        if not n:
            self._notify("先在表格第一列勾选设备", "warn")
            return
        self.reload()
        extra = ("，共享名 %s" % share) if share else "（共享名未改动）"
        self._notify("已更新 %d 台设备的目标目录%s" % (n, extra), "ok")

    def _bulk_patch(self, dev_id: str, target: str, share: str) -> dict:
        d = self.core.devices.get(dev_id)
        if not d:
            return {}
        patch = {"id": dev_id, "ip": d["ip"], "target_root": target}
        if share:
            # 盘符共享留空，按目标目录盘符自动推导
            patch["smb_share"] = "" if is_admin_share(share) else share
        return patch

    def edit_device(self, dev_id: str) -> None:
        device = self.core.devices.get(dev_id)
        if not device:
            return
        dlg = DeviceDialog(self, device=device)
        if dlg.exec() != DeviceDialog.Accepted:
            return
        try:
            self.core.devices.upsert({**dlg.values(), "id": dev_id})
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))
            return
        self.reload()

    def add_manual(self) -> None:
        dlg = DeviceDialog(self, default_target=self.ed_bulk.text().strip())
        if dlg.exec() != DeviceDialog.Accepted:
            return
        data = dlg.values()
        if any(d["ip"] == data["ip"] for d in self.core.devices.list()):
            QMessageBox.warning(self, "设备已存在", "请用设备所在行的「编辑」修改它。")
            return
        try:
            self.core.devices.upsert(data)
        except Exception as e:
            QMessageBox.critical(self, "添加失败", str(e))
            return
        self.reload()
