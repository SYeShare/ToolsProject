"""记录表单：给「其他动作」用，也供手动补记。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QLineEdit, QSpinBox, QVBoxLayout)

from core import exercises as ex_mod


class RecordDialog(QDialog):
    def __init__(self, parent=None, preset_code=None):
        super().__init__(parent)
        self.setWindowTitle("记录一次")
        self.setMinimumWidth(320)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        self.combo = QComboBox()
        for ex in ex_mod.EXERCISES:
            self.combo.addItem(ex.name, ex.code)

        self.sets = QSpinBox(); self.sets.setRange(0, 99); self.sets.setSuffix(" 组")
        self.reps = QSpinBox(); self.reps.setRange(0, 999); self.reps.setSuffix(" 次")
        self.secs = QSpinBox(); self.secs.setRange(0, 3600); self.secs.setSuffix(" 秒")
        self.note = QLineEdit(); self.note.setPlaceholderText("可选")

        form = QFormLayout()
        form.addRow("动作", self.combo)
        form.addRow("组数", self.sets)
        form.addRow("次数", self.reps)
        form.addRow("时长", self.secs)
        form.addRow("备注", self.note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(buttons)

        self.combo.currentIndexChanged.connect(self._apply_defaults)
        if preset_code:
            idx = self.combo.findData(preset_code)
            if idx >= 0:
                self.combo.setCurrentIndex(idx)
        self._apply_defaults()

    def _current(self):
        return ex_mod.by_code(self.combo.currentData())

    def _apply_defaults(self):
        ex = self._current()
        if not ex:
            return
        amt = ex_mod.default_amount(ex)
        self.sets.setValue(amt["sets"])
        self.reps.setValue(amt["reps"])
        self.secs.setValue(amt["seconds"])
        self.sets.setEnabled(ex.kind == ex_mod.SR)
        self.reps.setEnabled(ex.kind in (ex_mod.SR, ex_mod.R))
        self.secs.setEnabled(ex.kind == ex_mod.S)

    def values(self) -> dict:
        return {
            "exercise": self.combo.currentData(),
            "sets": self.sets.value(),
            "reps": self.reps.value(),
            "seconds": self.secs.value(),
            "note": self.note.text().strip(),
        }

    @staticmethod
    def ask(parent=None, preset_code=None):
        dlg = RecordDialog(parent, preset_code)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            return dlg.values()
        return None
