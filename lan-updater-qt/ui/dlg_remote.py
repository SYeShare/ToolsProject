"""浏览目标机目录（走 SMB，看 \\\\IP\\共享\\目录 的真实内容）。

共享列表原来只按中心机盘符推 `C$` / `D$`，普通共享（如 `DeployShare`）根本
选不到。现在三条路都通：

1. 「发现共享」——`net view \\\\IP` 问目标机要真实共享列表（异步，不卡界面）
2. 共享名可以直接敲（下拉框可编辑），失败了也不影响手填
3. 路径栏能粘完整的 UNC（`\\\\IP\\DeployShare\\子目录`），自动切共享切路径

选中后的路径语义也修正了：
- 盘符共享 `D$` → 目标目录 `D:\\子目录`
- 普通共享 `DeployShare` → 目标目录是「共享内路径」（如 `子目录`），
  写盘时是 `\\\\IP\\DeployShare\\子目录\\文件`，不会因为盘符前缀多套一层
"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPushButton, QTableWidget, QVBoxLayout,
)

from .common import C_ERR, C_TEXT2, C_TEXT3, Worker, color_item, human_size, item, label


def guess_start(dev: dict, share: str) -> str:
    """设备目标目录落在当前盘符里时，直接从那个目录开始浏览。"""
    target = str((dev or {}).get("target_root") or "").strip()
    m = re.match(r"^([A-Za-z]):[\\/]*(.*)$", target)
    if m and re.match(r"^[A-Za-z]\$$", share or "") and m.group(1).upper() == share[0].upper():
        return m.group(2).replace("\\", "/")
    return ""


def norm_share(text: str) -> str:
    """把用户输入/粘贴的内容归一成共享名。

    接受 `DeployShare`、`\\\\192.168.0.217\\DeployShare`、`DeployShare\\子目录`。
    """
    s = (text or "").strip().replace("/", "\\")
    m = re.match(r"^\\\\+([^\\]+)\\+([^\\]+)", s)
    if m:
        return m.group(2).strip("\\")
    return s.strip("\\").split("\\")[0].strip()


def is_admin_share(share: str) -> bool:
    return bool(re.match(r"^[A-Za-z]\$$", share or ""))


def write_preview(ip: str, share: str, target: str) -> str:
    """按 jobs.build_unc 的规则算出「文件最终写到哪」，用于确认提示。

    盘符共享：目标 `D:\\App` → `\\\\IP\\D$\\App\\<文件名>`
    普通共享：目标 `App`（共享内路径）→ `\\\\IP\\DeployShare\\App\\<文件名>`
    """
    share = norm_share(share)
    target = (target or "").strip()
    if is_admin_share(share):
        inner = target[2:] if re.match(r"^[A-Za-z]:", target) else target
    else:
        inner = target
    inner = inner.strip("\\").replace("/", "\\")
    base = "\\\\%s\\%s" % (ip, share)
    return "%s\\%s\\<文件名>" % (base, inner) if inner else "%s\\<文件名>" % base


class RemoteBrowseDialog(QDialog):
    def __init__(self, core, parent=None, device_id: str = "", purpose: str = "both",
                 smb_defaults: tuple[str, str] | None = None):
        super().__init__(parent)
        self.core = core
        self.smb_defaults = smb_defaults
        self.purpose = purpose            # device / run / both
        self.target = ""                  # 用户选定的目标目录
        self.share = ""                   # 对应的共享名（回写给设备）
        self.mode = ""                    # 点了哪个按钮
        self.selected_device_id = ""      # 最终选定的设备（可能中途切过）
        self._workers = []
        self._state = {"device_id": "", "share": "", "path": "", "data": None}
        self._loading = False
        self._fallback = False
        self._dir_worker = None

        self.setWindowTitle("浏览目标机目录")
        self.resize(860, 580)
        self._build()
        self._fill_devices(device_id)
        self._reload_shares()

    # ---------------- UI ----------------
    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 12)
        v.setSpacing(9)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.cb_dev = QComboBox()
        self.cb_dev.setMinimumWidth(190)
        self.cb_dev.currentIndexChanged.connect(self._on_dev_changed)

        self.cb_share = QComboBox()
        self.cb_share.setMinimumWidth(150)
        self.cb_share.setEditable(True)                 # 直接敲共享名
        self.cb_share.setInsertPolicy(QComboBox.NoInsert)
        self.cb_share.lineEdit().setPlaceholderText("共享名，如 DeployShare")
        self.cb_share.activated.connect(self._on_share_activated)
        self.cb_share.lineEdit().returnPressed.connect(self._on_share_typed)
        self.cb_share.lineEdit().editingFinished.connect(self._on_share_typed)

        self.btn_discover = QPushButton("发现共享")
        self.btn_discover.setObjectName("Small")
        self.btn_discover.setToolTip("在目标机上执行 net view，列出所有共享（含 DeployShare 这类普通共享）")
        self.btn_discover.clicked.connect(self._discover)

        self.btn_up = QPushButton("↑ 上级")
        self.btn_up.setObjectName("Small")
        self.btn_up.clicked.connect(self._go_up)
        self.btn_reload = QPushButton("刷新")
        self.btn_reload.setObjectName("Small")
        self.btn_reload.clicked.connect(self._reload_dir)

        bar.addWidget(QLabel("设备"))
        bar.addWidget(self.cb_dev)
        bar.addWidget(QLabel("共享"))
        bar.addWidget(self.cb_share)
        bar.addWidget(self.btn_discover)
        bar.addWidget(self.btn_up)
        bar.addWidget(self.btn_reload)
        v.addLayout(bar)

        self.ed_path = QLineEdit()
        self.ed_path.setStyleSheet("font-family:Consolas;")
        self.ed_path.setToolTip("可直接粘 UNC 路径，如 \\\\192.168.0.217\\DeployShare\\App，回车跳转")
        self.ed_path.returnPressed.connect(self._goto_path)
        v.addWidget(self.ed_path)

        self.lb_preview = label("", "dim")
        v.addWidget(self.lb_preview)

        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["名称", "类型", "大小", "修改时间"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for i, w in ((1, 70), (2, 90), (3, 130)):
            self.tbl.setColumnWidth(i, w)
            hh.setSectionResizeMode(i, QHeaderView.Fixed)
        self.tbl.cellDoubleClicked.connect(self._enter_row)
        v.addWidget(self.tbl, 1)

        self.lb_info = label("", "dim")
        self.lb_info.setWordWrap(True)
        v.addWidget(self.lb_info)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.lb_hint = label("", "dim")
        self.lb_hint.setWordWrap(True)
        foot.addWidget(self.lb_hint, 1)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)
        foot.addWidget(self.btn_cancel)
        self.btn_run = QPushButton("用作本次下发目标")
        self.btn_run.clicked.connect(lambda: self._pick("run"))
        foot.addWidget(self.btn_run)
        self.btn_dev = QPushButton("设为该设备目标目录")
        self.btn_dev.setObjectName("Primary")
        self.btn_dev.clicked.connect(lambda: self._pick("dev"))
        foot.addWidget(self.btn_dev)
        v.addLayout(foot)

        if self.purpose == "device":
            self.btn_run.setVisible(False)
            self.lb_hint.setText("选好目录后写回设备清单（共享名一起写），下次下发默认用它。")
        elif self.purpose == "run":
            self.btn_dev.setVisible(False)
            self.lb_hint.setText("选好目录后填到执行页的「目标目录覆盖」，共享名同时写回这台设备。")
        else:
            self.lb_hint.setText("选好目录后可以写回设备清单，也可以只用于本次下发。")

    # ---------------- 设备/共享 ----------------
    def _devices(self) -> list:
        return self.core.devices.list()

    def _fill_devices(self, device_id: str) -> None:
        devs = self._devices()
        self.cb_dev.blockSignals(True)
        self.cb_dev.clear()
        for d in devs:
            self.cb_dev.addItem("%s · %s" % (d.get("name") or d["ip"], d["ip"]), d["id"])
        if not devs:
            self.cb_dev.blockSignals(False)
            self.lb_info.setText("设备清单为空，先在第 1 步扫描或手动添加设备")
            self._set_enabled(False)
            return
        idx = max(0, self.cb_dev.findData(device_id)) if device_id else 0
        self.cb_dev.setCurrentIndex(idx)
        self.cb_dev.blockSignals(False)

    def _set_enabled(self, on: bool) -> None:
        for w in (self.cb_dev, self.cb_share, self.btn_discover, self.btn_up,
                  self.btn_reload, self.btn_run, self.btn_dev):
            w.setEnabled(on)

    def _dev(self) -> dict | None:
        did = self.cb_dev.currentData()
        return self.core.devices.get(did) if did else None

    def _current_share(self) -> str:
        return norm_share(self.cb_share.currentText())

    def _set_share_text(self, name: str) -> None:
        if not name:
            return
        i = self.cb_share.findData(name)
        if i < 0:
            i = self.cb_share.findText(name, Qt.MatchFixedString)
        self.cb_share.blockSignals(True)
        if i < 0:
            self.cb_share.addItem(name, name)
            i = self.cb_share.count() - 1
        self.cb_share.setCurrentIndex(i)
        self.cb_share.setEditText(name)
        self.cb_share.blockSignals(False)

    def _reload_shares(self) -> None:
        dev = self._dev()
        if not dev:
            return
        self._state["device_id"] = dev["id"]
        try:
            r = self.core.remote_shares(dev["id"])
        except Exception as e:
            self.cb_share.clear()
            self.lb_info.setText("读取共享列表失败：%s" % e)
            return
        shares = list(r.get("shares") or [])
        # 设备上配置的共享名（可能是个普通共享）也放进来，哪怕盘符推导不出来
        cur = norm_share(dev.get("smb_share") or "")
        if cur and all((s.get("name") or "").lower() != cur.lower() for s in shares):
            shares.append({"name": cur, "label": "%s（设备配置）" % cur})
        if not shares:
            shares = [{"name": "C$", "label": "C 盘"}]

        self.cb_share.blockSignals(True)
        self.cb_share.clear()
        for s in shares:
            self.cb_share.addItem(s.get("label") or s.get("name"), s.get("name"))
        self.cb_share.blockSignals(False)

        default = norm_share(r.get("default") or "") or (shares[0].get("name") if shares else "C$")
        self._set_share_text(default)
        self._load_dir(default, guess_start(dev, default))

    def _on_dev_changed(self, _idx: int) -> None:
        self._reload_shares()

    def _on_share_activated(self, idx: int) -> None:
        dev = self._dev()
        share = norm_share(self.cb_share.itemData(idx) or self.cb_share.currentText())
        if dev and share:
            self._load_dir(share, guess_start(dev, share))

    def _on_share_typed(self) -> None:
        dev = self._dev()
        share = self._current_share()
        if not dev or not share or self._loading:
            return
        if share == self._state.get("share") and self._state.get("data"):
            return
        self._set_share_text(share)
        self._load_dir(share, guess_start(dev, share))

    def _discover(self) -> None:
        """问目标机要真实共享列表（后台跑 net view，最多等 8 秒）。"""
        dev = self._dev()
        if not dev:
            return
        self.btn_discover.setEnabled(False)
        self.btn_discover.setText("查找中…")

        def ok(r):
            self.btn_discover.setEnabled(True)
            self.btn_discover.setText("发现共享")
            cur = self._dev()
            if not cur or cur["id"] != dev["id"]:
                return                      # 等结果期间切了设备，丢弃这次结果
            names = [s.get("name") for s in (r.get("shares") or []) if s.get("name")]
            if not names:
                QMessageBox.warning(self, "没发现共享",
                                    (r.get("error") or "目标机没有返回共享列表") +
                                    "\n\n可以直接在「共享」框里手填共享名，例如 DeployShare。")
                return
            known = {(self.cb_share.itemData(i) or "").lower() for i in range(self.cb_share.count())}
            added = 0
            for n in names:
                if n.lower() not in known:
                    self.cb_share.addItem(n, n)
                    known.add(n.lower())
                    added += 1
            self.lb_info.setText("发现 %d 个共享（新增 %d）：%s" % (
                len(names), added, ", ".join(names)))
            self.lb_info.setStyleSheet("color:%s; font-size:12px;" % C_TEXT3)
            # 当前填的名字不在列表里就切到第一个发现项
            if self._current_share().lower() not in {n.lower() for n in names}:
                self._set_share_text(names[0])
                self._load_dir(names[0], guess_start(dev, names[0]))

        def fail(msg):
            self.btn_discover.setEnabled(True)
            self.btn_discover.setText("发现共享")
            QMessageBox.warning(self, "查找共享失败",
                                "%s\n\n可以直接在「共享」框里手填共享名，例如 DeployShare。" % msg)

        w = Worker(lambda: self.core.discover_shares(dev["id"], self.smb_defaults))
        w.done.connect(ok)
        w.failed.connect(fail)
        self._workers.append(w)
        w.start()

    # ---------------- 目录读取 ----------------
    def _load_dir(self, share: str, rel: str, fallback: bool = False) -> None:
        dev = self._dev()
        if not dev or not share:
            return
        self._loading = True
        self._fallback = fallback
        self._state.update({"device_id": dev["id"], "share": share, "path": rel or "", "data": None})
        self.tbl.setRowCount(0)
        self.ed_path.setText("\\\\%s\\%s%s" % (
            dev["ip"], share, ("\\" + rel.replace("/", "\\")) if rel else ""))
        self._update_preview()
        self.lb_info.setText("读取中…")
        self.lb_info.setStyleSheet("color:%s; font-size:12px;" % C_TEXT3)
        self.btn_up.setEnabled(False)
        self.btn_reload.setEnabled(False)
        did, sh, path = dev["id"], share, rel or ""

        w = Worker(lambda: self.core.remote_dir(did, sh, path, self.smb_defaults))
        self._dir_worker = w
        w.done.connect(self._on_dir)
        w.failed.connect(self._on_dir_err)
        self._workers.append(w)
        w.start()

    def _on_dir(self, r) -> None:
        if self.sender() is not self._dir_worker:
            return
        self._dir_worker = None
        self._loading = False
        self.btn_up.setEnabled(bool(self._state["path"]))
        self.btn_reload.setEnabled(True)
        self._state["data"] = r
        self._state["path"] = r.get("path") or ""
        self._render(r)

    def _on_dir_err(self, msg: str) -> None:
        if self.sender() is not self._dir_worker:
            return
        self._dir_worker = None
        self._loading = False
        # 猜的目标目录可能已经不存在：退回共享根，别让用户刚打开就看到报错
        if self._state["path"] and not self._fallback and msg.startswith("目录不存在"):
            self._load_dir(self._state["share"], "", fallback=True)
            return
        self.btn_reload.setEnabled(True)
        self.btn_up.setEnabled(bool(self._state["path"]))
        self._state["data"] = None
        self.tbl.setRowCount(0)
        self.lb_info.setText("打不开：%s（可在「共享」框里换一个共享名，或点「发现共享」）" % msg)
        self.lb_info.setStyleSheet("color:%s; font-size:12px;" % C_ERR)

    def _render(self, r: dict) -> None:
        self.lb_info.setStyleSheet("color:%s; font-size:12px;" % C_TEXT3)
        rows = []
        if r.get("path"):
            rows.append(("..", "__up__", None, ""))
        for d in r.get("dirs") or []:
            rows.append((d["name"], d["path"], None, ""))
        for f in r.get("files") or []:
            rows.append((f["name"], None, f.get("size"), f.get("mtime_str") or ""))

        self.tbl.setRowCount(len(rows))
        for i, (name, path, size, mtime) in enumerate(rows):
            if path == "__up__":
                it = color_item("↑  .. 上级目录", C_TEXT2)
                it.setData(Qt.UserRole, "__up__")
            elif path is not None:
                it = item("▣  " + name)
                it.setData(Qt.UserRole, path)
            else:
                it = item("·  " + name)
            self.tbl.setItem(i, 0, it)
            kind = "上级" if path == "__up__" else ("目录" if path is not None else "文件")
            self.tbl.setItem(i, 1, color_item(kind, C_TEXT3))
            self.tbl.setItem(i, 2, item(human_size(size) if size is not None else "",
                                        align=Qt.AlignRight | Qt.AlignVCenter))
            self.tbl.setItem(i, 3, color_item(mtime, C_TEXT3))

        total = len(r.get("dirs") or []) + len(r.get("files") or [])
        self.lb_info.setText("%d 个目录 · %d 个文件%s · %d ms · %s" % (
            len(r.get("dirs") or []), len(r.get("files") or []),
            "（已截断）" if r.get("truncated") else "",
            r.get("elapsed_ms") or 0, r.get("unc") or ""))
        if not total:
            self.lb_info.setText("空目录 · %s" % (r.get("unc") or ""))
        self._update_preview()

    def _update_preview(self) -> None:
        dev = self._dev()
        share = self._state.get("share") or ""
        rel = (self._state.get("path") or "").replace("/", "\\")
        if not dev or not share:
            self.lb_preview.setText("")
            return
        base = "\\\\%s\\%s" % (dev["ip"], share)
        if rel:
            base += "\\" + rel
        kind = "盘符共享" if is_admin_share(share) else "普通共享"
        self.lb_preview.setText("选定后写入：%s\\<文件名>　（%s）" % (base, kind))

    def _enter_row(self, row: int, _col: int) -> None:
        it = self.tbl.item(row, 0)
        if not it:
            return
        path = it.data(Qt.UserRole)
        if path is None:
            return
        if path == "__up__":
            self._go_up()
            return
        self._load_dir(self._state["share"], path)

    def _go_up(self) -> None:
        data = self._state.get("data")
        if not data:
            return
        self._load_dir(self._state["share"], data.get("parent") or "")

    def _reload_dir(self) -> None:
        self._load_dir(self._state["share"], self._state.get("path") or "")

    # ---------------- 路径栏 ----------------
    def _goto_path(self) -> None:
        """路径栏回车：支持完整 UNC、\\\\共享\\子目录、共享内相对路径。"""
        dev = self._dev()
        raw = self.ed_path.text().strip()
        if not dev or not raw:
            return
        s = raw.replace("/", "\\")
        share, rel = "", ""
        m = re.match(r"^\\\\+([^\\]+)\\+([^\\]+)(?:\\+(.*))?$", s)
        if m:
            host, share, rel = m.group(1), m.group(2), (m.group(3) or "")
            if host and host != dev["ip"]:
                QMessageBox.information(
                    self, "IP 不一致",
                    "路径里是 %s，当前设备是 %s。已按当前设备打开。" % (host, dev["ip"]))
        elif s.startswith("\\"):
            parts = s.strip("\\").split("\\")
            share, rel = parts[0], "\\".join(parts[1:])
        elif re.match(r"^[A-Za-z]:", s):
            QMessageBox.information(
                self, "不支持本地路径",
                "这里填目标机上的共享路径，例如 \\\\%s\\DeployShare\\App。" % dev["ip"])
            self._load_dir(self._state["share"], self._state.get("path") or "")
            return
        else:
            share = self._state.get("share") or self._current_share()
            rel = s
        share = norm_share(share)
        if not share:
            self.lb_info.setText("路径里没解析出共享名，直接填共享名或完整的 \\\\IP\\共享 路径")
            return
        self._set_share_text(share)
        self._load_dir(share, rel)

    # ---------------- 选定 ----------------
    def _pick(self, mode: str) -> None:
        data = self._state.get("data")
        if not data:
            self.lb_info.setText("当前目录不可用，先换一个共享或点刷新")
            return
        share = self._state["share"]
        rel = (self._state["path"] or "").replace("/", "\\")
        if is_admin_share(share):
            target = share[0].upper() + ":\\" + rel
            if not rel:
                target = share[0].upper() + ":\\"
        else:
            target = rel or "\\"
        if not rel:
            if QMessageBox.question(
                    self, "确认用共享根",
                    "当前选的是共享根：%s\n\n文件会直接写在这一层（不套子目录），继续？"
                    % self._state.get("data", {}).get("unc", "")) != QMessageBox.Yes:
                return
        self.target = target
        self.share = share
        self.mode = mode
        self.selected_device_id = self._state["device_id"]
        self.accept()
