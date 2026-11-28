"""主界面：今日 / 历史 / 动作库 / 设置 四个页签。"""
import math
from datetime import date, timedelta

from PySide6.QtCore import (Property, QEasingCurve, QPoint, QPointF,
                            QPropertyAnimation, QRectF, QSize, Qt, QTime, QTimer, Signal)
from PySide6.QtGui import (QColor, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPolygonF)
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox,
                               QDialog, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QScrollArea, QSizePolicy, QSpinBox,
                               QTabWidget, QTextBrowser, QTimeEdit, QVBoxLayout,
                               QWidget)

from core import exercises as ex_mod
from core.config import Config
from core.db import DRAG_WINDOW
from ui.record import RecordDialog

HINT_TEXT = "点数字只记主观感受；进度条可按住拖动直接改今天的数值"
SCORE_LABEL = {1: "很轻松", 2: "轻松", 3: "一般", 4: "偏僵", 5: "很僵"}
CARD = ("QWidget#card{background:#FFFFFF;border:1px solid #E5E3DC;border-radius:10px;}")
# 拖动步长与量程都由 core.exercises 的动作定义推出来（goal_step / 满宽=2 倍目标），
# 这里不再重复维护一份动作清单


def _row_range(a: QWidget, b: QWidget) -> QWidget:
    """把两个时间框拼成「[起] 至 [止]」一行，省得拆成两行读不出关系。"""
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(6)
    mid = QLabel("至")
    mid.setStyleSheet("font-size:12px;color:#5F5E5A;")
    h.addWidget(a)
    h.addWidget(mid)
    h.addWidget(b)
    h.addStretch(1)
    return w


def _row_hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setStyleSheet("font-size:11px;color:#8A8880;")
    lab.setWordWrap(True)
    return lab

# 标签统一从动作定义派生，和「动作库」页签保持同名
TODAY_ROWS = [(m, ex_mod.metric_label(m))
              for m in ["squat", "wall_sit", "core", "calf", "scap"]]


def action_html(ex) -> str:
    if ex is None:
        return "<p>未知动作</p>"
    cues = "".join(f"<li style='margin-bottom:3px'>{c}</li>" for c in ex.cues)
    return f"""
    <div style="font-family:'Microsoft YaHei';font-size:13px;color:#1A1A1A;line-height:1.8">
      <h2 style="font-size:18px;margin:0 0 2px 0;color:#1A1A1A">{ex.name}</h2>
      <p style="color:#5F5E5A;margin:0 0 12px 0">
        {ex.muscle}　·　隐蔽度 {ex.stealth}　·　{ex.dose}</p>
      <p style="background:#F3F8ED;border-radius:6px;padding:9px 11px;margin:0 0 12px 0">
        <b>为什么做这个</b><br>{ex.why}</p>
      <p><b>做法</b>　{ex.key}</p>
      <p style="margin:8px 0 2px 0"><b>三个自检点</b>（做不到就说明动作变形了）</p>
      <ol style="margin:0 0 10px 18px;padding:0">{cues}</ol>
      <p><b>呼吸</b>　{ex.breath}</p>
      <p style="color:#A32D2D"><b>常见错误</b>　{ex.mistakes}</p>
      <p><b>退阶</b>　{ex.easier}　｜　<b>进阶</b>　{ex.harder}</p>
      <p style="color:#993C1D;background:#FAECE7;border-radius:6px;padding:9px 11px;margin:12px 0 0 0">
        <b>停练信号</b><br>{ex.watch}</p>
    </div>"""


class ActionDialog(QDialog):
    def __init__(self, ex, parent=None):
        super().__init__(parent)
        self.setWindowTitle(ex.name if ex else "动作说明")
        self.resize(440, 360)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        box = QTextBrowser()
        box.setStyleSheet("QTextBrowser{border:1px solid #E5E3DC;border-radius:10px;"
                          "background:#FFFFFF;padding:8px;}")
        box.setHtml(action_html(ex))
        lay.addWidget(box)


SERIES_DEF = [
    ("squat", "椅子深蹲", "#70AD47"),
    ("wall_sit", "靠墙静蹲", "#378ADD"),
    ("core", "坐姿腹部支撑", "#D85A30"),
    ("calf", "站姿提踵", "#BA7517"),
    ("getup", "起身次数", "#7F77DD"),
]
# 面积遮罩只在两条以内铺满；三条以上改成给每条线描一圈同色光晕
# （多块半透明面积叠在一起会糊成一片灰，光晕既保留颜色又不互相盖）
AREA_ALPHA = 74
HALO_ALPHA = 36
M_L, M_R, M_T, M_B = 44, 16, 36, 28


