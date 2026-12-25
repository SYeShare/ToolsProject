"""Template assistance and per-command options."""
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QSpinBox,
                               QTableWidget, QLineEdit, QDialogButtonBox, QMenu, QPushButton)

VARIABLES = [
    ("groupBarcode", "同组固定条码，下一组更新"),
    ("groupBarcode2", "同组第二个固定条码"),
    ("groupSeq", "组序号，从 1 递增"),
    ("stepSeq", "组内指令序号，从 1 开始"),
    ("seq", "连接内发送流水号"),
    ("barcode", "随机 4 位十六进制码，每次替换重新生成"),
    ("barcode2", "第二个随机码，每次替换重新生成"),
    ("station", "PLC 组名"), ("conn", "连接名，例如 T1#0"),
    ("date", "日期 YYYYMMDD"), ("time", "时间 HHMMSS"), ("ts", "毫秒时间戳"),
]


def template_tools(window):
    edit = window.ed_templates
    edit.setToolTip("每行一条，空行忽略。双拍示例：\nT1,1,{groupBarcode}\nT1,2,{groupBarcode}\n"
                    "T1,0,Data_Get\n\n" + "\n".join("{"+k+"}  "+v for k, v in VARIABLES))
    bar = QHBoxLayout()
    hint = QLabel("同组同码用 {groupBarcode} · 每行一条")
    hint.setWordWrap(True)
    hint.setToolTip(edit.toolTip())
    bar.addWidget(hint, 1)
    window.btn_vars = QPushButton("插入变量")
    menu = QMenu(window.btn_vars)
    for k, v in VARIABLES:
        token = "{" + k + "}"
        menu.addAction(token + "   " + v).triggered.connect(
            lambda checked=False, t=token: edit.insertPlainText(t))
    window.btn_vars.setMenu(menu)
    bar.addWidget(window.btn_vars)
    window.btn_steps = QPushButton("指令设置")
    window.btn_steps.clicked.connect(lambda: configure(window))
    bar.addWidget(window.btn_steps)
    return bar


def spin(limit, value, default):
    box = QSpinBox()
    box.setRange(0, limit)
    box.setSpecialValueText(default)
    box.setValue(value)
    return box


def configure(window):
    current = window._current_group()
    if not current:
        return
    _, group = current
    dialog = QDialog(window)
    dialog.setWindowTitle("等回复 · 指令设置")
    dialog.resize(760, 350)
    layout = QVBoxLayout(dialog)
    period = spin(86400000, group.send.periodMs, "使用组间等待")
    row = QHBoxLayout()
    row.addWidget(QLabel("固定生产节拍 ms"))
    row.addWidget(period)
    row.addWidget(QLabel("从组首发送计时，超限立即继续，不叠加组间等待。"))
    layout.addLayout(row)
    layout.addWidget(QLabel("设置按非空行序号绑定。回复包含为区分大小写的文本，留空沿用默认；调整模板顺序后请复核。"))
    table = QTableWidget(len(group.protocol.templates), 4)
    table.setHorizontalHeaderLabels(["指令", "超时 ms", "回复后等待 ms", "回复包含"])
    for i, line in enumerate(group.protocol.templates):
        rule = group.send.steps[i] if i < len(group.send.steps) else {}
        title = QLineEdit(line)
        title.setReadOnly(True)
        title.setToolTip(line)
        for j, w in enumerate((title, spin(3600000, rule.get("timeout", 0), "继承"),
                               spin(3600000, rule.get("delay", 0), "无"),
                               QLineEdit(rule.get("contains", "")))):
            table.setCellWidget(i, j, w)
    for j, width in enumerate((270, 115, 135, 165)):
        table.setColumnWidth(j, width)
    layout.addWidget(table)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec():
        group.send.periodMs = period.value()
        group.send.steps = [dict(timeout=table.cellWidget(i, 1).value(),
                                 delay=table.cellWidget(i, 2).value(),
                                 contains=table.cellWidget(i, 3).text())
                            for i in range(table.rowCount())]
        window._update_mode_fields()
