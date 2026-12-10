"""环境部署页，调用本机部署脚本管理自启与看护。"""
import json
import ntpath
import os
import socket

from PySide6.QtCore import QProcess, QProcessEnvironment
from PySide6.QtWidgets import (
    QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)


# 用户输入经环境变量传入，不拼接 PowerShell 命令。
COMMAND = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
try {
    $p = $env:LAN_ENV_REQUEST | ConvertFrom-Json
    $script = Join-Path $p.root 'Current\scripts\AutoStart.ps1'
    if (!(Test-Path -LiteralPath $script -PathType Leaf)) { throw "找不到 $script，请检查本机容器根目录。" }
    $params = @{ ContainerRoot = $p.root }
    if ($p.action -eq 'Install') {
        & $script @params -Action Install -Account $p.account -DelaySeconds $p.delay
    } elseif ($p.action -in 'Uninstall','Pause','Resume') {
        & $script @params -Action $p.action
    }
    & $script @params -Action Status
} catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }
"""


class PageEnvironment(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"本机：{socket.gethostname()}　安装或卸载计划任务时，请以管理员身份打开本工具。"))
        self.controls = QWidget()
        layout.addWidget(self.controls)
        form = QFormLayout(self.controls)
        self.root = QLineEdit(r"E:\VisionFlowMaster")
        self.account = QLineEdit()
        domain = os.environ.get("USERDOMAIN")
        username = os.environ.get("USERNAME")
        if domain and username:
            self.account.setText(f"{domain}\\{username}")
        self.account.setPlaceholderText(r"目标机名\用户名 或 域\用户名")
        self.delay = QSpinBox()
        self.delay.setRange(0, 600)
        self.delay.setValue(45)
        
        root_row = QHBoxLayout()
        root_row.setSpacing(6)
        root_row.addWidget(self.root, 1)
        browse = QPushButton("浏览…")
        browse.setToolTip("选择本机容器根目录，而不是 Current 或 scripts 子目录")
        browse.clicked.connect(self.browse_root)
        root_row.addWidget(browse)
        form.addRow("本机容器根目录", root_row)
        form.addRow("登录自启账户", self.account)
        form.addRow("登录延迟（秒）", self.delay)
        buttons = QHBoxLayout()
        form.addRow(buttons)
        for label, action in [("查询状态", "Status"), ("安装自启和看护", "Install"),
                              ("卸载自启和看护", "Uninstall"), ("暂停看护", "Pause"),
                              ("恢复看护", "Resume")]:
            button = QPushButton(label)
            buttons.addWidget(button)
            button.clicked.connect(lambda checked=False, a=action, title=label: self.run(a, title))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        layout.addWidget(self.log)
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.finished.connect(self.finished)
        self.proc.errorOccurred.connect(self.failed)
        self.root.textChanged.connect(self.log.clear)

    def browse_root(self):
        current = ntpath.normpath(self.root.text().strip())
        drive, tail = ntpath.splitdrive(current)
        start = os.path.expanduser("~")
        if len(drive) == 2 and drive[1] == ":" and tail.startswith("\\"):
            if os.path.isdir(current):
                start = current
            elif os.path.isdir(drive + "\\"):
                start = drive + "\\"
        selected = QFileDialog.getExistingDirectory(self, "选择本机容器根目录", start)
        if not selected:
            return
        root = ntpath.normpath(selected)
        drive, tail = ntpath.splitdrive(root)
        if len(drive) != 2 or drive[1] != ":" or not tail.startswith("\\"):
            QMessageBox.warning(self, "目录无效", "请选择本机盘符下的绝对路径。")
            return
        self.root.setText(root)

    def run(self, action, label):
        root = self.root.text().strip()
        account = self.account.text().strip()
        drive, tail = ntpath.splitdrive(root)
        if len(drive) != 2 or drive[1] != ":" or not tail.startswith("\\"):
            self.log.setPlainText("请输入本机容器根目录的绝对路径。")
            return
        if action == "Install" and "\\" not in account:
            self.log.setPlainText("请输入目标机登录账户，包含计算机名或域名。")
            return
        if action != "Status" and QMessageBox.question(
                self, label, f"在本机执行“{label}”？\n目标目录 {root}") != QMessageBox.Yes:
            return
        env = QProcessEnvironment.systemEnvironment()
        env.insert("LAN_ENV_REQUEST", json.dumps(dict(root=root, action=action,
                                                      account=account, delay=self.delay.value())))
        self.proc.setProcessEnvironment(env)
        self.controls.setEnabled(False)
        self.log.setPlainText(f"本机 · {label}")
        self.proc.start("powershell.exe", ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", COMMAND])

    def finished(self, code, status):
        output = bytes(self.proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        self.log.appendPlainText(output.strip())
        if code or status != QProcess.NormalExit:
            self.log.appendPlainText("操作未确认，请检查上方脚本输出，再查询本机状态。")
        self.controls.setEnabled(True)

    def failed(self, error):
        if error == QProcess.FailedToStart:
            self.log.appendPlainText(self.proc.errorString())
            self.controls.setEnabled(True)
