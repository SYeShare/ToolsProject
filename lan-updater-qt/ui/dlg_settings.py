"""设置窗口。

Web 版右上角「设置」里能改端口、并发、默认目标目录、默认共享、扫描并发、
复制后校验、SMB 凭据；Qt 版原来一个都没有，只有执行页临时填的用户名密码，
连默认目标目录都改不了。这里补齐，落盘到同一个 data\\config.json。
"""
from __future__ import annotations

import os
import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from .common import C_ERR, C_OK, C_TEXT3


def _split_rules(text: str) -> list:
    return [p for p in re.split(r"[,;\s]+", text or "") if p]


class SettingsDialog(QDialog):
    saved = Signal()          # 保存成功后通知各页面刷新（排除规则、服务地址等）
    def __init__(self, core, parent=None):
        super().__init__(parent)
        self.core = core
        self.cfg = core.cfg
        self.setWindowTitle("设置")
        self.setMinimumWidth(600)
        self.resize(620, 700)
        self._build()
        self._load()

    # ---------------- UI ----------------
    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 12)
        v.setSpacing(10)

        body = QWidget()
        bv = QVBoxLayout(body)
        bv.setContentsMargins(0, 0, 6, 0)
        bv.setSpacing(10)

        # 传输
        g1 = QGroupBox("传输")
        f1 = QFormLayout(g1)
        f1.setSpacing(8)
        self.cb_conc = QComboBox()
        for n in (1, 2, 4, 6, 8, 12, 16):
            self.cb_conc.addItem(str(n), n)
        self.cb_conc.setToolTip("同时传输的文件数。网速好可以调到 8，跨交换机慢链路调到 2。")
        self.cb_conc.setFixedWidth(120)
        self.ck_verify = QCheckBox("复制后回读校验哈希（更稳，稍慢）")
        f1.addRow("并发数", self.cb_conc)
        f1.addRow("", self.ck_verify)
        bv.addWidget(g1)

        # 目录与共享
        g2 = QGroupBox("目录与共享")
        f2 = QFormLayout(g2)
        f2.setSpacing(8)
        self.ed_target = QLineEdit()
        self.ed_target.setPlaceholderText("D:\\App")
        self.ed_share = QLineEdit()
        self.ed_share.setPlaceholderText("C$（留空按盘符自动用 X$）")
        f2.addRow("默认目标目录", self.ed_target)
        f2.addRow("默认共享名", self.ed_share)
        bv.addWidget(g2)

        # 凭据
        g3 = QGroupBox("SMB 凭据")
        f3 = QFormLayout(g3)
        f3.setSpacing(8)
        self.ed_user = QLineEdit()
        self.ed_user.setPlaceholderText("留空 = 用本机当前 Windows 账号")
        self.ed_user.setToolTip(
            "用户名可留空：留空就用本机当前 Windows 账号连目标机。\n"
            "填过并保存后会记在 data\\config.json 里，下次打开自动带出，相当于默认值。")
        self.ed_pwd = QLineEdit()
        self.ed_pwd.setToolTip("清空后保存即使用空密码。")
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.ed_pwd, 1)
        b = QPushButton("清除已保存凭据")
        b.setObjectName("Small")
        b.clicked.connect(self._clear_cred)
        row.addWidget(b)
        f3.addRow("用户名", self.ed_user)
        f3.addRow("密码", row)
        hint = QLabel("设备选择继承时使用这组默认凭据。用户名留空时使用本机当前 Windows 账号。"
                      "填写用户名且密码为空时，以空密码连接。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:%s; font-size:12px;" % C_TEXT3)
        f3.addRow("", hint)
        bv.addWidget(g3)

        # 扫描
        g4 = QGroupBox("扫描")
        f4 = QFormLayout(g4)
        f4.setSpacing(8)
        self.cb_workers = QComboBox()
        for n in (16, 32, 48, 64, 96, 128):
            self.cb_workers.addItem(str(n), n)
        self.cb_workers.setFixedWidth(120)
        self.cb_timeout = QComboBox()
        for t in (0.2, 0.3, 0.35, 0.5, 0.8, 1.0):
            self.cb_timeout.addItem("%.2f 秒" % t, t)
        self.cb_timeout.setFixedWidth(120)
        f4.addRow("扫描并发", self.cb_workers)
        f4.addRow("端口探测超时", self.cb_timeout)
        bv.addWidget(g4)

        # 清单
        g5 = QGroupBox("文件清单")
        f5 = QFormLayout(g5)
        f5.setSpacing(8)
        self.ed_exclude = QLineEdit()
        self.ed_exclude.setPlaceholderText("__pycache__, *.pyc, *.log, .git")
        f5.addRow("排除规则", self.ed_exclude)
        hint5 = QLabel("逗号分隔；对文件名和相对路径做通配符匹配，写目录名会排除整个目录。")
        hint5.setWordWrap(True)
        hint5.setStyleSheet("color:%s; font-size:12px;" % C_TEXT3)
        f5.addRow("", hint5)
        bv.addWidget(g5)

        # HTTP 服务
        g6 = QGroupBox("HTTP 拉取服务")
        f6 = QFormLayout(g6)
        f6.setSpacing(8)
        self.ed_port = QLineEdit()
        self.ed_port.setValidator(QIntValidator(1024, 65535, self))
        self.ed_port.setFixedWidth(110)
        prow = QHBoxLayout()
        prow.setSpacing(8)
        prow.addWidget(self.ed_port)
        self.lb_http = QLabel("")
        self.lb_http.setWordWrap(True)
        prow.addWidget(self.lb_http, 1)
        self.btn_http = QPushButton("启动")
        self.btn_http.setObjectName("Small")
        self.btn_http.clicked.connect(self._toggle_http)
        prow.addWidget(self.btn_http)
        f6.addRow("监听端口", prow)
        hint6 = QLabel("只有 HTTP 拉取通道需要；设备端 pull.ps1 从这个地址取清单和文件。"
                       "平时可以不开，点「开始下发」时会自动启动。")
        hint6.setWordWrap(True)
        hint6.setStyleSheet("color:%s; font-size:12px;" % C_TEXT3)
        f6.addRow("", hint6)
        bv.addWidget(g6)

        # 数据目录
        g7 = QGroupBox("数据")
        f7 = QFormLayout(g7)
        f7.setSpacing(8)
        self.ed_data = QLineEdit(str(self.core.data_dir))
        self.ed_data.setReadOnly(True)
        drow = QHBoxLayout()
        drow.setSpacing(6)
        drow.addWidget(self.ed_data, 1)
        b2 = QPushButton("打开")
        b2.setObjectName("Small")
        b2.clicked.connect(self._open_data)
        drow.addWidget(b2)
        f7.addRow("数据目录", drow)
        self.ed_preset = QLineEdit(str(self.core.cfg.preset_path()))
        self.ed_preset.setReadOnly(True)
        prow = QHBoxLayout()
        prow.setSpacing(6)
        prow.addWidget(self.ed_preset, 1)
        b3 = QPushButton("导出预设…")
        b3.setObjectName("Small")
        b3.setToolTip("把当前配置写成 preset.json；没有 data\\config.json 的机器（新拷过去的）首次运行就用它")
        b3.clicked.connect(self._export_preset)
        prow.addWidget(b3)
        f7.addRow("预设文件", prow)
        self.lb_preset = QLabel("")
        self.lb_preset.setWordWrap(True)
        self.lb_preset.setStyleSheet("color:%s; font-size:12px;" % C_TEXT3)
        f7.addRow("", self.lb_preset)
        self.lb_ver = QLabel("")
        self.lb_ver.setWordWrap(True)
        self.lb_ver.setStyleSheet("color:%s; font-size:12px;" % C_TEXT3)
        f7.addRow("版本", self.lb_ver)
        bv.addWidget(g7)

        scroll = QScrollArea()
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        v.addWidget(scroll, 1)

        foot = QHBoxLayout()
        foot.addStretch(1)
        b_cancel = QPushButton("取消")
        b_cancel.clicked.connect(self.reject)
        foot.addWidget(b_cancel)
        b_ok = QPushButton("保存")
        b_ok.setObjectName("Primary")
        b_ok.clicked.connect(self._save)
        foot.addWidget(b_ok)
        v.addLayout(foot)

    # ---------------- 数据 ----------------
    @staticmethod
    def _select(combo: QComboBox, value) -> None:
        i = combo.findData(value)
        if i < 0:
            # 配置里是自定义值时临时补一项，别悄悄改成别的数字
            combo.addItem(str(value), value)
            i = combo.count() - 1
        combo.setCurrentIndex(i)

    def _load(self) -> None:
        cfg = self.cfg
        self._select(self.cb_conc, int(cfg.get("concurrency") or 4))
        self.ck_verify.setChecked(bool(cfg.get("verify_after_copy")))
        self.ed_target.setText(str(cfg.get("default_target") or ""))
        self.ed_share.setText(str(cfg.get("smb_share") or ""))
        user, password = cfg.smb_defaults()
        self.ed_user.setText(user)
        self.ed_pwd.setText(password)
        self._select(self.cb_workers, int(cfg.get("scan_workers") or 96))
        self._select(self.cb_timeout, round(float(cfg.get("scan_tcp_timeout") or 0.35), 2))
        self.ed_exclude.setText(", ".join(cfg.get("exclude") or []))
        self.ed_exclude.setCursorPosition(0)
        self.ed_exclude.setToolTip(self.ed_exclude.text())
        self.ed_port.setText(str(int(cfg.get("port") or 8787)))
        self.lb_ver.setText(self.core.version_tip())
        self._refresh_preset()
        self._refresh_http()

    def _refresh_http(self) -> None:
        http = self.core.http
        if http.running:
            self.lb_http.setText("已启动 · %s" % http.url)
            self.lb_http.setStyleSheet("color:%s;" % C_OK)
            self.btn_http.setText("停止")
        else:
            self.lb_http.setText("未启动")
            self.lb_http.setStyleSheet("color:%s;" % C_ERR)
            self.btn_http.setText("启动")

    def _toggle_http(self) -> None:
        http = self.core.http
        try:
            if http.running:
                http.stop()
            else:
                port = int(self.ed_port.text() or 8787)
                got = http.ensure(port)
                if got != port:
                    QMessageBox.information(
                        self, "端口被占用",
                        "配置的 %d 端口已被占用，本次改用 %d。" % (port, got))
        except Exception as e:
            QMessageBox.critical(self, "HTTP 服务操作失败", str(e))
        self._refresh_http()

    def _clear_cred(self) -> None:
        if QMessageBox.question(self, "确认", "清除已保存的 SMB 用户名和密码？") != QMessageBox.Yes:
            return
        try:
            self.cfg.reset("smb_user", "smb_password")
        except OSError as e:
            QMessageBox.warning(self, "清除失败", str(e))
            return
        self.ed_user.setText("")
        self.ed_pwd.setText("")
        self.saved.emit()
        QMessageBox.information(self, "已清除", "下次下发将使用本机当前 Windows 账号连接。")

    def _open_data(self) -> None:
        p = self.core.data_dir
        try:
            os.startfile(str(p))            # noqa: S606 - 打开数据目录是预期行为
        except Exception as e:
            QMessageBox.warning(self, "打不开", str(e))

    # ---------------- 预设 ----------------
    def _refresh_preset(self) -> None:
        cfg = self.core.cfg
        p = cfg.preset_path()
        if cfg.preset_applied:
            self.lb_preset.setText("本次启动已按它初始化（当时还没有 data\\config.json）")
        elif p.exists():
            self.lb_preset.setText(
                "文件已存在，但只在还没有 data\\config.json 的机器上生效；本机已有配置，不会被覆盖")
        else:
            self.lb_preset.setText(
                "还没有预设文件。导出一份放到 exe 旁，新机器首次运行就带上这些默认值")
        self.ed_preset.setText(str(p))
        self.ed_preset.setCursorPosition(0)

    def _export_preset(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("导出预设")
        box.setText("把当前配置写成预设文件？")
        box.setInformativeText(
            "预设是明文 JSON，建议只放在给现场用的离线包里。\n"
            "只在目标机器还没有 data\\config.json（首次运行）时生效，不会覆盖已有配置。\n\n"
            "设备凭据不随预设导出。要不要带上已保存的全局 SMB 密码？")
        b_yes = box.addButton("含密码导出", QMessageBox.YesRole)
        b_no = box.addButton("不含密码", QMessageBox.NoRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(b_no)
        box.exec()
        clicked = box.clickedButton()
        if clicked not in (b_yes, b_no):
            return
        try:
            path = self.core.cfg.export_preset(include_password=(clicked is b_yes))
        except Exception as e:
            QMessageBox.critical(self, "导出失败", str(e))
            return
        self._refresh_preset()
        QMessageBox.information(
            self, "已导出",
            "已写入：\n%s\n\n放在 exe 旁边即可（或用环境变量 LANUPD_PRESET 指到别处），"
            "新机器首次运行会带上这些默认值。" % path)

    # ---------------- 保存 ----------------
    def _save(self) -> None:
        old_port = int(self.cfg.get("port") or 8787)
        new_port = int(self.ed_port.text() or 0)
        if not (1024 <= new_port <= 65535):
            QMessageBox.warning(self, "端口不合法", "监听端口应在 1024-65535 之间。")
            return
        if new_port != old_port and any(j["channel"] == "http" for j in self.core.jobs.active_jobs()):
            QMessageBox.warning(self, "任务执行中", "请等待 HTTP 任务结束后再修改监听端口。")
            return
        patch = {
            "concurrency": self.cb_conc.currentData(),
            "verify_after_copy": self.ck_verify.isChecked(),
            "default_target": self.ed_target.text().strip(),
            "smb_share": self.ed_share.text().strip(),
            "smb_user": self.ed_user.text().strip(),
            "scan_workers": self.cb_workers.currentData(),
            "scan_tcp_timeout": self.cb_timeout.currentData(),
            "exclude": _split_rules(self.ed_exclude.text()),
            "port": new_port,
        }
        patch["smb_password"] = self.ed_pwd.text()
        try:
            self.cfg.update(patch)
        except Exception as e:
            QMessageBox.critical(self, "保存失败", str(e))
            return

        # 端口改了且服务在跑，按新端口重启；失败只提示，不挡住保存
        if new_port != old_port and self.core.http.running:
            try:
                self.core.http.stop()
                self.core.http.ensure(new_port)
            except Exception as e:
                QMessageBox.warning(self, "HTTP 服务重启失败",
                                    "%s\n\n端口改好了，但服务没起来，检查端口占用后可在"
                                    "本窗口重新点启动。" % e)
        self._refresh_http()
        self.saved.emit()
        self.accept()