class AchieveChart(QWidget):
    """多指标折线 / 直方图。

    纵轴是「达标组数」：每项指标 ÷ 当日目标，1.0 即达标。
    时长类也按目标换算成同一量纲，几条线才能落在同一张图上比较。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(300)
        self.setMouseTracking(True)
        self.rows, self.series, self.raw = [], [], []
        self.targets, self.getup, self.mode = {}, 6, "line"
        self.hover = -1
        self.hidden = set()
        self._legend_hits = []

    # ---------- 数据 ----------
    def set_data(self, rows, cfg, mode="line"):
        self.rows = sorted(rows, key=lambda r: r["day"])
        self.mode = mode
        # 目标按动作 code 存，图上的系列仍是指标名，这里换算一次
        self.targets = {k: max(1, int(cfg.target_of_metric(k)))
                        for k, _, _ in SERIES_DEF if k != "getup"}
        self.getup = max(1, int(cfg.getup_target))
        self.series, self.raw = [], []
        for key, name, color in SERIES_DEF:
            vals, raws = [], []
            for r in self.rows:
                if key == "getup":
                    target, amount = self.getup, r["count"]
                else:
                    target = self.targets.get(key, 1)
                    amount = r["metrics"].get(key, 0)
                vals.append(amount / target)
                raws.append(amount)
            self.series.append((name, QColor(color), vals))
            self.raw.append(raws)
        self.hover = -1
        self.update()

    def visible_series(self):
        return [(n, c, v) for n, c, v in self.series if n not in self.hidden]

    def bar_values(self):
        vis = self.visible_series() or self.series
        if not vis:
            return []
        return [sum(s[i] for _, _, s in vis) / len(vis) for i in range(len(self.rows))]

    def _ymax(self):
        """按 0.25 步长取整，避免柱子只占下半截。"""
        if self.mode == "bar":
            peak = max(self.bar_values() or [0.0])
            return max(1.25, math.ceil((peak + 0.1) * 4) / 4)
        vals = [v for _, _, vs in self.series for v in vs]
        peak = max(vals) if vals else 0.0
        return max(1.5, math.ceil((peak + 0.1) * 4) / 4)

    # ---------- 交互 ----------
    def mouseMoveEvent(self, event):
        n = len(self.rows)
        if not n:
            return
        pw = self.width() - M_L - M_R
        pos = event.position().x() - M_L
        i = int(round(pos / pw * (n - 1))) if n > 1 and pw > 0 else 0
        i = max(0, min(n - 1, i))
        if i != self.hover:
            self.hover = i
            self.update()

    def leaveEvent(self, event):
        if self.hover != -1:
            self.hover = -1
            self.update()

    def mousePressEvent(self, event):
        """点图例开关单条曲线——五条线同时看太挤。"""
        if self.mode != "line" or event.position().y() > M_T:
            return
        x = event.position().x()
        for x0, x1, name in self._legend_hits:
            if x0 <= x <= x1:
                self.hidden.symmetric_difference_update({name})
                self.update()
                return

    # ---------- 绘制 ----------
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        f = p.font()
        f.setPointSize(8)
        p.setFont(f)

        if not self.rows:
            p.setPen(QColor("#8A8880"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "这段时间还没有记录")
            p.end()
            return

        n = len(self.rows)
        pw, ph = w - M_L - M_R, h - M_T - M_B
        ymax = self._ymax()

        def xx(i):
            return M_L + (pw * i / (n - 1) if n > 1 else pw / 2)

        def yy(v):
            return M_T + ph * (1 - min(max(v, 0.0), ymax) / ymax)

        step = 0.5 if ymax >= 1.5 else 0.25
        v = 0.0
        while v <= ymax + 1e-6:
            y = yy(v)
            p.setPen(QPen(QColor("#F1EFE8"), 1))
            p.drawLine(int(M_L), int(y), int(w - M_R), int(y))
            p.setPen(QColor("#8A8880"))
            top = v >= ymax - 1e-6          # 最高刻度下移，避开图例
            p.drawText(QRectF(0, y - 8 + (9 if top else 0), M_L - 8, 16),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       f"{v:.2f}".rstrip("0").rstrip(".") if step < 0.5 else f"{v:.1f}")
            v += step

        yd = yy(1.0)
        p.setPen(QPen(QColor("#70AD47"), 1, Qt.PenStyle.DashLine))
        p.drawLine(int(M_L), int(yd), int(w - M_R), int(yd))

        every = max(1, n // 7)
        for i in range(n):
            if i % every and i != n - 1:
                continue
            p.setPen(QColor("#8A8880"))
            p.drawText(QRectF(xx(i) - 26, M_T + ph + 5, 52, 14),
                       Qt.AlignmentFlag.AlignHCenter, self.rows[i]["day"][5:])

        if self.mode == "bar":
            band = pw / n
            bw = min(26.0, band * 0.62)
            for i, val in enumerate(self.bar_values()):
                y = yy(val)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#70AD47") if val >= 1 else QColor("#A9D08E"))
                p.drawRoundedRect(QRectF(xx(i) - bw / 2, y, bw, M_T + ph - y), 3, 3)
        else:
            vis = self.visible_series()
            stack = []
            for name, color, vals in vis:
                pts = [QPointF(xx(i), yy(v)) for i, v in enumerate(vals)]
                stack.append((color, pts, self._smooth(pts, M_T, M_T + ph)))

            # 两条以内铺面积；三条以上给每条线描同色光晕，
            # 颜色照旧在，但不会几块半透明面积糊成一片灰
            if len(stack) <= 2:
                for color, pts, path in stack:
                    if len(pts) > 1:
                        area = QPainterPath(path)
                        area.lineTo(pts[-1].x(), M_T + ph)
                        area.lineTo(pts[0].x(), M_T + ph)
                        area.closeSubpath()
                        grad = QLinearGradient(0, M_T, 0, M_T + ph)
                        top = QColor(color)
                        top.setAlpha(AREA_ALPHA)
                        bottom = QColor(color)
                        bottom.setAlpha(0)
                        grad.setColorAt(0.0, top)
                        grad.setColorAt(1.0, bottom)
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(grad)
                        p.drawPath(area)
            else:
                p.setBrush(Qt.BrushStyle.NoBrush)
                for color, pts, path in stack:
                    halo = QColor(color)
                    halo.setAlpha(HALO_ALPHA)
                    p.setPen(QPen(halo, 7.0, Qt.PenStyle.SolidLine,
                                  Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                    p.drawPath(path)

            for color, pts, path in stack:
                # 极淡投影：同一条路径往下挪 2px 先画一遍
                p.save()
                p.translate(0, 2)
                p.setPen(QPen(QColor(0, 0, 0, 24), 4.0))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)
                p.restore()

                p.setPen(QPen(color, 1.8))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)

                if n <= 31:
                    p.setPen(QPen(QColor("#FFFFFF"), 1.2))
                    p.setBrush(color)
                    for pt in pts:
                        p.drawEllipse(pt, 2.6, 2.6)

        self._draw_legend(p, w)

        if 0 <= self.hover < n:
            hx = xx(self.hover)
            p.setPen(QPen(QColor("#B4B2A9"), 1, Qt.PenStyle.DotLine))
            p.drawLine(int(hx), int(M_T), int(hx), int(M_T + ph))
            self._tooltip(p, w, hx, self.hover)

        p.end()

    @staticmethod
    def _smooth(pts, top, bottom, tension=0.32):
        """Catmull-Rom 转三次贝塞尔，控制点夹在绘图区内，避免冲出边界。"""
        path = QPainterPath()
        if not pts:
            return path
        path.moveTo(pts[0])
        if len(pts) == 1:
            return path

        def clamp(y):
            return max(top, min(bottom, y))

        for i in range(len(pts) - 1):
            p0 = pts[i - 1] if i > 0 else pts[i]
            p1, p2 = pts[i], pts[i + 1]
            p3 = pts[i + 2] if i + 2 < len(pts) else p2
            c1 = QPointF(p1.x() + (p2.x() - p0.x()) * tension / 2,
                         clamp(p1.y() + (p2.y() - p0.y()) * tension / 2))
            c2 = QPointF(p2.x() - (p3.x() - p1.x()) * tension / 2,
                         clamp(p2.y() - (p3.y() - p1.y()) * tension / 2))
            path.cubicTo(c1, c2, p2)
        return path

    def _draw_legend(self, p, w):
        self._legend_hits = []
        if self.mode == "bar":
            items = [("综合达成（五项平均）", QColor("#70AD47"), False)]
        else:
            items = [(n, c, n in self.hidden) for n, c, _ in self.series]

        x = M_L
        fm = p.fontMetrics()
        for name, color, off in items:
            tw = fm.horizontalAdvance(name)
            p.setPen(QPen(color if not off else QColor("#D3D1C7"), 1.2))
            p.setBrush(QColor("#FFFFFF") if off else color)
            p.drawEllipse(QPointF(x + 5, 15), 4, 4)
            p.setPen(QColor("#B4B2A9") if off else QColor("#1A1A1A"))
            p.drawText(QRectF(x + 13, 7, tw + 4, 16),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
            self._legend_hits.append((x, x + 13 + tw + 8, name))
            x += 13 + tw + 14

    def _tooltip(self, p, w, hx, i):
        r = self.rows[i]
        lines = [f"{r['day']}　达成 {int(r['completion'] * 100)}%"]
        peak = 0.0
        for (key, name, _), raws in zip(SERIES_DEF, self.raw):
            if key == "getup":
                target = self.getup
                unit = "次"
            else:
                target = self.targets.get(key, 0)
                unit = "组" if key == "squat" else ("秒" if key in ("wall_sit", "core") else "次")
            peak = max(peak, raws[i] / max(1, target))
            lines.append(f"{name}　{raws[i]} / {target} {unit}")

        fm = p.fontMetrics()
        bw = max(fm.horizontalAdvance(t) for t in lines) + 20
        bh = 12 + len(lines) * 15
        bx = hx + 12 if hx + 12 + bw < w - M_R else hx - bw - 12
        bx = max(M_L, min(bx, w - M_R - bw))
        plot_h = self.height() - M_T - M_B
        by = M_T + 4 if peak < self._ymax() * 0.55 else M_T + plot_h - bh - 6
        p.setPen(QPen(QColor("#E5E3DC"), 1))
        p.setBrush(QColor(255, 255, 255, 240))
        p.drawRoundedRect(QRectF(bx, by, bw, bh), 6, 6)
        p.setPen(QColor("#1A1A1A"))
        for k, text in enumerate(lines):
            p.drawText(QRectF(bx + 10, by + 6 + k * 15, bw - 20, 15),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)


class DragBar(QWidget):
    """可拖动的指标条。

    满格基准是当日目标，不是拖动上限——所以「拖到头」等于刚好达标，
    和原来只读进度条的视觉一致。超额时目标位置会画一条白色刻度线，
    条子继续满格，靠右侧数字体现具体数值。
    """

    committed = Signal(int)          # 松手后提交最终值
    previewed = Signal(int)          # 拖动中实时预览，供右侧数字跟手

    PAD = 7                          # 左右留白，保证 0 和上限都能拖到
    BAR_H = 8

    def __init__(self, step=1, parent=None):
        super().__init__(parent)
        self._step = max(1, int(step))
        self._value = 0
        self._target = 1
        self._limit = 1
        self._draggable = True
        self._hover = False
        self._dragging = False
        self._preview = None
        self.setFixedHeight(16)
        self.setMinimumWidth(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    # ---------- 外部接口 ----------
    def configure(self, target: int, limit: int, step: int = None):
        self._target = max(1, int(target))
        self._limit = max(self._target, int(limit))
        if step:
            self._step = max(1, int(step))
        self.update()

    def set_draggable(self, ok: bool):
        self._draggable = bool(ok)
        self.setCursor(Qt.CursorShape.PointingHandCursor if ok
                       else Qt.CursorShape.ArrowCursor)

    def set_value(self, value: int):
        self._value = max(0, int(value))
        self._preview = None
        self.update()

    def value(self) -> int:
        return self._preview if self._preview is not None else self._value

    # ---------- 坐标换算 ----------
    def _value_at(self, x: float) -> int:
        span = max(1, self.width() - 2 * self.PAD)
        ratio = min(1.0, max(0.0, (x - self.PAD) / span))
        raw = ratio * self._limit
        return max(0, min(self._limit, int(round(raw / self._step)) * self._step))

    # ---------- 交互 ----------
    def mousePressEvent(self, event):
        if not self._draggable or event.button() != Qt.MouseButton.LeftButton:
            return
        self._dragging = True
        self._preview = self._value_at(event.position().x())
        self.update()

    def mouseMoveEvent(self, event):
        if not self._draggable:
            return
        if self._dragging:
            v = self._value_at(event.position().x())
            if v != self._preview:
                self._preview = v
                self.update()
                self.previewed.emit(v)
        elif not self._hover:
            self._hover = True
            self.update()

    def mouseReleaseEvent(self, event):
        if not self._dragging:
            return
        self._dragging = False
        v = self._preview if self._preview is not None else self._value
        self._preview = None
        self.update()
        self.committed.emit(int(v))

    def leaveEvent(self, event):
        if self._hover:
            self._hover = False
            self.update()

    # ---------- 绘制 ----------
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        cy = h / 2.0
        top = cy - self.BAR_H / 2.0

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#F1EFE8"))
        p.drawRoundedRect(QRectF(0, top, w, self.BAR_H), 4, 4)

        v = self.value()
        scale = max(self._target, v, 1)
        fw = w * min(1.0, v / scale)
        if fw > 0:
            p.setBrush(QColor("#8CC56B") if self._dragging else QColor("#70AD47"))
            p.drawRoundedRect(QRectF(0, top, max(fw, self.BAR_H), self.BAR_H), 4, 4)

        if scale > self._target:                     # 超额：标出目标位置
            tx = w * self._target / scale
            p.setPen(QPen(QColor("#FFFFFF"), 1.6))
            p.drawLine(QPointF(tx, top + 1.5), QPointF(tx, top + self.BAR_H - 1.5))

        if self._draggable and (self._hover or self._dragging):
            hx = min(w - 6.0, max(6.0, fw))
            p.setPen(QPen(QColor("#548235"), 2))
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(QPointF(hx, cy), 5, 5)
        p.end()


class DragBubble(QWidget):
    """拖动进度条时浮在把手上方的数值气泡。

    ADBar 只有 12px 高，画在自己身上会被行高裁掉，也会被相邻控件压住，
    所以做成顶层 ToolTip 小窗：置顶、不抢焦点、不吃鼠标事件。
    """

    def __init__(self):
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._text = ""
        f = self.font()
        f.setPointSize(9)
        f.setBold(True)
        self.setFont(f)

    def show_at(self, text: str, anchor: QPoint):
        """anchor 是把手所在的全局坐标；气泡底边贴着它往上浮。"""
        self._text = text
        fm = self.fontMetrics()
        w = fm.horizontalAdvance(text) + 24
        h = fm.height() + 13
        self.resize(w, h)
        x = anchor.x() - w // 2
        scr = self.screen() or QApplication.primaryScreen()
        if scr is not None:                       # 贴边时别把气泡推出屏幕
            geo = scr.availableGeometry()
            x = max(geo.left() + 4, min(x, geo.right() - w - 4))
        self.move(x, anchor.y() - h - 6)
        self.update()
        if not self.isVisible():
            self.show()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        body = QRectF(0, 0, w, h - 5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(58, 58, 54, 236))
        p.drawRoundedRect(body, 7, 7)
        # 小三角指向把手
        p.drawPolygon(QPolygonF([QPointF(w / 2 - 5, h - 6),
                                QPointF(w / 2 + 5, h - 6),
                                QPointF(w / 2, h)]))
        p.setPen(QColor("#FFFFFF"))
        p.drawText(body, Qt.AlignmentFlag.AlignCenter, self._text)
        p.end()


class ADBar(QWidget):
    """可拖动的自绘进度条。

    横轴对应 0 ~ 2 倍目标：满宽 = 200%，中间刻度线 = 100% 达标。
    这样超额的日子也能把值画出来，并且能往回拖。
    """

    changed = Signal(float)          # 松手时发出倍率（0~2）
    previewed = Signal(float)        # 拖动中实时发出，供右侧数字跟手

    SPAN = 2.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(12)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("按住左右拖动可直接改今天的数值")
        self._v = 0.0
        self._target = 1
        self._step = 1
        self._unit = ""
        self._drag = False
        self._bubble = None
        self._anim = QPropertyAnimation(self, b"value", self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    # ---- 数值属性 ----
    def _get(self):
        return self._v

    def _set(self, v):
        self._v = max(0.0, min(self.SPAN, float(v)))
        self.update()

    value = Property(float, _get, _set)

    def set_scale(self, target, step):
        self._target = max(1, int(target))
        self._step = max(1, int(step))

    def set_unit(self, unit: str):
        self._unit = unit or ""

    def is_dragging(self) -> bool:
        return self._drag

    def _abs(self) -> int:
        """当前倍率换算回绝对值，按步长对齐。"""
        return int(round(self._v * self._target / self._step)) * self._step

    def _thumb_x(self) -> float:
        """把手的横坐标，夹在两端圆角之内。"""
        w, h = self.width(), self.height()
        if self._v <= 0.001:
            return h / 2
        return max(h / 2, min(w - h / 2, w * min(self._v / self.SPAN, 1.0)))

    def _sync_bubble(self):
        if self._bubble is None:
            self._bubble = DragBubble()
        text = f"{self._abs()} {self._unit}".strip()
        self._bubble.show_at(text, self.mapToGlobal(QPoint(int(self._thumb_x()), 0)))

    def _hide_bubble(self):
        if self._bubble is not None and self._bubble.isVisible():
            self._bubble.hide()

    def animate_to(self, v):
        v = max(0.0, min(self.SPAN, float(v)))
        if abs(v - self._v) < 0.001:
            return
        self._anim.stop()
        self._anim.setStartValue(self._v)
        self._anim.setEndValue(v)
        self._anim.start()

    def _snap(self, ratio):
        """先换算成绝对值再按步长取整，避免秒数被拖出 37 这种数。"""
        raw = ratio * self._target
        raw = round(raw / self._step) * self._step
        return max(0.0, min(self.SPAN, raw / self._target))

    # ---- 拖动 ----
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = True
            self._anim.stop()
            self._from_x(event.position().x())
            self._sync_bubble()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag:
            self._from_x(event.position().x())
            event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag:
            self._drag = False
            self._hide_bubble()
            self.changed.emit(self._v)
            event.accept()

    def _from_x(self, x):
        old = self._v
        self.value = self._snap(max(0.0, min(1.0, x / max(1, self.width()))) * self.SPAN)
        if self._drag:
            self._sync_bubble()
            if abs(self._v - old) > 1e-9:
                self.previewed.emit(self._v)

    def hideEvent(self, event):
        self._hide_bubble()
        super().hideEvent(event)

    # ---- 绘制 ----
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        r = h / 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#F1EFE8"))
        p.drawRoundedRect(QRectF(0, 0, w, h), r, r)
        if self._v > 0.001:
            fw = max(float(h), w * min(self._v / self.SPAN, 1.0))
            p.setBrush(QColor("#548235") if self._v >= 1 else QColor("#70AD47"))
            p.drawRoundedRect(QRectF(0, 0, fw, h), r, r)
        # 100% 刻度线：满宽对应 200%，所以落在中间
        gx = w / 2
        p.setPen(QPen(QColor("#FFFFFF"), 1))
        p.drawLine(int(gx), 1, int(gx), int(h - 1))
        # 拖动时露出把手，和气泡一起做精准定位
        if self._drag:
            p.setPen(QPen(QColor("#FFFFFF"), 2))
            p.setBrush(QColor("#548235"))
            p.drawEllipse(QPointF(self._thumb_x(), h / 2), 4.5, 4.5)
        p.end()


class TodayTab(QWidget):
    changed = Signal()

    def __init__(self, store, cfg, parent=None):
        super().__init__(parent)
        self.store, self.cfg = store, cfg
        self.bars = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        self.head = QLabel()
        self.head.setStyleSheet("font-size:15px;font-weight:500;color:#1A1A1A;")
        lay.addWidget(self.head)

        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(7)
        self.grid.setColumnStretch(0, 0)      # 标签按内容宽
        self.grid.setColumnStretch(1, 1)      # 进度条吃掉剩余宽度，拖动才够细
        self.grid.setColumnStretch(2, 0)
        lay.addLayout(self.grid)
        self._build_rows()

        score_row = QHBoxLayout()
        tip = QLabel("颈肩自评")
        tip.setStyleSheet("font-size:12px;color:#5F5E5A;")
        score_row.addWidget(tip)
        self.score_group = QButtonGroup(self)
        self.score_group.setExclusive(True)
        for n in range(1, 6):
            b = QPushButton(str(n))
            b.setCheckable(True)
            b.setFixedSize(30, 26)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{border:1px solid #D3D1C7;border-radius:6px;background:#FFFFFF;}"
                "QPushButton:checked{background:#E2EFDA;border-color:#70AD47;font-weight:500;}")
            self.score_group.addButton(b, n)
            score_row.addWidget(b)
        score_row.addStretch(1)
        lay.addLayout(score_row)
        self.score_group.idClicked.connect(self._on_score)

        self.hint = QLabel(HINT_TEXT)
        self.hint.setStyleSheet("font-size:11px;color:#8A8880;")
        lay.addWidget(self.hint)

        head_row = QHBoxLayout()
        list_head = QLabel("今日已做")
        list_head.setStyleSheet("font-size:12px;color:#5F5E5A;")
        self.sync_note = QLabel("拖动产生的修正会标成「修正」，不计入起身次数")
        self.sync_note.setStyleSheet("font-size:11px;color:#8A8880;")
        head_row.addWidget(list_head)
        head_row.addWidget(self.sync_note)
        head_row.addStretch(1)
        lay.addLayout(head_row)

        self.listw = QListWidget()
        self.listw.setStyleSheet("QListWidget{border:1px solid #E5E3DC;border-radius:8px;"
                                 "font-size:12px;}")
        self.listw.itemDoubleClicked.connect(lambda it: self._show_detail(it))
        lay.addWidget(self.listw, 1)

        bottom = QHBoxLayout()
        b_add = QPushButton("补记一条")
        b_del = QPushButton("删除选中")
        for b in (b_add, b_del):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet("QPushButton{border:1px solid #70AD47;border-radius:8px;"
                            "padding:6px 12px;background:#E2EFDA;font-size:12px;}")
        b_add.clicked.connect(self._add)
        b_del.clicked.connect(self._delete)
        bottom.addWidget(b_add)
        bottom.addWidget(b_del)
        bottom.addStretch(1)
        b_quit = QPushButton("退出程序")
        b_quit.setCursor(Qt.CursorShape.PointingHandCursor)
        b_quit.setStyleSheet("QPushButton{border:1px solid #D3D1C7;border-radius:8px;"
                             "padding:6px 12px;background:#FFFFFF;font-size:12px;color:#5F5E5A;}")
        b_quit.clicked.connect(lambda: QApplication.instance().quit())
        bottom.addWidget(b_quit)
        lay.addLayout(bottom)

        # 打开期间每 3 秒刷一次数值，别让它看起来是死的
        self._timer = QTimer(self)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(self._refresh_progress)

        self.refresh()

    # ---------- 行构造 ----------
    def _active_rows(self):
        """今日目标：动作库里勾进来的动作，按动作库顺序排。"""
        return [(code, ex_mod.goal_label(code)) for code in ex_mod.EXERCISE_ORDER
                if code in self.cfg.goal_codes]

    def _build_rows(self):
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        self.bars = {}
        for i, (key, label) in enumerate(self._active_rows()):
            name = QLabel(label)
            name.setStyleSheet("font-size:12px;color:#5F5E5A;")
            bar = ADBar()
            bar.set_scale(self.cfg.target(key), ex_mod.goal_step(key))
            bar.set_unit(ex_mod.goal_unit(key))
            bar.changed.connect(lambda ratio, k=key: self._on_drag(k, ratio))
            bar.previewed.connect(lambda ratio, k=key: self._on_preview(k, ratio))
            val = QLabel("0")
            val.setFixedWidth(88)
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            val.setStyleSheet("font-size:12px;color:#1A1A1A;")
            self.grid.addWidget(name, i, 0)
            self.grid.addWidget(bar, i, 1)
            self.grid.addWidget(val, i, 2)
            self.bars[key] = (bar, val)

    def rebuild(self):
        """设置里改了勾选项后重建行。"""
        self._build_rows()
        self.refresh()

    # ---------- 刷新 ----------
    def refresh(self):
        self._refresh_progress()
        self._refresh_list()

    def _refresh_progress(self):
        day = date.today().isoformat()
        vals = self.store.values(day)
        targets = self.cfg.active_targets()
        pct = int(self.store.completion(day, targets) * 100)
        info = self.store.get_self(day)
        score = info.get("score")
        head = f"{day} · 主目标达成 {pct}%"
        if score:
            head += f" · 自评 {score}/5"
        self.head.setText(head)

        for key, _ in self._active_rows():
            if key not in self.bars:
                continue
            bar, val = self.bars[key]
            if bar.is_dragging():
                continue                 # 拖动中别让 3 秒定时器把数值拽回去
            got = vals.get(key, 0)
            target = max(1, int(targets.get(key, 1)))
            bar.set_scale(target, ex_mod.goal_step(key))
            bar.animate_to(got / target)
            val.setText(f"{got} / {target}")

        btn = self.score_group.button(score or 0)
        for b in self.score_group.buttons():
            b.setChecked(b is btn)

    def _on_drag(self, key, ratio):
        target = self.cfg.active_targets().get(key)
        if not target:
            return
        self.store.adjust_code(key, int(round(ratio * target)))
        self.refresh()
        self.changed.emit()

    def _on_preview(self, key, ratio):
        """拖动中的实时预览：只改右侧数字，不写库。"""
        if key not in self.bars:
            return
        target = self.cfg.active_targets().get(key)
        if not target:
            return
        self.bars[key][1].setText(f"{int(round(ratio * target))} / {target}")

    def _refresh_list(self):
        self.listw.clear()
        rows = self.store.sessions(date.today().isoformat())
        for r in rows:
            ex = ex_mod.by_code(r["exercise"])
            name = ex.name if ex else r["exercise"]
            clock = (r["ts"] or "")[11:16]
            if r["source"] == "drag":
                # 拖动是「修正」而不是一次起身，列表里单列并加标记
                if ex is None:
                    amt = ""
                elif ex.kind == ex_mod.SR:
                    amt = f"{r['sets']:+d} 组"
                elif ex.kind == ex_mod.R:
                    amt = f"{r['reps']:+d} 次"
                else:
                    amt = f"改为 {r['seconds']} 秒"
                item = QListWidgetItem(f"{clock}   修正 · {name}   {amt}")
                item.setForeground(QColor("#8A8880"))
            else:
                amt = ex_mod.amount_text(ex, r["sets"], r["reps"], r["seconds"]) if ex else ""
                item = QListWidgetItem(f"{clock}   {name}   {amt}")
            item.setData(Qt.ItemDataRole.UserRole, r["id"])
            item.setData(Qt.ItemDataRole.UserRole + 1, r["exercise"])
            self.listw.addItem(item)

    # ---------- 交互 ----------
    def _on_score(self, score: int):
        self.store.set_self(date.today().isoformat(), score=score)
        self._refresh_progress()
        self.changed.emit()
        self.hint.setText(f"已记录：{score} 分（{SCORE_LABEL[score]}），不计入完成率")
        self.hint.setStyleSheet("font-size:11px;color:#548235;")
        QTimer.singleShot(2600, self._reset_hint)

    def _reset_hint(self):
        self.hint.setText(HINT_TEXT)
        self.hint.setStyleSheet("font-size:11px;color:#8A8880;")

    def _add(self):
        data = RecordDialog.ask(self)
        if data:
            self.store.add_session(source="manual", **data)
            self.refresh()
            self.changed.emit()

    def _delete(self):
        item = self.listw.currentItem()
        if not item:
            return
        self.store.delete_session(item.data(Qt.ItemDataRole.UserRole))
        self.refresh()
        self.changed.emit()

    def _show_detail(self, item):
        code = item.data(Qt.ItemDataRole.UserRole + 1)
        ActionDialog(ex_mod.by_code(code), self).exec()

    def showEvent(self, event):
        self.refresh()
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)


class HistoryTab(QWidget):
    def __init__(self, store, cfg, parent=None):
        super().__init__(parent)
        self.store, self.cfg = store, cfg
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        self.summary = QLabel()
        self.summary.setStyleSheet("font-size:13px;color:#1A1A1A;")
        lay.addWidget(self.summary)

        row = QHBoxLayout()
        self.combo = QComboBox()
        self.combo.addItem("最近 14 天", 14)
        self.combo.addItem("最近 30 天", 30)
        self.combo.addItem("最近 90 天", 90)
        self.combo.currentIndexChanged.connect(lambda _: self.refresh())
        self.view = QComboBox()
        self.view.addItem("折线图 · 分指标", "line")
        self.view.addItem("柱状图 · 综合", "bar")
        self.view.currentIndexChanged.connect(lambda _: self.refresh())
        row.addWidget(QLabel("范围"))
        row.addWidget(self.combo)
        row.addSpacing(12)
        row.addWidget(QLabel("视图"))
        row.addWidget(self.view)
        row.addStretch(1)
        lay.addLayout(row)

        self.chart = AchieveChart()
        lay.addWidget(self.chart, 1)

        self.tip = QLabel("纵轴为达标组数：各项 ÷ 当日目标，1.0 即达标；实测值把鼠标移到图上查看")
        self.tip.setStyleSheet("font-size:11px;color:#8A8880;")
        lay.addWidget(self.tip)

        self.refresh()

    def refresh(self):
        days = self.combo.currentData() or 14
        rows = self.store.history(days, self.cfg.active_targets(), self.cfg.getup_target)
        done = len(rows)
        avg = sum(r["completion"] for r in rows) / done if done else 0.0
        streak = self.store.streak(self.cfg.active_targets(), self.cfg.getup_target)
        self.summary.setText(
            f"近 {days} 天有记录 {done} 天 · 平均达成 {int(avg * 100)}% · 连续达标 {streak} 天")

        # 补齐空白日：时间轴要连续，没记录的那天就是 0
        by_day = {r["day"]: r for r in rows}
        start = date.today() - timedelta(days=days - 1)
        blank_metrics = {k: 0 for k in ex_mod.REPORT_COLUMNS}
        dense = []
        for k in range(days):
            d = (start + timedelta(days=k)).isoformat()
            dense.append(by_day.get(d, {
                "day": d, "count": 0, "score": None,
                "metrics": dict(blank_metrics), "completion": 0.0, "getup_ok": False,
            }))
        self.chart.set_data(dense, self.cfg, self.view.currentData() or "line")

    def showEvent(self, event):
        self.refresh()
        super().showEvent(event)


class LibraryTab(QWidget):
    """动作库：选中动作看详情，并可就地把它纳入/移出今日目标。"""

    changed = Signal()

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(12)

        self.listw = QListWidget()
        self.listw.setFixedWidth(186)
        self.listw.setStyleSheet("QListWidget{border:1px solid #E5E3DC;border-radius:8px;"
                                 "font-size:12px;}")
        for ex in ex_mod.EXERCISES:
            item = QListWidgetItem(self._item_text(ex))
            item.setData(Qt.ItemDataRole.UserRole, ex.code)
            item.setSizeHint(QSize(0, 38))      # 两行文字，行高要够
            self.listw.addItem(item)
        self.listw.currentRowChanged.connect(self._show)
        lay.addWidget(self.listw)

        right = QVBoxLayout()
        right.setSpacing(6)
        hint = QLabel("★ = 已纳入今日目标，☆ = 未纳入；13 个动作都能加，点一下即时生效，"
                      "今日页和设置页跟着变")
        hint.setStyleSheet("font-size:11px;color:#8A8880;")
        hint.setWordWrap(True)
        right.addWidget(hint)

        self.toggle = QCheckBox("纳入今日目标")
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle.setStyleSheet("font-size:12px;color:#1A1A1A;")
        self.toggle.toggled.connect(self._on_toggle)
        right.addWidget(self.toggle)

        self.box = QTextBrowser()
        self.box.setStyleSheet("QTextBrowser{border:1px solid #E5E3DC;border-radius:8px;"
                               "background:#FFFFFF;padding:8px;}")
        right.addWidget(self.box, 1)
        lay.addLayout(right, 1)

        self.listw.setCurrentRow(0)

    def _item_text(self, ex) -> str:
        mark = "  ★" if ex.code in self.cfg.goal_codes else "  ☆"
        return f"{ex.name}{mark}\n{ex.stealth}隐蔽"

    def sync(self):
        """外部（设置页）改了勾选后，星标和开关状态跟着刷新。"""
        self._refresh_marks()
        if self.listw.currentRow() >= 0:
            self._show(self.listw.currentRow())

    def _refresh_marks(self):
        for i, ex in enumerate(ex_mod.EXERCISES):
            if i < self.listw.count():
                self.listw.item(i).setText(self._item_text(ex))

    def _current(self):
        item = self.listw.currentItem()
        return ex_mod.by_code(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def _show(self, row):
        if row < 0:
            return
        ex = self._current()
        self.box.setHtml(action_html(ex))
        self.toggle.setVisible(bool(ex))
        if ex:
            self.toggle.blockSignals(True)
            self.toggle.setText(f"纳入今日目标（{ex_mod.goal_label(ex.code)}）")
            self.toggle.setChecked(ex.code in self.cfg.goal_codes)
            self.toggle.blockSignals(False)

    def _on_toggle(self, on):
        ex = self._current()
        if not ex:
            return
        if not self.cfg.set_goal(ex.code, on):
            # 只剩一项时不允许取消，把勾去掉再弹回来
            self.toggle.blockSignals(True)
            self.toggle.setChecked(True)
            self.toggle.blockSignals(False)
            return
        self.cfg.save()
        self._refresh_marks()
        self._show(self.listw.currentRow())
        self.changed.emit()


class SettingsTab(QWidget):
    saved = Signal()

    # 常用动作沿用历史取值范围（键是动作 code）；其余按单位给通用区间
    RANGES = {"squat": (1, 20, " 组"), "wall_sit": (10, 600, " 秒"),
              "core_brace": (10, 600, " 秒"), "calf_raise": (5, 500, " 次"),
              "scap_retract": (1, 200, " 次")}

    @classmethod
    def _range_for(cls, code: str):
        if code in cls.RANGES:
            return cls.RANGES[code]
        field = ex_mod.goal_field(code)[0]
        if field == "seconds":
            return (5, 600, " 秒")
        if field == "reps":
            return (1, 500, " 次")
        return (1, 30, " 组")

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.target_spins = {}

        form = QFormLayout()
        form.setContentsMargins(18, 12, 18, 12)
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)

        def section(text):
            lab = QLabel(text)
            lab.setStyleSheet("font-size:12px;color:#5F5E5A;padding-top:6px;")
            form.addRow(lab)

        def time_edit():
            w = QTimeEdit()
            w.setDisplayFormat("HH:mm")
            w.setMinimumWidth(132)      # 太窄会把 HH:mm 挤掉
            w.setFixedHeight(26)
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            return w

        section("今日目标（只列已纳入的动作，增减去「动作库」）")
        self.sp_getup = QSpinBox()
        self.sp_getup.setRange(1, 20)
        self.sp_getup.setSuffix(" 次/天")
        self.sp_getup.setFixedWidth(120)
        form.addRow("起身次数", self.sp_getup)

        # 目标行随「动作库」的勾选动态重建，只显示已纳入的动作
        self.goal_holder = QWidget()
        self.goal_form = QFormLayout(self.goal_holder)
        self.goal_form.setContentsMargins(0, 0, 0, 0)
        self.goal_form.setHorizontalSpacing(10)
        self.goal_form.setVerticalSpacing(6)
        self.goal_form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        form.addRow(self.goal_holder)

        self.goal_empty = QLabel("还没有纳入任何动作——去「动作库」点 ☆ 加入。")
        self.goal_empty.setStyleSheet("font-size:11px;color:#8A8880;")
        self.goal_empty.setWordWrap(True)
        form.addRow(self.goal_empty)

        section("提醒")
        self.sp_interval = QSpinBox()
        self.sp_interval.setRange(5, 180)
        self.sp_interval.setSuffix(" 分钟")
        self.sp_interval.setFixedWidth(120)
        self.sp_snooze = QSpinBox()
        self.sp_snooze.setRange(1, 60)
        self.sp_snooze.setSuffix(" 分钟")
        self.sp_snooze.setFixedWidth(120)
        form.addRow("提醒间隔", self.sp_interval)
        form.addRow("稍后时长", self.sp_snooze)

        section("提醒时段（时段外不提醒）")
        self.t_work_start = time_edit()
        self.t_work_end = time_edit()
        form.addRow("上班", self.t_work_start)
        form.addRow("下班", self.t_work_end)

        self.cb_weekdays = QCheckBox("只在周一至周五提醒")
        self.cb_weekdays.setCursor(Qt.CursorShape.PointingHandCursor)
        form.addRow(self.cb_weekdays)

        self.t_lunch_start = time_edit()
        self.t_lunch_end = time_edit()
        form.addRow("午休起", self.t_lunch_start)
        form.addRow("午休止", self.t_lunch_end)

        self.t_overtime = time_edit()
        form.addRow("加班放行到", self.t_overtime)

        note = QLabel("上下班两端设成同一时刻＝全天提醒；午休两端相同＝取消午休。")
        note.setStyleSheet("font-size:11px;color:#8A8880;")
        note.setWordWrap(True)
        form.addRow(note)

        row = QHBoxLayout()
        b_save = QPushButton("立即保存")
        b_reset = QPushButton("恢复默认")
        for b in (b_save, b_reset):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        b_save.setStyleSheet("QPushButton{border:1px solid #70AD47;border-radius:8px;"
                             "padding:7px 20px;background:#E2EFDA;font-size:12px;}")
        b_reset.setStyleSheet("QPushButton{border:1px solid #D3D1C7;border-radius:8px;"
                              "padding:7px 14px;background:#FFFFFF;font-size:12px;color:#5F5E5A;}")
        b_save.clicked.connect(self._save)
        b_reset.clicked.connect(self._reset)
        row.addWidget(b_save)
        row.addWidget(b_reset)
        row.addStretch(1)
        form.addRow(row)

        self.tip = QLabel("")
        self.tip.setStyleSheet("font-size:11px;color:#548235;")
        form.addRow(self.tip)

        # 改动即保存：勾选/调数值后不用再点保存，避免「设完就关」丢失
        self._loading = False
        self._pending = QTimer(self)
        self._pending.setSingleShot(True)
        self._pending.setInterval(280)
        self._pending.timeout.connect(self._save)
        self.sp_getup.valueChanged.connect(self._schedule)
        self.sp_interval.valueChanged.connect(self._schedule)
        self.sp_snooze.valueChanged.connect(self._schedule)
        self.cb_weekdays.toggled.connect(self._schedule)
        for w in (self.t_work_start, self.t_work_end, self.t_lunch_start,
                  self.t_lunch_end, self.t_overtime):
            w.timeChanged.connect(self._schedule)

        # 动作全加进来时目标行会很多，套一层滚动区，别把窗口撑到屏幕外
        holder = QWidget()
        holder.setLayout(form)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(holder)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        self._load()

    def _schedule(self, *_):
        if not self._loading:
            self._pending.start()

    def _rebuild_goals(self):
        """按 cfg.goal_codes 重建目标行：设置页只显示已纳入的动作。"""
        while self.goal_form.count():
            item = self.goal_form.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        self.target_spins = {}
        codes = [c for c in ex_mod.EXERCISE_ORDER if c in self.cfg.goal_codes]
        self.goal_empty.setVisible(not codes)
        for code in codes:
            lo, hi, suffix = self._range_for(code)
            sp = QSpinBox()
            sp.setRange(lo, hi)
            sp.setSuffix(suffix)
            sp.setFixedWidth(110)
            sp.setValue(self.cfg.target(code))
            sp.valueChanged.connect(self._schedule)
            lab = QLabel(ex_mod.goal_label(code))
            lab.setStyleSheet("font-size:12px;color:#1A1A1A;")
            self.goal_form.addRow(lab, sp)
            self.target_spins[code] = sp

    def _load(self):
        self._loading = True
        c = self.cfg
        self.sp_getup.setValue(int(c.getup_target))
        self._rebuild_goals()
        self.sp_interval.setValue(int(c.interval_min))
        self.sp_snooze.setValue(int(c.snooze_min))
        self.t_work_start.setTime(QTime.fromString(c.work_start, "HH:mm"))
        self.t_work_end.setTime(QTime.fromString(c.work_end, "HH:mm"))
        self.cb_weekdays.setChecked(bool(c.weekdays_only))
        self.t_lunch_start.setTime(QTime.fromString(c.quiet_start, "HH:mm"))
        self.t_lunch_end.setTime(QTime.fromString(c.quiet_end, "HH:mm"))
        self.t_overtime.setTime(QTime.fromString(c.overtime_until, "HH:mm"))
        self._loading = False

    def _save(self):
        c = self.cfg
        if self.target_spins:
            # 只更新当前显示的目标行，未纳入动作的数值原样保留
            c.targets = {**c.targets,
                         **{code: sp.value() for code, sp in self.target_spins.items()}}
        c.getup_target = self.sp_getup.value()
        c.interval_min = self.sp_interval.value()
        c.snooze_min = self.sp_snooze.value()
        c.work_start = self.t_work_start.time().toString("HH:mm")
        c.work_end = self.t_work_end.time().toString("HH:mm")
        c.weekdays_only = self.cb_weekdays.isChecked()
        c.quiet_start = self.t_lunch_start.time().toString("HH:mm")
        c.quiet_end = self.t_lunch_end.time().toString("HH:mm")
        c.overtime_until = self.t_overtime.time().toString("HH:mm")
        c.save()
        self.tip.setStyleSheet("font-size:11px;color:#548235;")
        self.tip.setText(f"已保存：{c.work_start}–{c.work_end}"
                         + ("，仅工作日" if c.weekdays_only else "")
                         + f"，午休 {c.quiet_start}–{c.quiet_end}"
                         + f"；今日统计 {len(c.active_targets())} 项。")
        self.saved.emit()

    def _reset(self):
        c = self.cfg
        d = type(c)()
        c.targets = dict(d.targets)
        c.goal_codes = list(d.goal_codes)
        c.getup_target = d.getup_target
        c.interval_min = d.interval_min
        c.snooze_min = d.snooze_min
        c.work_start, c.work_end = d.work_start, d.work_end
        c.weekdays_only = d.weekdays_only
        c.quiet_start, c.quiet_end = d.quiet_start, d.quiet_end
        c.overtime_until = d.overtime_until
        c.save()
        self._load()
        self.tip.setStyleSheet("font-size:11px;color:#548235;")
        self.tip.setText("已恢复默认。")
        self.saved.emit()


class MainWindow(QWidget):
    changed = Signal()
    settings_changed = Signal()

    def __init__(self, store, cfg, parent=None):
        super().__init__(parent)
        self.store, self.cfg = store, cfg
        self.setWindowTitle("工位微动")
        self.resize(600, 660)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("QTabWidget::pane{border:none;}")

        self.today = TodayTab(store, cfg)
        self.history = HistoryTab(store, cfg)
        self.library = LibraryTab(cfg)
        self.settings = SettingsTab(cfg)

        self.tabs.addTab(self.today, "今日")
        self.tabs.addTab(self.history, "历史")
        self.tabs.addTab(self.library, "动作库")
        self.tabs.addTab(self.settings, "设置")
        lay.addWidget(self.tabs)

        self.today.changed.connect(self._on_changed)
        self.settings.saved.connect(self._on_settings)
        self.library.changed.connect(self._on_library_changed)
        self.tabs.currentChanged.connect(self._on_tab)

    def _on_tab(self, index):
        w = self.tabs.widget(index)
        if hasattr(w, "refresh"):
            w.refresh()

    def _on_changed(self):
        self.history.refresh()
        self.changed.emit()

    def _on_settings(self):
        self.library.sync()            # 设置页改了勾选，动作库星标跟着变
        self.today.rebuild()
        self.history.refresh()
        self.settings_changed.emit()

    def _on_library_changed(self):
        self.settings._load()          # 动作库改了勾选，设置页跟着回显
        self.today.rebuild()
        self.history.refresh()
        self.settings_changed.emit()
