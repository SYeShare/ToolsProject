"""HTTP 拉取通道的「设备端拉取命令」窗口。

Web 版点开始下发改走 HTTP 时弹一个命令弹窗，每台设备一条完整命令
（-Server / -Job / -Token / -Ip / -Target），可以一键复制。Qt 版原来只用
一个消息框贴了半条命令（没有地址、没有 -Ip、没有 -Target），现场照着敲
必然失败，所以这里补齐成同样的形式，并把服务状态一起显示出来。
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
    QPushButton, QVBoxLayout,
)

from .common import C_ERR, C_OK, C_TEXT3


class AgentCmdDialog(QDialog):
    def __init__(self, core, job: dict, parent=None):
        super().__init__(parent)
        self.core = core
        self.job = job or {}
        self.setWindowTitle("设备端拉取命令")
        self.resize(760, 460)
        self._build()
        self._refresh()

    # ---------------- UI ----------------
    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 12)
        v.setSpacing(9)

        tip = QLabel("把 <code>pull.ps1</code> 拷到目标机任意目录，在该目录以<b>管理员身份</b>打开 PowerShell，"
                     "运行对应那条命令（或双击 pull.ps1 后按提示填参数）。"
                     "脚本会按清单下载、校验 SHA256，已一致的文件自动跳过，完成后回报进度。")
        tip.setWordWrap(True)
        v.addWidget(tip)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(QLabel("拉取服务"))
        self.lb_svc = QLabel("")
        self.lb_svc.setWordWrap(True)
        row.addWidget(self.lb_svc, 1)
        self.btn_svc = QPushButton("启动服务")
        self.btn_svc.setObjectName("Small")
        self.btn_svc.clicked.connect(self._toggle_service)
        row.addWidget(self.btn_svc)
        v.addLayout(row)

        self.txt = QPlainTextEdit()
        self.txt.setReadOnly(True)
        self.txt.setObjectName("Log")
        self.txt.setLineWrapMode(QPlainTextEdit.WidgetWidth)   # 单行命令很长，折行显示，复制仍是原样
        v.addWidget(self.txt, 1)

        self.lb_script = QLabel("")
        self.lb_script.setStyleSheet("color:%s; font-size:12px;" % C_TEXT3)
        self.lb_script.setWordWrap(True)
        v.addWidget(self.lb_script)

        foot = QHBoxLayout()
        foot.addStretch(1)
        self.btn_open = QPushButton("打开脚本目录")
        self.btn_open.clicked.connect(self._open_script_dir)
        foot.addWidget(self.btn_open)
        self.btn_copy = QPushButton("复制全部命令")
        self.btn_copy.setObjectName("Primary")
        self.btn_copy.clicked.connect(self._copy)
        foot.addWidget(self.btn_copy)
        b = QPushButton("关闭")
        b.clicked.connect(self.accept)
        foot.addWidget(b)
        v.addLayout(foot)

    # ---------------- 数据 ----------------
    def _script_path(self) -> Path:
        root = self.core.root
        for p in (root / "pull.ps1", root / "agent" / "pull.ps1"):
            if p.exists():
                return p
        return root / "pull.ps1"

    def _commands(self) -> str:
        job = self.job or {}
        base = self.core.http.url
        jid = job.get("id", "")
        if job.get("status") not in ("awaiting", "running"):
            return "任务已结束，旧拉取命令不再有效"
        seen, lines = set(), []
        for it in job.get("items") or []:
            key = (it.get("ip"), it.get("target_root"))
            if key in seen:
                continue
            seen.add(key)
            token = job.get("device_tokens", {}).get(it.get("ip"), "")
            if not token:
                continue
            lines.append(
                'powershell -ExecutionPolicy Bypass -File .\\pull.ps1 '
                '-Server %s -Job %s -Token %s -Ip %s -Target "%s"'
                % (base, jid, token, it.get("ip"), it.get("target_root") or "")
            )
        return "\n\n".join(lines)

    def _refresh(self) -> None:
        http = self.core.http
        if http.running:
            self.lb_svc.setText("已启动 · <b>%s</b>（目标机需要能访问这个地址）" % http.url)
            self.lb_svc.setStyleSheet("color:%s;" % C_OK)
            self.btn_svc.setText("停止服务")
            self.btn_svc.setEnabled(True)
        else:
            extra = ("（%s）" % http.error) if http.error else ""
            self.lb_svc.setText("未启动%s · 目标机连不上中心机，先点右侧「启动服务」" % extra)
            self.lb_svc.setStyleSheet("color:%s;" % C_ERR)
            self.btn_svc.setText("启动服务")
            self.btn_svc.setEnabled(True)

        script = self._script_path()
        if script.exists():
            self.lb_script.setText("脚本：%s" % script)
            self.btn_open.setEnabled(True)
        else:
            self.lb_script.setText("没找到 pull.ps1 —— 把它和 exe 放在同一目录（离线包里带着）")
            self.btn_open.setEnabled(False)
        self.txt.setPlainText(self._commands() or "任务里没有设备项")

    def _toggle_service(self) -> None:
        http = self.core.http
        try:
            if http.running:
                http.stop()
            else:
                http.ensure()
        except Exception as e:
            QMessageBox.critical(self, "服务操作失败", str(e))
        self._refresh()

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.txt.toPlainText())
        QMessageBox.information(self, "已复制", "命令已复制到剪贴板，粘到目标机的管理员 PowerShell 里执行。")

    def _open_script_dir(self) -> None:
        p = self._script_path()
        folder = p.parent if p.parent.exists() else self.core.root
        try:
            os.startfile(str(folder))          # noqa: S606 - 打开资源管理器是预期行为
        except Exception as e:
            QMessageBox.warning(self, "打不开", str(e))
