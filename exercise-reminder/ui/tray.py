"""托盘与计时引擎：整个程序的大脑。"""
import os
from datetime import date, datetime, timedelta

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon
from PySide6.QtGui import QAction

from core import exercises as ex_mod
from core import schedule
from core.autostart import is_enabled as autostart_on
from core.autostart import set_enabled as set_autostart
from core.config import Config
from core.db import Store
from core.exporter import export_range, week_bounds
from core.idle import idle_seconds
from core.paths import data_dir, export_dir
from ui.icon import make_icon
from ui.popup import ReminderPopup
from ui.record import RecordDialog
from ui.main_window import MainWindow

TICK_MS = 5000


class TrayApp(QObject):
    def __init__(self, app: QApplication, show_window: bool = True):
        super().__init__()
        self.app = app
        self.cfg = Config.load()
        self.store = Store()
        self.active_sec = 0
        self.paused_until = None
        self.overtime_day = None          # 勾了「今天加班」的日期，跨天自动失效
        self._day = date.today()
        self.popup = None
        self.panel = None
        self._build_ui()
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(TICK_MS)
        self._tick_timer.timeout.connect(self._tick)
        self._tick_timer.start()
        self.refresh_tip()
        # 手动启动直接把界面亮出来；开机自启（--silent）只驻留托盘
        if self.cfg.first_run:
            self.cfg.first_run = False
            self.cfg.save()
        if show_window:
            QTimer.singleShot(400, self.open_panel)

    # ---------------- UI ----------------
    def _build_ui(self):
        self.tray = QSystemTrayIcon(make_icon(), self.app)
        self.tray.setToolTip("工位微动")

        # 关键：QSystemTrayIcon 不接管菜单和动作的所有权。
        # 若用局部变量，函数返回后 Python 回收包装对象会连带删掉 C++ 对象，
        # 表现就是右键菜单只剩几条分隔线、找不到「退出」。
        self.menu = QMenu()
        self._actions = []

        self.act_head = self._act("今日起身 0/6", None)
        self.act_head.setEnabled(False)
        self.menu.addAction(self.act_head)
        self.menu.addSeparator()

        self.menu.addAction(self._act("打开今日进度", self.open_panel))
        self.menu.addAction(self._act("立即记录一条", self.quick_record))
        self.act_overtime = self._act("今天加班（放行到下班后）", self.toggle_overtime)
        self.act_overtime.setCheckable(True)
        self.menu.addAction(self.act_overtime)
        self.menu.addSeparator()
        self.menu.addAction(self._act("暂停提醒 30 分钟", lambda: self.pause(30)))
        self.menu.addAction(self._act("暂停提醒 60 分钟", lambda: self.pause(60)))
        self.menu.addAction(self._act("恢复提醒", self.resume))
        self.menu.addSeparator()
        self.menu.addAction(self._act("导出本周到报表", self.export_week))
        self.menu.addAction(self._act("打开数据目录", self.open_dir))

        self.act_autostart = self._act("开机自启", self.toggle_autostart)
        self.act_autostart.setCheckable(True)
        self.act_autostart.setChecked(autostart_on())
        self.menu.addAction(self.act_autostart)

        self.menu.addSeparator()
        self.menu.addAction(self._act("退出", self.quit))

        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._on_activated)
        self.tray.show()

    def _act(self, text, slot) -> QAction:
        a = QAction(text, self.menu)
        if slot is not None:
            a.triggered.connect(lambda _=False: slot())
        self._actions.append(a)
        return a

    # ---------------- 计时 ----------------
    def _overtime_on(self) -> bool:
        return self.overtime_day == date.today()

    def _state(self) -> dict:
        return schedule.state(
            datetime.now(), self.cfg,
            self.cfg.overtime_until if self._overtime_on() else None)

    def _paused(self) -> bool:
        """只表示手动暂停；工作时段之外由 _state() 判断。"""
        return bool(self.paused_until and datetime.now() < self.paused_until)

    def _tick(self):
        today = date.today()
        if today != self._day:                  # 跨天：计时与加班开关一起归零
            self._day = today
            self.active_sec = 0
            self.overtime_day = None

        if self._paused():
            self.refresh_tip()
            return

        if not self._state()["active"]:
            # 午休/下班/周末不累计，也不把上午攒的分钟数带进下一个时段
            self.active_sec = 0
            self.refresh_tip()
            return

        try:
            if idle_seconds() > self.cfg.idle_seconds:
                return
        except Exception:
            pass
        self.active_sec += TICK_MS // 1000
        self.refresh_tip()
        if self.active_sec >= self.cfg.interval_min * 60:
            self.fire()

    # ---------------- 提醒 ----------------
    def fire(self):
        if self.popup is not None and self.popup.isVisible():
            return
        self.active_sec = 0
        codes = [c for c in (self.cfg.quick_codes or []) if ex_mod.by_code(c)] \
            or ["squat", "wall_sit"]
        p = ReminderPopup(codes, self.cfg.interval_min, self.cfg.snooze_min)
        p.picked.connect(self._on_picked)
        p.later.connect(self._on_later)
        p.skip.connect(self._on_skip)
        p.ignored.connect(self._on_ignored)
        p.more.connect(self._on_more)
        self.popup = p
        p.place()
        p.show()

    def _on_picked(self, code: str):
        ex = ex_mod.by_code(code)
        if not ex:
            return
        amt = ex_mod.default_amount(ex)
        self.store.add_session(exercise=code, source="reminder", **amt)
        self.store.log_reminder("done")
        self.active_sec = 0
        self.refresh_tip()

    def _on_more(self):
        data = RecordDialog.ask(None)
        if data:
            self.store.add_session(source="reminder", **data)
            self.store.log_reminder("done")
        else:
            self.store.log_reminder("skip")
        self.active_sec = 0
        self.refresh_tip()

    def _on_later(self):
        self.store.log_reminder("later")
        self.active_sec = max(0, (self.cfg.interval_min - self.cfg.snooze_min) * 60)
        self.refresh_tip()

    def _on_skip(self):
        self.store.log_reminder("skip")
        self.active_sec = 0
        self.refresh_tip()

    def _on_ignored(self):
        self.store.log_reminder("ignored")
        # 忽略不是拒绝，留 20% 间隔再提醒一次
        self.active_sec = int(self.cfg.interval_min * 60 * 0.8)
        self.refresh_tip()

    # ---------------- 状态 ----------------
    def refresh_tip(self):
        m = self.store.metrics()
        n = m["count"]
        goal = int(self.cfg.getup_target)
        pct = int(self.store.completion(targets=self.cfg.active_targets()) * 100)
        st = self._state()
        if self._paused():
            state = "已暂停"
        elif st["active"]:
            state = f"距下次 {max(0, self.cfg.interval_min - self.active_sec // 60)} 分"
        else:
            state = st["label"]
        self.act_head.setText(f"今日起身 {n}/{goal} · 达成 {pct}%")
        self.tray.setToolTip(f"工位微动 · 今日 {n}/{goal} · {state}")
        self.act_overtime.setChecked(self._overtime_on())

    # ---------------- 菜单动作 ----------------
    def open_panel(self):
        if self.panel is None:
            self.panel = MainWindow(self.store, self.cfg)
            self.panel.changed.connect(self.refresh_tip)
            self.panel.settings_changed.connect(self._on_settings)
        self.panel.show()
        if self.panel.isMinimized():
            self.panel.setWindowState(
                self.panel.windowState() & ~Qt.WindowState.WindowMinimized)
        self.panel.raise_()
        self.panel.activateWindow()

    def quick_record(self):
        data = RecordDialog.ask(None)
        if data:
            self.store.add_session(source="manual", **data)
            self.refresh_tip()

    def toggle_overtime(self):
        """临时加班：勾上就放行到 overtime_until，跨天自动失效。"""
        self.overtime_day = date.today() if self.act_overtime.isChecked() else None
        self.active_sec = 0
        self.refresh_tip()

    def pause(self, minutes: int):
        self.paused_until = datetime.now() + timedelta(minutes=minutes)
        self.refresh_tip()

    def resume(self):
        self.paused_until = None
        self.active_sec = 0
        self.refresh_tip()

    def _on_settings(self):
        # 目标或间隔改了，倒计时重新算，托盘文案同步
        self.active_sec = 0
        self.refresh_tip()

    def export_week(self):
        start, end = week_bounds()
        out = export_dir() / f"打卡导出_{start.isoformat()}_{end.isoformat()}.xlsx"
        res = export_range(self.store, start, end, self.cfg.template_path, out)
        msg = f"已写入 {res['filled']} 天\n{res['file']}"
        if res["missing"]:
            msg += f"\n\n跳过 {len(res['missing'])} 天（模板无对应日期）"
        QMessageBox.information(None, "导出完成", msg)

    def open_dir(self):
        os.startfile(str(data_dir()))

    def toggle_autostart(self):
        want = self.act_autostart.isChecked()
        try:
            set_autostart(want)
            self.cfg.autostart = want
            self.cfg.save()
        except Exception as exc:                     # 注册表被策略锁死时给出提示
            self.act_autostart.setChecked(not want)
            QMessageBox.warning(None, "设置失败", f"无法写入启动项：{exc}")

    def _on_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.open_panel()

    def quit(self):
        self._tick_timer.stop()
        self.store.close()
        self.app.quit()
