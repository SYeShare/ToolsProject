"""添加 / 编辑设备对话框。

Web 版是弹窗表单（IP、名称、分组、SMB 共享、目标目录），Qt 版原来只用一个
输入框收 IP，分组和共享名根本没地方填，这里补齐成同一张表单。
"""
from __future__ import annotations

import ipaddress

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QMessageBox,
    QVBoxLayout,
)

from .common import C_TEXT3


class DeviceDialog(QDialog):
    def __init__(self, parent=None, device: dict | None = None, default_target: str = ""):
        super().__init__(parent)
        self.setWindowTitle("编辑设备" if device else "添加设备")
        self.setMinimumWidth(420)
        data = device or {}
        auth = data.get("smb_auth")
        auth = auth if isinstance(auth, dict) else {}

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 14)
        v.setSpacing(10)

        tip = QLabel("IP 必填；其余可以稍后在设备清单里改。")
        tip.setStyleSheet("color:%s; font-size:12px;" % C_TEXT3)
        v.addWidget(tip)

        form = QFormLayout()
        form.setSpacing(8)
        self.ed_ip = QLineEdit(data.get("ip") or "")
        self.ed_ip.setPlaceholderText("192.168.1.21")
        self.ed_name = QLineEdit(data.get("name") or "")
        self.ed_name.setPlaceholderText("1#工控机（留空用 IP）")
        self.ed_note = QLineEdit(data.get("note") or "")
        self.ed_note.setPlaceholderText("如 1号线-视觉工位（可留空）")
        self.ed_group = QLineEdit(data.get("group") or "")
        self.ed_group.setPlaceholderText("产线A（可留空）")
        self.ed_share = QLineEdit(data.get("smb_share") or "")
        self.ed_share.setPlaceholderText("留空自动用 D$")
        self.ed_share.setToolTip("目标机没有盘符管理共享时，填普通共享名，如 Deploy")
        self.ed_target = QLineEdit(data.get("target_root") or default_target)
        self.ed_target.setPlaceholderText("D:\\EbsVisionFlowMaster")
        form.addRow("IP 地址", self.ed_ip)
        form.addRow("名称", self.ed_name)
        form.addRow("备注名", self.ed_note)
        form.addRow("分组", self.ed_group)
        form.addRow("SMB 共享", self.ed_share)
        form.addRow("目标目录", self.ed_target)
        self.cb_auth = QComboBox()
        for label, mode in (("继承全局默认", "inherit"), ("当前 Windows 账号", "current"),
                            ("指定账号", "explicit")):
            self.cb_auth.addItem(label, mode)
        self.cb_auth.setCurrentIndex(max(0, self.cb_auth.findData(auth.get("mode"))))
        self.ed_user = QLineEdit(auth.get("user") or "")
        self.ed_pwd = QLineEdit(auth.get("password") or "")
        self.ed_pwd.setPlaceholderText("留空即使用空密码")
        form.addRow("SMB 身份", self.cb_auth)
        form.addRow("用户名", self.ed_user)
        form.addRow("密码", self.ed_pwd)
        self.cb_auth.currentIndexChanged.connect(self._sync_auth)
        self._sync_auth()
        v.addLayout(form)

        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("保存")
        box.button(QDialogButtonBox.Cancel).setText("取消")
        box.accepted.connect(self._ok)
        box.rejected.connect(self.reject)
        v.addWidget(box)

    def _sync_auth(self) -> None:
        enabled = self.cb_auth.currentData() == "explicit"
        self.ed_user.setEnabled(enabled)
        self.ed_pwd.setEnabled(enabled)

    def _ok(self) -> None:
        ip = self.ed_ip.text().strip()
        if not ip:
            QMessageBox.warning(self, "提示", "IP 不能为空")
            return
        try:
            ipaddress.ip_address(ip)
        except ValueError:
            QMessageBox.warning(self, "IP 格式不对", "「%s」不是合法的 IPv4/IPv6 地址" % ip)
            return
        if self.cb_auth.currentData() == "explicit" and not self.ed_user.text().strip():
            QMessageBox.warning(self, "提示", "请填写指定账号的用户名")
            return
        self.accept()

    def values(self) -> dict:
        ip = self.ed_ip.text().strip()
        mode = self.cb_auth.currentData()
        auth = {"mode": mode}
        if mode == "explicit":
            auth.update(user=self.ed_user.text().strip(), password=self.ed_pwd.text())
        return {
            "smb_auth": auth,
            "ip": ip,
            "name": self.ed_name.text().strip() or ip,
            "note": self.ed_note.text().strip(),
            "group": self.ed_group.text().strip(),
            "smb_share": self.ed_share.text().strip(),
            "target_root": self.ed_target.text().strip(),
        }
