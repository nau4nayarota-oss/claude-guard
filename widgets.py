"""Виджеты в стиле pxn1kx: монохром, глитч, рубленые углы. Цвета берутся из палитры P в момент отрисовки."""
import math
import random
import time
from collections import deque
from collections.abc import Callable

from PySide6.QtCore import (QEasingCurve, QElapsedTimer, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt,
                            QTimer, Signal)
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QGuiApplication, QLinearGradient, QPainter, QPainterPath,
                           QPen, QRegion)
from PySide6.QtWidgets import QAbstractButton, QBoxLayout, QHBoxLayout, QLabel, QMenu, QToolTip, QVBoxLayout, QWidget

from i18n import lang

THEMES = {
    "black": dict(bg="#000000", side="#050506", panel="#09090b", panel_hi="#111115", line="#1c1c21",
                  line_hi="#4a4a54", text="#ededf0", muted="#7a7a84", dim="#3a3a42", accent="#f4f4f6",
                  ink="#000000", red="#ff2340", red_soft="#ff5a6e", log_bg="#050506"),
    "graphite": dict(bg="#1b1b1f", side="#151518", panel="#24242a", panel_hi="#2c2c33", line="#33333a",
                     line_hi="#5c5c66", text="#ececf0", muted="#8e8e98", dim="#4c4c55", accent="#ececf0",
                     ink="#1b1b1f", red="#ff3352", red_soft="#ff6b7d", log_bg="#1f1f24"),
    "light": dict(bg="#f2f2f5", side="#e8e8ed", panel="#ffffff", panel_hi="#f6f6f9", line="#dedee4",
                  line_hi="#9a9aa6", text="#121216", muted="#6b6b76", dim="#c2c2cb", accent="#121216",
                  ink="#ffffff", red="#e0173a", red_soft="#e0173a", log_bg="#ffffff"),
}


class Palette:
    def __init__(self):
        self.name = ""
        self.set("black")

    def set(self, name: str) -> None:
        self.name = name if name in THEMES else "black"
        for k, v in THEMES[self.name].items():
            setattr(self, k, QColor(v))


P = Palette()
GLYPHS = "█▓▒░<>/\\#@$%&*+=?"


def font(kind: str = "display", pt: float = 10.0, weight=QFont.Normal, spacing: float = 0.0) -> QFont:
    f = QFont()
    f.setFamilies(["Bahnschrift", "Segoe UI"] if kind == "display" else ["Cascadia Mono", "Consolas"])
    f.setPointSizeF(pt)
    f.setWeight(weight)
    if spacing:
        f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


def mix(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(round(a.red() + (b.red() - a.red()) * t), round(a.green() + (b.green() - a.green()) * t),
                  round(a.blue() + (b.blue() - a.blue()) * t), round(a.alpha() + (b.alpha() - a.alpha()) * t))


def alpha(c: QColor, a: int) -> QColor:
    c = QColor(c)
    c.setAlpha(max(0, min(255, a)))
    return c


def rate_text(bps: float) -> str:
    return bytes_text(bps) + ("/с" if lang() == "ru" else "/s")


def bytes_text(n: float) -> str:
    units = ("Б", "КБ", "МБ", "ГБ") if lang() == "ru" else ("B", "KB", "MB", "GB")
    for i, unit in enumerate(units):
        if n < 1024 or i == len(units) - 1:
            return f"{n:.0f} {unit}" if i == 0 else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def chamfer(r: QRectF, c: float) -> QPainterPath:
    """Прямоугольник со срезанными верхним левым и нижним правым углами."""
    p = QPainterPath()
    p.moveTo(r.left() + c, r.top())
    p.lineTo(r.right(), r.top())
    p.lineTo(r.right(), r.bottom() - c)
    p.lineTo(r.right() - c, r.bottom())
    p.lineTo(r.left(), r.bottom())
    p.lineTo(r.left(), r.top() + c)
    p.closeSubpath()
    return p


def _visible(w: QWidget) -> bool:
    win = w.window()
    return w.isVisible() and win.isVisible() and not win.isMinimized()


class Ticker(QObject):
    """Один точный таймер на всё окно с частотой экрана. Раньше у каждой анимации был свой таймер на 30–40 мс
    (а у Qt-анимаций — 60 к/с при экране на 100 Гц): кадры приходили вразнобой, и движение дёргалось."""
    IDLE_MS = 250  # окно свёрнуто или в трее — кадры не нужны

    def __init__(self):
        super().__init__(QGuiApplication.instance())
        self._subs: dict[object, Callable[[], bool]] = {}
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self._frame)
        scr = QGuiApplication.primaryScreen()
        self.hz = min(max(scr.refreshRate() if scr else 60.0, 30.0), 144.0)
        self.frame_ms = max(6, round(1000 / self.hz))
        self.n = 0  # номер кадра — медленные анимации рисуются на каждом k-м, но в такт с остальными

    def due(self, fps: float) -> bool:
        """Пора ли рисовать анимации, которой хватает fps кадров: целый делитель частоты экрана — без рывков.
        Пока окно не в фокусе, на него не смотрят пристально — вдвое реже, вдвое меньше процессора."""
        if QGuiApplication.applicationState() != Qt.ApplicationActive:
            fps /= 2
        return self.n % max(1, round(self.hz / fps)) == 0

    def add(self, key: object, fn: Callable[[], bool]) -> None:
        """fn вызывается каждый кадр; вернула False — отписывается."""
        self._subs[key] = fn
        if not self._timer.isActive():
            self._timer.start(self.frame_ms)

    def remove(self, key: object) -> None:
        self._subs.pop(key, None)

    def _frame(self) -> None:
        exposed = any(w.isExposed() for w in QGuiApplication.topLevelWindows())
        want = self.frame_ms if exposed else self.IDLE_MS
        if self._timer.interval() != want:
            self._timer.setInterval(want)
        if not exposed:
            return
        self.n += 1
        for key, fn in list(self._subs.items()):
            try:
                keep = fn()
            except RuntimeError:  # виджет уже удалён: интерфейс пересобирается при смене языка и темы
                keep = False
            if not keep:
                self._subs.pop(key, None)
        if not self._subs:
            self._timer.stop()


_ticker: Ticker | None = None


def ticker() -> Ticker:
    global _ticker
    if _ticker is None:
        _ticker = Ticker()
    return _ticker


class Tween:
    """Плавный переход числа по общему тикеру — замена QVariantAnimation, чьи 60 к/с не совпадают с экраном."""

    def __init__(self, ms: int, curve: QEasingCurve.Type, on_value: Callable[[float], None]):
        self.ms = ms
        self.curve = QEasingCurve(curve)
        self.value = 0.0
        self._a = self._b = 0.0
        self._cb = on_value
        self._clock = QElapsedTimer()

    def to(self, target: float) -> None:
        self._a, self._b = self.value, target
        self._clock.start()
        ticker().add(self, self._frame)

    def set(self, v: float) -> None:
        ticker().remove(self)
        self.value = self._a = self._b = v
        self._cb(v)

    def _frame(self) -> bool:
        t = min(1.0, self._clock.nsecsElapsed() / 1e6 / self.ms)
        self.value = self._a + (self._b - self._a) * self.curve.valueForProgress(t)
        self._cb(self.value)
        return t < 1.0


class HoverMixin:
    """Плавное значение 0..1 при наведении — для подсветки рамок."""

    def _init_hover(self, ms: int = 220, curve: QEasingCurve.Type = QEasingCurve.OutCubic) -> None:
        self._hover = 0.0
        self._htween = Tween(ms, curve, self._on_hover)

    def _on_hover(self, v: float) -> None:
        self._hover = v
        self.update()

    def _hover_to(self, to: float) -> None:
        self._htween.to(to)

    def enterEvent(self, e):
        self._hover_to(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover_to(0.0)
        super().leaveEvent(e)


# --- иконки бокового меню ---

def draw_icon(p: QPainter, kind: str, c: QPointF, s: float, color: QColor) -> None:
    p.save()
    p.setPen(QPen(color, 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    x, y = c.x(), c.y()
    if kind == "home":  # щит
        path = QPainterPath(QPointF(x, y - s))
        path.lineTo(x + s * 0.85, y - s * 0.62)
        path.cubicTo(x + s * 0.85, y + s * 0.2, x + s * 0.45, y + s * 0.75, x, y + s)
        path.cubicTo(x - s * 0.45, y + s * 0.75, x - s * 0.85, y + s * 0.2, x - s * 0.85, y - s * 0.62)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(x - s * 0.32, y), QPointF(x - s * 0.05, y + s * 0.3))
        p.drawLine(QPointF(x - s * 0.05, y + s * 0.3), QPointF(x + s * 0.4, y - s * 0.25))
    elif kind == "stats":
        p.drawLine(QPointF(x - s, y + s * 0.85), QPointF(x + s, y + s * 0.85))
        pts = [QPointF(x - s * 0.9, y + s * 0.4), QPointF(x - s * 0.35, y - s * 0.1), QPointF(x + s * 0.1, y + s * 0.25),
               QPointF(x + s * 0.85, y - s * 0.7)]
        for a, b in zip(pts, pts[1:]):
            p.drawLine(a, b)
        p.setBrush(color)
        p.drawEllipse(pts[-1], 1.6, 1.6)
    elif kind == "logs":
        p.drawRoundedRect(QRectF(x - s, y - s * 0.8, 2 * s, 1.6 * s), 2.5, 2.5)
        p.drawLine(QPointF(x - s * 0.55, y - s * 0.3), QPointF(x - s * 0.2, y))
        p.drawLine(QPointF(x - s * 0.2, y), QPointF(x - s * 0.55, y + s * 0.3))
        p.drawLine(QPointF(x + s * 0.05, y + s * 0.32), QPointF(x + s * 0.55, y + s * 0.32))
    elif kind == "apps":  # сетка 2x2
        a = s * 0.42
        for dx in (-1, 1):
            for dy in (-1, 1):
                p.drawRoundedRect(QRectF(x + dx * (a * 1.15) - a * 0.95, y + dy * (a * 1.15) - a * 0.95,
                                         a * 1.9, a * 1.9), 2.2, 2.2)
    elif kind == "settings":  # шестерёнка
        p.drawEllipse(c, s * 0.32, s * 0.32)
        p.drawEllipse(c, s * 0.68, s * 0.68)
        p.setPen(QPen(color, 2.6, Qt.SolidLine, Qt.FlatCap))
        for i in range(8):
            a = i * math.pi / 4
            p.drawLine(QPointF(x + math.cos(a) * s * 0.68, y + math.sin(a) * s * 0.68),
                       QPointF(x + math.cos(a) * s * 0.98, y + math.sin(a) * s * 0.98))
    p.restore()


class NavButton(HoverMixin, QAbstractButton):
    def __init__(self, kind: str, tip: str):
        super().__init__()
        self._init_hover(180)
        self.kind = kind
        self.setCheckable(True)
        self.setToolTip(tip)
        self.setFixedSize(52, 48)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(4, 3, -4, -3)
        on = self.isChecked()
        if on or self._hover > 0.01:
            p.setPen(Qt.NoPen)
            p.setBrush(P.panel_hi if on else alpha(P.panel_hi, int(255 * self._hover)))
            p.drawRoundedRect(r, 6, 6)
        if on:
            p.setBrush(P.accent)
            p.drawRoundedRect(QRectF(0, r.center().y() - 9, 3, 18), 1.5, 1.5)
        col = P.text if on else mix(P.muted, P.text, self._hover)
        draw_icon(p, self.kind, QPointF(r.center()), 9.5, col)


# --- заголовок, кнопки ---

class GlitchTitle(QWidget):
    """Крупный заголовок состояния: при смене текст «расшифровывается» из мусорных символов."""

    def __init__(self):
        super().__init__()
        self.pt = 21.0
        self.setFixedHeight(42)
        self._text = self._shown = ""
        self.color = QColor(P.text)
        self._clock = QElapsedTimer()
        self._clock.start()
        self._t0 = 0
        self._dur = 1
        self._timer = QTimer(self, interval=33, timeout=self._step)

    def set_pt(self, pt: float) -> None:
        if pt != self.pt:
            self.pt = pt
            self.setFixedHeight(int(pt * 2))
            self.update()

    def set_text(self, text: str, color: QColor, animate: bool = True) -> None:
        changed = text != self._text
        self._text, self.color = text, QColor(color)
        if changed and animate:
            self.glitch(650)
        else:
            self._shown = text
            self.update()

    def glitch(self, ms: int) -> None:
        self._t0, self._dur = self._clock.elapsed(), max(1, ms)
        self._timer.start()

    def _progress(self) -> float:
        return min(1.0, (self._clock.elapsed() - self._t0) / self._dur)

    def _step(self) -> None:
        pr = self._progress()
        solved = int(len(self._text) * pr)
        self._shown = self._text[:solved] + "".join(
            " " if ch == " " else random.choice(GLYPHS) for ch in self._text[solved:])
        if pr >= 1:
            self._shown = self._text
            self._timer.stop()
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing)
        sp = self.pt / 3
        p.setFont(font("display", self.pt, QFont.Bold, sp))
        r = QRectF(self.rect()).translated(sp / 2, 0)  # letter-spacing добавляет хвост справа
        if self._timer.isActive():
            amp = 7 * (1 - self._progress()) + 1
            mode = QPainter.CompositionMode_Plus if P.bg.lightness() < 128 else QPainter.CompositionMode_Multiply
            p.setCompositionMode(mode)
            p.setPen(QColor(255, 25, 60, 190))
            p.drawText(r.translated(-amp + random.uniform(-1, 1), 0), Qt.AlignCenter, self._shown)
            p.setPen(QColor(30, 220, 255, 150))
            p.drawText(r.translated(amp, random.uniform(-1, 1)), Qt.AlignCenter, self._shown)
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setPen(self.color)
        p.drawText(r, Qt.AlignCenter, self._shown)


def _power_icon(p: QPainter, c: QPointF, r: float, color: QColor) -> None:
    p.setPen(QPen(color, 2.0, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), 120 * 16, 300 * 16)
    p.drawLine(QPointF(c.x(), c.y() - r - 1.5), QPointF(c.x(), c.y() - r * 0.15))


class GlitchButton(HoverMixin, QAbstractButton):
    """Большая кнопка: при наведении заливка с мягким краем проезжает слева направо и инвертирует содержимое;
    по рамке бегает блик, клик расходится волной, смена цвета (вкл/выкл) перетекает плавно."""
    FEATHER = 30.0   # ширина мягкого края заливки, px
    RUN_S = 4.2      # круг блика по рамке, с
    RIPPLE_MS = 620

    def __init__(self, text: str = ""):
        super().__init__()
        self._init_hover(400, QEasingCurve.InOutSine)
        self.setText(text)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(52)
        # углы закрашиваем фоном сами — Qt не перерисовывает под кнопкой страницу на каждом кадре блика
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.danger = False
        self._dang = Tween(360, QEasingCurve.InOutSine, lambda v: self.update())
        self._clock = QElapsedTimer()
        self._clock.start()
        self._ripples: list[tuple[QPointF, int]] = []
        self._jit = 0
        self._dx = 0.0
        self._jit_timer = QTimer(self, interval=30, timeout=self._jit_step)
        ticker().add(self, self._frame)

    def sizeHint(self) -> QSize:
        # без этого при выравнивании по центру layout отдаёт кнопке нулевую ширину
        return QSize(620, 52)

    def minimumSizeHint(self) -> QSize:
        return QSize(280, 52)

    def set_danger(self, on: bool) -> None:
        if on == self.danger:
            return
        self.danger = on
        if self.isVisible():
            self._dang.to(1.0 if on else 0.0)
        else:  # первый снимок при открытии окна — без перетекания
            self._dang.set(1.0 if on else 0.0)

    def _frame(self) -> bool:
        if ticker().due(50) and _visible(self):
            self.update()
        return True

    def mousePressEvent(self, e):
        self._ripples.append((QPointF(e.position()), self._clock.elapsed()))
        self._jit = 7
        self._jit_timer.start()
        super().mousePressEvent(e)

    def _jit_step(self) -> None:
        self._jit -= 1
        self._dx = random.uniform(-5, 5) if self._jit > 0 else 0.0
        if self._jit <= 0:
            self._jit_timer.stop()

    def _content(self, p: QPainter, r: QRectF, color: QColor, dx: float) -> None:
        sp = 4.5
        f = font("display", 11.5, QFont.DemiBold, sp)
        p.setFont(f)
        tw = QFontMetricsF(f).horizontalAdvance(self.text()) - sp
        x0 = r.center().x() - (30 + tw) / 2 + dx
        _power_icon(p, QPointF(x0 + 8, r.center().y() + 1), 7, color)
        p.setPen(color)
        p.drawText(QRectF(x0 + 30, r.top(), tw + sp + 4, r.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text())

    def _runner(self, p: QPainter, path: QPainterPath, acc: QColor, now: float) -> None:
        """Короткий светящийся отрезок обегает рамку: пунктир из одного штриха со сдвигом по времени."""
        k = 1.0 - self._hover
        if k <= 0.01:
            return
        length = path.length()
        seg = 70.0
        phase = (now / self.RUN_S) % 1.0
        for width, a in ((4.0, 45), (1.6, 230)):
            pen = QPen(alpha(acc, int(a * k)), width, Qt.CustomDashLine, Qt.RoundCap)
            pen.setDashPattern([seg / width, (length - seg) / width])
            pen.setDashOffset(-phase * length / width)
            p.setPen(pen)
            p.drawPath(path)

    def _ripple(self, p: QPainter, r: QRectF, ink: QColor, acc: QColor) -> None:
        now = self._clock.elapsed()
        self._ripples = [(c, t0) for c, t0 in self._ripples if now - t0 < self.RIPPLE_MS]
        col = ink if self._hover > 0.5 else acc
        p.setBrush(Qt.NoBrush)
        for c, t0 in self._ripples:
            t = (now - t0) / self.RIPPLE_MS
            e = 1 - (1 - t) ** 3
            rad = 8 + e * r.width() * 0.55
            p.setPen(QPen(alpha(col, int(170 * (1 - t) ** 2)), 2.0 * (1 - t) + 0.6))
            p.drawEllipse(c, rad, rad * 0.62)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        d = self._dang.value
        acc = mix(P.accent, P.red, d)
        ink = mix(P.ink, QColor("#ffffff"), d)
        p.fillRect(self.rect(), P.bg)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = chamfer(r, 13)
        p.fillPath(path, P.panel)
        # передний край заливки: от сплошного цвета к прозрачному на FEATHER px — движение читается плавным
        F = self.FEATHER
        edge = r.left() + (r.width() + F) * self._hover
        cut = edge - F / 2  # где содержимое переключается на инвертированный цвет
        p.save()
        p.setClipPath(path)
        if self._hover > 0.001:
            g = QLinearGradient(edge - F, 0, edge, 0)
            g.setColorAt(0, acc)
            g.setColorAt(1, alpha(acc, 0))
            p.fillRect(QRectF(r.left(), r.top(), edge - r.left(), r.height()), g)
        self._ripple(p, r, ink, acc)
        p.restore()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(acc, 1))
        p.drawPath(path)
        self._runner(p, path, acc, self._clock.elapsed() / 1000)
        p.setPen(QPen(alpha(acc, 120), 2))
        p.drawLine(QPointF(r.right() - 18, r.top() + 4), QPointF(r.right() - 4, r.top() + 4))
        p.drawLine(QPointF(r.left() + 4, r.bottom() - 4), QPointF(r.left() + 18, r.bottom() - 4))
        p.save()
        p.setClipRect(QRectF(cut, r.top(), r.right() - cut + 1, r.height()))
        self._content(p, r, acc, self._dx)
        p.restore()
        if cut > r.left():
            p.save()
            p.setClipRect(QRectF(r.left(), r.top(), cut - r.left(), r.height()))
            self._content(p, r, ink, self._dx)
            p.restore()


class SmallButton(HoverMixin, QAbstractButton):
    """Небольшая контурная кнопка для настроек и логов."""

    def __init__(self, text: str, danger: bool = False):
        super().__init__()
        self._init_hover(160)
        self.setText(text)
        self.danger = danger
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(30)
        self._f = font("mono", 7.8, QFont.Bold, 1.6)

    def sizeHint(self) -> QSize:
        return QSize(int(QFontMetricsF(self._f).horizontalAdvance(self.text())) + 30, 30)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        acc = P.red if self.danger else P.accent
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = chamfer(r, 7)
        p.fillPath(path, mix(P.panel_hi, acc, self._hover))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(mix(P.line_hi, acc, self._hover), 1))
        p.drawPath(path)
        p.setFont(self._f)
        p.setPen(mix(acc if self.danger else P.text, QColor("#ffffff") if self.danger else P.ink, self._hover))
        p.drawText(r.translated(0.8, 0), Qt.AlignCenter, self.text())


class IconButton(HoverMixin, QAbstractButton):
    """Квадратная кнопка-уголки для полноэкранного режима."""

    def __init__(self, tip: str):
        super().__init__()
        self._init_hover(160)
        self.setFixedSize(28, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        self.full = False

    def set_full(self, on: bool) -> None:
        self.full = on
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(mix(P.line, P.line_hi, self._hover), 1))
        p.setBrush(mix(P.panel, P.panel_hi, self._hover))
        p.drawPath(chamfer(r, 6))
        p.setPen(QPen(mix(P.muted, P.text, self._hover), 1.6, Qt.SolidLine, Qt.SquareCap))
        a, b, L = 8.5, 19.5, 4.0
        d = -L if self.full else L  # «развернуть» — уголки наружу, «свернуть» — внутрь
        for cx, cy, sx, sy in ((a, a, 1, 1), (b, a, -1, 1), (a, b, 1, -1), (b, b, -1, -1)):
            if self.full:
                cx, cy = cx + sx * L, cy + sy * L
            p.drawLine(QPointF(cx, cy), QPointF(cx + sx * d, cy))
            p.drawLine(QPointF(cx, cy), QPointF(cx, cy + sy * d))


# --- плитки и графики ---

class StatTile(HoverMixin, QWidget):
    """Плитка: подпись, значение, пояснение, индикатор."""

    def __init__(self, label: str):
        super().__init__()
        self._init_hover()
        self.setFixedHeight(74)
        self.label = label.upper()
        self.value = self.sub = ""
        self.value_color: QColor | None = None
        self.dot: QColor | None = None

    def set(self, value: str, sub: str = "", value_color: QColor | None = None, dot: QColor | None = None) -> None:
        self.value, self.sub, self.value_color, self.dot = value, sub, value_color, dot
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = chamfer(r, 10)
        p.fillPath(path, mix(P.panel, P.panel_hi, self._hover))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(mix(P.line, P.line_hi, self._hover), 1))
        p.drawPath(path)
        p.setFont(font("mono", 7.4, QFont.Normal, 2.2))
        p.setPen(P.muted)
        p.drawText(QPointF(r.left() + 14, r.top() + 20), self.label)
        if self.dot is not None:
            c = QPointF(r.right() - 16, r.top() + 16)
            p.setPen(Qt.NoPen)
            p.setBrush(alpha(self.dot, 45))
            p.drawEllipse(c, 6.5, 6.5)
            p.setBrush(self.dot)
            p.drawEllipse(c, 3, 3)
        vf = font("display", 13, QFont.DemiBold, 1.0)
        p.setFont(vf)
        p.setPen(self.value_color or P.text)
        p.drawText(QPointF(r.left() + 14, r.top() + 44),
                   QFontMetricsF(vf).elidedText(self.value, Qt.ElideRight, r.width() - 28))
        sf = font("mono", 7.8)
        p.setFont(sf)
        p.setPen(P.muted)
        p.drawText(QPointF(r.left() + 14, r.top() + 62),
                   QFontMetricsF(sf).elidedText(self.sub, Qt.ElideRight, r.width() - 28))


def _smooth(path: QPainterPath, pts: list[QPointF]) -> None:
    path.moveTo(pts[0])
    for a, b in zip(pts, pts[1:]):
        path.quadTo(a, QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2))
    path.lineTo(pts[-1])


class TrafficPanel(HoverMixin, QWidget):
    """Скорость по TUN слева, справа график, который плавно едет между замерами. Точки ставятся по времени
    замера, а не по номеру: замер, пришедший на 100 мс позже, больше не останавливает и не дёргает ленту."""
    MIN_WINDOW_S = 30.0  # пока данных мало, окно — по данным: иначе первые минуты всё сжато у правого края
    MIN_PX_PER_POINT = 2.5  # плотнее — линия превращается в частокол, поэтому усредняем по нескольку секунд

    def __init__(self, label: str, peak_word: str, n: int = 61, height: int = 112):
        super().__init__()
        self._init_hover()
        self.N = n
        self.label, self.peak_word = label, peak_word
        self.setFixedHeight(height)
        self.rx: deque = deque(maxlen=n)
        self.tx: deque = deque(maxlen=n)
        self.ts: deque = deque(maxlen=n)  # time.monotonic() каждого замера
        self.setAttribute(Qt.WA_OpaquePaintEvent)  # см. GlitchButton: фон под углами рисуем сами
        self.rx_text = self.tx_text = "—"
        self.sub = ""
        self._mx = 8192.0
        self._last_paint = time.monotonic()
        ticker().add(self, self._frame)

    def _frame(self) -> bool:
        if ticker().due(30) and _visible(self):
            self.update()
        return True

    def push(self, rx: float, tx: float, sub: str) -> None:
        self.rx.append(rx)
        self.tx.append(tx)
        self.ts.append(time.monotonic())
        self.rx_text, self.tx_text, self.sub = rate_text(rx), rate_text(tx), sub

    def _view(self, width: float, now: float) -> tuple[list[tuple[float, float, float]], float]:
        """Что рисовать: точки (время, rx, tx) и ширину окна в секундах."""
        max_w = float(self.N - 2)
        age = now - self.ts[0] if self.ts else 0.0
        window = max(min(max_w, self.MIN_WINDOW_S), min(max_w, age))
        k = max(1, math.ceil(self.MIN_PX_PER_POINT * window / max(width, 1.0)))  # секунд в одной точке
        rows = list(zip(self.ts, self.rx, self.tx))
        if k == 1:
            return rows, window
        # корзины привязаны к абсолютному времени, а не к началу данных — точки не «плавают» с новым замером
        buckets: dict[int, list] = {}
        for row in rows:
            buckets.setdefault(int(row[0] // k), []).append(row)
        out = [(sum(r[0] for r in b) / len(b), sum(r[1] for r in b) / len(b), sum(r[2] for r in b) / len(b))
               for _, b in sorted(buckets.items())]
        return out, window

    def _time_axis(self, p: QPainter, area: QRectF, window: float) -> None:
        """Подписи времени под графиком: едут вместе с ним, шаг под длину окна (минута — 15 с, 5 минут — минута)."""
        step = area.width() / window
        every = 15 if window <= 90 else 30 if window <= 200 else 60 if window <= 600 else 300
        fmt = "%H:%M:%S" if every < 60 else "%H:%M"
        now = time.time()  # тот же темп, что у точек графика (они по monotonic)
        f = font("mono", 6.8, QFont.Normal, 0.6)
        fm = QFontMetricsF(f)
        p.setFont(f)
        t = math.ceil((now - window) / every) * every
        while t <= now:
            x = area.right() - (now - t) * step
            p.setPen(QPen(P.line, 1, Qt.DotLine))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            label = time.strftime(fmt, time.localtime(t))
            w = fm.horizontalAdvance(label)
            if area.left() <= x - w / 2 and x + w / 2 <= area.right() + 6:
                p.setPen(P.muted)
                p.drawText(QRectF(x - w / 2 - 2, area.bottom() + 3, w + 4, 13), Qt.AlignCenter, label)
            t += every

    def _points(self, rows, col: int, area: QRectF, now: float, window: float) -> list[QPointF]:
        step = area.width() / window  # px на секунду
        pts = [QPointF(area.right() - (now - r[0]) * step, area.bottom() - min(1.0, r[col] / self._mx) * area.height())
               for r in rows]
        pts.append(QPointF(area.right(), pts[-1].y()))
        return pts

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), P.bg)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = chamfer(r, 10)
        p.fillPath(path, mix(P.panel, P.panel_hi, self._hover))

        p.setFont(font("mono", 7.4, QFont.Normal, 2.2))
        p.setPen(P.muted)
        p.drawText(QPointF(r.left() + 14, r.top() + 20), self.label)
        vf = font("display", 13, QFont.DemiBold, 0.6)
        p.setFont(vf)
        p.setPen(P.text)
        p.drawText(QPointF(r.left() + 14, r.top() + 45), f"↓ {self.rx_text}")
        p.setPen(P.red_soft)
        p.drawText(QPointF(r.left() + 14, r.top() + 67), f"↑ {self.tx_text}")
        p.setFont(font("mono", 7.8))
        p.setPen(P.muted)
        p.drawText(QPointF(r.left() + 14, r.top() + 87), self.sub)

        split = r.left() + 160
        # снизу место под подписи времени
        area = QRectF(split + 14, r.top() + 22, r.right() - split - 28, r.height() - 50)
        p.setPen(QPen(P.line, 1))
        p.drawLine(QPointF(split, r.top() + 14), QPointF(split, r.bottom() - 14))
        p.setPen(QPen(P.line, 1, Qt.DashLine))
        for i in range(4):
            y = area.top() + area.height() * i / 3
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
        now = time.monotonic()
        rows, window = self._view(area.width(), now)
        self._time_axis(p, area, window)
        dt, self._last_paint = min(0.25, now - self._last_paint), now

        if rows:
            seen = [r for r in rows if now - r[0] <= window + 3]
            target = max(max(r[1] for r in seen), max(r[2] for r in seen), 8192.0) * 1.25 if seen else 8192.0
            self._mx += (target - self._mx) * (1 - math.exp(-dt * 2.5))  # масштаб по высоте едет плавно
            raw_peak = max((max(a, b) for t, a, b in zip(self.ts, self.rx, self.tx) if now - t <= window), default=0)
            p.save()
            p.setClipRect(area.adjusted(0, -4, 0, 1))
            rx_pts = self._points(rows, 1, area, now, window)
            line = QPainterPath()
            _smooth(line, rx_pts)
            fill = QPainterPath(line)
            fill.lineTo(area.right(), area.bottom())
            fill.lineTo(rx_pts[0].x(), area.bottom())
            fill.closeSubpath()
            grad = QLinearGradient(0, area.top(), 0, area.bottom())
            grad.setColorAt(0, alpha(P.text, 55))
            grad.setColorAt(1, alpha(P.text, 0))
            p.fillPath(fill, grad)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(alpha(P.text, 210), 1.5))
            p.drawPath(line)
            tx_line = QPainterPath()
            tx_pts = self._points(rows, 2, area, now, window)
            _smooth(tx_line, tx_pts)
            p.setPen(QPen(alpha(P.red_soft, 200), 1.3))
            p.drawPath(tx_line)
            p.restore()
            p.setPen(Qt.NoPen)
            beat = 0.5 + 0.5 * math.sin(now * 3.6)  # концы линий дышат, как индикатор LIVE
            for pt, col in ((rx_pts[-1], P.text), (tx_pts[-1], P.red_soft)):
                p.setBrush(alpha(col, int(30 + 45 * beat)))
                p.drawEllipse(pt, 4.5 + 2.5 * beat, 4.5 + 2.5 * beat)
                p.setBrush(col)
                p.drawEllipse(pt, 2.2, 2.2)
            p.setFont(font("mono", 6.8, QFont.Normal, 1))
            p.setPen(P.muted)
            p.drawText(QRectF(area.left(), r.top() + 6, area.width(), 14), Qt.AlignRight | Qt.AlignVCenter,
                       f"{self.peak_word} {rate_text(raw_peak)}")  # настоящий пик, а не усреднённый

        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(mix(P.line, P.line_hi, self._hover), 1))
        p.drawPath(path)


class Chips(QWidget):
    """Список exe плашками; у запущенных пульсирует точка. Полный путь — во всплывающей подсказке."""

    H = 30.0

    def __init__(self):
        super().__init__()
        self.items: list[tuple[str, str, bool]] = []
        self._rects: list[QRectF] = []
        self._f = font("mono", 9, QFont.Normal, 0.2)
        self._hover_i = -1
        self.setMouseTracking(True)
        self._clock = QElapsedTimer()
        self._clock.start()
        ticker().add(self, self._pulse)

    def set_items(self, items: list[tuple[str, str, bool]]) -> None:
        if items != self.items:
            self.items = list(items)
            self._relayout()

    def _relayout(self) -> None:
        fm = QFontMetricsF(self._f)
        x = y = 0.0
        gap, width = 7.0, max(100, self.width())
        rects = []
        for text, _, _ in self.items:
            w = fm.horizontalAdvance(text) + 38
            if x > 0 and x + w > width:
                x, y = 0.0, y + self.H + gap
            rects.append(QRectF(x, y, w, self.H))
            x += w + gap
        self._rects = rects
        self.setFixedHeight(int(y + self.H + 1) if rects else 0)
        self.update()

    def resizeEvent(self, e):
        self._relayout()

    def _pulse(self) -> bool:
        if ticker().due(25) and _visible(self) and any(run for _, _, run in self.items):
            self.update()
        return True

    def _index_at(self, pos: QPointF) -> int:
        return next((i for i, r in enumerate(self._rects) if r.contains(pos)), -1)

    def mouseMoveEvent(self, e):
        i = self._index_at(e.position())
        if i != self._hover_i:
            self._hover_i = i
            self.update()

    def leaveEvent(self, e):
        self._hover_i = -1
        self.update()

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            i = self._index_at(QPointF(e.pos()))
            if i >= 0:
                QToolTip.showText(e.globalPos(), self.items[i][1], self)
            else:
                QToolTip.hideText()
            return True
        return super().event(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(self._f)
        ph = self._clock.elapsed() / 1000
        for i, ((text, _, run), r) in enumerate(zip(self.items, self._rects)):
            hov = i == self._hover_i
            rr = r.adjusted(0.5, 0.5, -0.5, -0.5)
            path = chamfer(rr, 7)
            p.fillPath(path, P.panel_hi if hov or run else P.panel)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(P.line_hi if hov else (P.dim if run else P.line), 1))
            p.drawPath(path)
            c = QPointF(rr.left() + 14, rr.center().y())
            if run:
                a = 0.5 + 0.5 * math.sin(ph * 3.2 + i * 0.9)
                p.setPen(Qt.NoPen)
                p.setBrush(alpha(P.accent, int(25 + 80 * a)))
                p.drawEllipse(c, 6.5, 6.5)
                p.setBrush(P.accent)
                p.drawEllipse(c, 3.1, 3.1)
            else:
                p.setPen(QPen(P.dim, 1.2))
                p.drawEllipse(c, 3.1, 3.1)
            p.setPen(P.text if run or hov else P.muted)
            p.drawText(rr.adjusted(26, 0, -6, 0), Qt.AlignVCenter | Qt.AlignLeft, text)


def snow_season() -> bool:
    return time.localtime().tm_mon in (12, 1, 2)


class Snow(QWidget):
    """Сезонный снег сверху окна: кромка и редкие медленные снежинки, которые тают к низу полосы. Мышь проходит
    насквозь. Снег только в верхней полосе (шапка и монстр, который и так перерисовывается): снежинки по всему окну
    каждым кадром заставляли перерисовываться десятки карточек под ними — +15% ядра."""
    COUNT = 30
    CAP = 7  # высота снежной кромки сверху

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        rnd = random.Random(7)
        # x — доля ширины, y — px, r — радиус, v — px/с, ph/amp — покачивание, a — непрозрачность
        self._flakes = [{"x": rnd.random(), "y": rnd.uniform(-60, 360), "r": rnd.uniform(0.8, 2.1),
                         "v": rnd.uniform(14, 34), "ph": rnd.uniform(0, 6.3), "amp": rnd.uniform(4, 14),
                         "a": rnd.randint(55, 150)} for _ in range(self.COUNT)]
        self._bumps = [rnd.uniform(0.35, 1.0) for _ in range(64)]
        self._last = time.monotonic()
        self._prev: list[QRect] = []
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.raise_()
        ticker().add(self, self._frame)

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Resize:
            self.setGeometry(obj.rect())
        return False

    def _band(self) -> float:
        return min(360.0, self.height() * 0.42)

    def _alpha(self, f: dict) -> int:
        k = 1.0 - max(0.0, f["y"] - self._band() * 0.55) / (self._band() * 0.45)
        return int(f["a"] * max(0.0, min(1.0, k)))

    def _pos(self, f: dict, now: float) -> QPointF:
        return QPointF(f["x"] * self.width() + math.sin(now * 0.6 + f["ph"]) * f["amp"], f["y"])

    def _frame(self) -> bool:
        # 25 к/с — делитель кадров монстра (50): обновления сливаются с его кадрами в одну перерисовку
        if not (self.isVisible() and ticker().due(25) and _visible(self)):
            return True
        now = time.monotonic()
        dt, self._last = min(0.1, now - self._last), now
        band = self._band()
        rects = []
        for f in self._flakes:
            f["y"] += f["v"] * dt
            if f["y"] > band:
                f["y"], f["x"] = -4.0, random.random()
            if self._alpha(f) <= 0:
                continue
            p = self._pos(f, now)
            r = int(f["r"]) + 2
            rects.append(QRect(int(p.x()) - r, int(p.y()) - r, 2 * r + 1, 2 * r + 1))
        region = QRegion()
        for rc in self._prev + rects:  # стереть старое место и нарисовать новое — одной областью за кадр
            region += rc
        if not region.isEmpty():
            self.update(region)
        self._prev = rects
        return True

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        clip = e.rect()
        if clip.top() < self.CAP + 2:  # кромка снега сверху: неровная, как налипший снег
            path = QPainterPath(QPointF(0, 0))
            n = len(self._bumps)
            for i, b in enumerate(self._bumps):
                path.lineTo(QPointF(w * (i + 0.5) / n, self.CAP * b))
            path.lineTo(QPointF(w, self.CAP * 0.6))
            path.lineTo(QPointF(w, 0))
            path.closeSubpath()
            g = QLinearGradient(0, 0, 0, self.CAP)
            g.setColorAt(0, QColor(255, 255, 255, 150))
            g.setColorAt(1, QColor(255, 255, 255, 40))
            p.fillPath(path, g)
        p.setPen(Qt.NoPen)
        now = time.monotonic()
        for f in self._flakes:
            pt = self._pos(f, now)
            if clip.contains(int(pt.x()), int(pt.y())):
                p.setBrush(QColor(255, 255, 255, self._alpha(f)))
                p.drawEllipse(pt, f["r"], f["r"])


class LiveDot(QWidget):
    """Пульсирующий индикатор «LIVE» в шапке."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(66, 22)
        self.color = QColor(P.accent)
        self._clock = QElapsedTimer()
        self._clock.start()
        ticker().add(self, self._frame)

    def _frame(self) -> bool:
        if ticker().due(30) and _visible(self):
            self.update()
        return True

    def set_color(self, c: QColor) -> None:
        self.color = QColor(c)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = (self._clock.elapsed() / 1000 % 1.6) / 1.6
        c = QPointF(8, self.height() / 2)
        p.setPen(QPen(alpha(self.color, int(170 * (1 - t))), 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(c, 3 + 7 * t, 3 + 7 * t)
        p.setPen(Qt.NoPen)
        p.setBrush(self.color)
        p.drawEllipse(c, 3.2, 3.2)
        p.setFont(font("mono", 7.4, QFont.Bold, 2.5))
        p.setPen(self.color)
        p.drawText(QRectF(20, 0, self.width() - 20, self.height()), Qt.AlignVCenter | Qt.AlignLeft, "LIVE")


class SectionLabel(QWidget):
    def __init__(self, text: str):
        super().__init__()
        self.text = f"// {text.upper()}"
        self.right = ""
        self.right_color: QColor | None = None
        self.setFixedHeight(18)

    ROW = 18

    def set_right(self, text: str, color: QColor | None = None) -> None:
        self.right, self.right_color = text, color
        self._relayout()
        self.update()

    @staticmethod
    def _font() -> QFont:
        return font("mono", 7.6, QFont.Normal, 2.4)

    def _two_rows(self) -> bool:
        """Правая подпись не влезает рядом с заголовком — уводим её второй строкой, а не накладываем."""
        if not self.right:
            return False
        fm = QFontMetricsF(self._font())
        return fm.horizontalAdvance(self.text) + fm.horizontalAdvance(self.right) + 24 > self.width()

    def _relayout(self) -> None:
        h = self.ROW * 2 - 2 if self._two_rows() else self.ROW
        if self.height() != h:
            self.setFixedHeight(h)

    def resizeEvent(self, e):
        self._relayout()
        super().resizeEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        f = self._font()
        p.setFont(f)
        fm = QFontMetricsF(f)
        top = QRectF(0, 0, self.width(), self.ROW)
        p.setPen(P.muted)
        p.drawText(top, Qt.AlignVCenter | Qt.AlignLeft, self.text)
        x0 = fm.horizontalAdvance(self.text) + 10
        x1 = self.width()
        if self.right:
            p.setPen(self.right_color or P.muted)
            if self._two_rows():
                p.drawText(QRectF(0, self.ROW - 2, self.width(), self.ROW), Qt.AlignVCenter | Qt.AlignLeft, self.right)
            else:
                p.drawText(top, Qt.AlignVCenter | Qt.AlignRight, self.right)
                x1 = self.width() - fm.horizontalAdvance(self.right) - 10
        p.setPen(QPen(P.line, 1))
        p.drawLine(QPointF(x0, self.ROW / 2 + 0.5), QPointF(x1, self.ROW / 2 + 0.5))


class Switch(QAbstractButton):
    """Тумблер с плавным ходом ручки."""

    def __init__(self, text: str = ""):
        super().__init__()
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(22)
        self._pos = 0.0
        self._anim = Tween(240, QEasingCurve.OutCubic, self._set_pos)
        self.toggled.connect(self._go)
        if not text:
            self.setFixedWidth(38)

    def set_silent(self, on: bool) -> None:
        self.blockSignals(True)
        self.setChecked(on)
        self.blockSignals(False)
        self._anim.set(1.0 if on else 0.0)

    def _set_pos(self, v: float) -> None:
        self._pos = v
        self.update()

    def _go(self, on: bool) -> None:
        self._anim.to(1.0 if on else 0.0)

    def sizeHint(self) -> QSize:
        if not self.text():
            return QSize(38, 22)
        return QSize(int(QFontMetricsF(font("mono", 7.8, QFont.Normal, 2)).horizontalAdvance(self.text())) + 58, 22)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = self._pos
        track = QRectF(0.5, 3.5, 34, 15)
        p.setPen(QPen(mix(P.dim, P.accent, t), 1))
        p.setBrush(mix(P.panel_hi, P.accent, t))
        p.drawRoundedRect(track, 7.5, 7.5)
        p.setPen(Qt.NoPen)
        p.setBrush(mix(P.muted, P.ink, t))
        p.drawEllipse(QPointF(track.left() + 7.5 + t * 19, track.center().y()), 4.6, 4.6)
        if self.text():
            p.setFont(font("mono", 7.8, QFont.Normal, 2))
            p.setPen(mix(P.muted, P.text, t))
            p.drawText(QRectF(46, 0, self.width() - 46, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text())


# --- настройки ---

class Select(HoverMixin, QAbstractButton):
    """Выпадающий список в стиле интерфейса: текущий вариант + шеврон, по клику меню."""
    changed = Signal(int)

    def __init__(self, options: list[str], index: int = 0):
        super().__init__()
        self._init_hover(160)
        self.options, self.index = list(options), index
        self._menu_open = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(32)
        self.setMinimumWidth(140)
        self.clicked.connect(self._open)

    def set_options(self, options: list[str], index: int) -> None:
        # пока меню открыто, список не трогаем: иначе выбранный номер укажет уже на другой пункт
        if self._menu_open or (options == self.options and index == self.index):
            return
        self.options, self.index = list(options), index
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(220, 32)

    def set_index(self, i: int) -> None:
        self.index = i
        self.update()

    def _open(self) -> None:
        m = QMenu(self)
        m.setMinimumWidth(self.width())
        for i, o in enumerate(self.options):
            a = m.addAction(("●  " if i == self.index else "    ") + o)
            a.triggered.connect(lambda _=False, i=i: self._pick(i))
        self._menu_open = True
        try:
            m.exec(self.mapToGlobal(QPoint(0, self.height() + 2)))
        finally:
            self._menu_open = False

    def _pick(self, i: int) -> None:
        if i != self.index:
            self.index = i
            self.update()
            self.changed.emit(i)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = chamfer(r, 7)
        p.fillPath(path, mix(P.panel_hi, P.line, self._hover * 0.6))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(mix(P.line, P.line_hi, self._hover), 1))
        p.drawPath(path)
        f = font("display", 10)
        p.setFont(f)
        p.setPen(P.text)
        tr_ = r.adjusted(12, 0, -30, 0)
        p.drawText(tr_, Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetricsF(f).elidedText(self.options[self.index], Qt.ElideRight, tr_.width()))
        c = QPointF(r.right() - 15, r.center().y())
        p.setPen(QPen(P.muted, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawLine(QPointF(c.x() - 4, c.y() - 2), QPointF(c.x(), c.y() + 2))
        p.drawLine(QPointF(c.x(), c.y() + 2), QPointF(c.x() + 4, c.y() - 2))


class Card(QWidget):
    """Карточка-группа: рамка с рублеными углами, внутри строки с разделителями."""

    def __init__(self):
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(1, 1, 1, 1)
        self.lay.setSpacing(0)

    def add(self, w: QWidget) -> QWidget:
        self.lay.addWidget(w)
        return w

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = chamfer(r, 10)
        p.fillPath(path, P.panel)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(P.line, 1))
        p.drawPath(path)
        p.setPen(QPen(P.line, 1))
        for i in range(self.lay.count() - 1):
            w = self.lay.itemAt(i).widget()
            if w is not None and w.isVisible():
                y = w.geometry().bottom() + 0.5
                p.drawLine(QPointF(r.left() + 14, y), QPointF(r.right() - 14, y))


class SettingRow(HoverMixin, QWidget):
    """Строка настройки: текст слева, управление справа. В узком окне управление уходит под текст,
    чтобы длинное значение или кнопки не распирали страницу шире окна."""
    TEXT_MIN = 220  # уже этого тексту тесно — складываем строку
    HYSTERESIS = 12  # px: значение в строке меняется каждую секунду («↓ 2.8 КБ/с» → «↓ 12.4 КБ/с»)

    def __init__(self, title: str, hint: str = "", *controls: QWidget, vertical: bool = False):
        super().__init__()
        self._init_hover(160)
        self._fixed = vertical
        self._stacked: bool | None = None
        self._outer = QBoxLayout(QBoxLayout.LeftToRight, self)
        self._outer.setContentsMargins(16, 11, 16, 11)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.title = QLabel(title)
        self.title.setWordWrap(True)
        self.title.setFont(font("display", 10.5))
        self.title.setStyleSheet(f"color: {P.text.name()}; background: transparent;")
        texts.addWidget(self.title)
        self.hint: QLabel | None = None
        if hint:
            self.hint = QLabel(hint)
            self.hint.setWordWrap(True)
            self.hint.setFont(font("mono", 7.8))
            self.hint.setStyleSheet(f"color: {P.muted.name()}; background: transparent;")
            texts.addWidget(self.hint)
        self._outer.addLayout(texts, 1)
        self._box: QHBoxLayout | None = None
        if controls:
            self._box = QHBoxLayout()
            self._box.setSpacing(8)
            for c in controls:
                self._box.addWidget(c, 0, Qt.AlignVCenter)
            self._outer.addLayout(self._box)
        self._set_stacked(vertical)

    def _set_stacked(self, on: bool) -> None:
        if on == self._stacked:
            return
        self._stacked = on
        self._outer.setDirection(QBoxLayout.TopToBottom if on else QBoxLayout.LeftToRight)
        self._outer.setSpacing(8 if on else 14)
        if self._box is not None:
            self._outer.setAlignment(self._box, (Qt.AlignLeft if on else Qt.AlignRight) | Qt.AlignVCenter)

    def resizeEvent(self, e):
        if not self._fixed and self._box is not None:
            m = self._outer.contentsMargins()
            # отступ берём постоянный, а раскладываем обратно с запасом: иначе на границе строка складывалась,
            # от этого менялись отступ и высота, снова приходил resize — и так без конца, страница дёргалась
            need = self._box.sizeHint().width() + self.TEXT_MIN + 14 + m.left() + m.right()
            if self._stacked:
                self._set_stacked(self.width() < need + self.HYSTERESIS)
            else:
                self._set_stacked(self.width() < need)
        super().resizeEvent(e)

    def paintEvent(self, e):
        if self._hover > 0.01:
            p = QPainter(self)
            p.fillRect(QRectF(self.rect()).adjusted(1, 0, -1, 0), alpha(P.panel_hi, int(255 * self._hover)))


class Banner(QWidget):
    """Плашка над страницами: рамка и полоса цвета важности, внутри адаптивная строка с кнопками."""

    def __init__(self, title: str, hint: str, *buttons: QWidget, danger: bool = False):
        super().__init__()
        self.danger = danger
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 1, 1, 1)
        self.row = SettingRow(title, hint, *buttons)
        self.row.title.setFont(font("display", 10.5, QFont.DemiBold))
        if danger:
            self.row.title.setStyleSheet(f"color: {P.red_soft.name()}; background: transparent;")
        lay.addWidget(self.row)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = chamfer(r, 10)
        acc = P.red if self.danger else P.accent
        p.fillPath(path, mix(P.panel, acc, 0.10 if self.danger else 0.03))
        p.setPen(QPen(alpha(acc, 190) if self.danger else P.line_hi, 1))
        p.drawPath(path)
        p.fillRect(QRectF(r.left(), r.top() + 10, 3, r.height() - 10), acc)


class ValueLabel(QLabel):
    def __init__(self, text: str = "—"):
        super().__init__(text)
        self._color = ""
        self.setFont(font("mono", 9.4))
        self.set_color(None)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        # длинное значение (версия, ошибка) переносится, а не раздвигает страницу
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def set_color(self, c: QColor | None) -> None:
        name = (c or P.text).name()
        if name != self._color:  # setStyleSheet дорогой — только при реальной смене
            self._color = name
            self.setStyleSheet(f"color: {name}; background: transparent;")

    def setText(self, text: str) -> None:
        if text != self.text():
            super().setText(text)
            self.updateGeometry()

    def sizeHint(self) -> QSize:
        # у переносимой QLabel Qt занижает ширину и рвёт строку даже в широком окне — просим строку целиком
        h = super().sizeHint()
        return QSize(int(QFontMetricsF(self.font()).horizontalAdvance(self.text())) + 4, h.height())

    def minimumSizeHint(self) -> QSize:
        return QSize(min(self.sizeHint().width(), 80), super().minimumSizeHint().height())


class PathList(QWidget):
    """Список путей с крестиком удаления; полный путь во всплывающей подсказке."""
    removed = Signal(str)
    ROW = 30

    def __init__(self, empty_text: str):
        super().__init__()
        self.empty_text = empty_text
        self.items: list[tuple[str, bool]] = []
        self._hover = (-1, False)
        self._f = font("mono", 8.4)
        self.setMouseTracking(True)
        self.setFixedHeight(self.ROW)

    def set_items(self, items: list[tuple[str, bool]]) -> None:
        if items != self.items:
            self.items = list(items)
            self.setFixedHeight(max(1, len(items)) * self.ROW)
            self.update()

    def _at(self, pos: QPointF) -> tuple[int, bool]:
        i = int(pos.y() // self.ROW)
        if 0 <= i < len(self.items):
            return i, pos.x() > self.width() - 34 and self.items[i][1]
        return -1, False

    def mouseMoveEvent(self, e):
        h = self._at(e.position())
        if h != self._hover:
            self._hover = h
            self.setCursor(Qt.PointingHandCursor if h[1] else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        self._hover = (-1, False)
        self.update()

    def mouseReleaseEvent(self, e):
        i, on_x = self._at(e.position())
        if on_x:
            self.removed.emit(self.items[i][0])

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            i, _ = self._at(QPointF(e.pos()))
            if i >= 0:
                QToolTip.showText(e.globalPos(), self.items[i][0], self)
            return True
        return super().event(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(self._f)
        fm = QFontMetricsF(self._f)
        if not self.items:
            p.setPen(P.muted)
            p.drawText(QRectF(self.rect()).adjusted(4, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, self.empty_text)
            return
        for i, (path, removable) in enumerate(self.items):
            r = QRectF(0, i * self.ROW, self.width(), self.ROW).adjusted(0, 2, 0, -2)
            if i == self._hover[0]:
                p.fillRect(r, P.panel_hi)
            p.setPen(P.text)
            p.drawText(r.adjusted(8, 0, -40, 0), Qt.AlignVCenter | Qt.AlignLeft,
                       fm.elidedText(path, Qt.ElideMiddle, r.width() - 48))
            if removable:
                hx = i == self._hover[0] and self._hover[1]
                c = QPointF(r.right() - 17, r.center().y())
                p.setPen(QPen(P.red if hx else P.muted, 1.6, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(c + QPointF(-4, -4), c + QPointF(4, 4))
                p.drawLine(c + QPointF(-4, 4), c + QPointF(4, -4))


class AppList(QWidget):
    """Результаты поиска программ: имя, путь, пояснение и действие справа («+ защитить» или статус)."""
    add = Signal(str)
    ROW = 46
    ACT_W = 132

    def __init__(self, message: str):
        super().__init__()
        self.items: list[dict] = []
        self.message = message
        self.labels: dict[str, str] = {}
        self._hover = (-1, False)
        self.setMouseTracking(True)
        self.setFixedHeight(self.ROW)

    def set_items(self, items: list[dict], message: str = "") -> None:
        self.items, self.message = list(items), message
        self.setFixedHeight(max(1, len(self.items)) * self.ROW)
        self.update()

    def _act_rect(self, i: int) -> QRectF:
        return QRectF(self.width() - self.ACT_W - 6, i * self.ROW + 9, self.ACT_W, self.ROW - 18)

    def _at(self, pos: QPointF) -> tuple[int, bool]:
        i = int(pos.y() // self.ROW)
        if 0 <= i < len(self.items):
            return i, self.items[i]["status"] == "add" and self._act_rect(i).contains(pos)
        return -1, False

    def mouseMoveEvent(self, e):
        h = self._at(e.position())
        if h != self._hover:
            self._hover = h
            self.setCursor(Qt.PointingHandCursor if h[1] else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, e):
        self._hover = (-1, False)
        self.update()

    def mouseReleaseEvent(self, e):
        i, on_act = self._at(e.position())
        if on_act:
            self.add.emit(self.items[i]["path"])

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            i, _ = self._at(QPointF(e.pos()))
            if i >= 0:
                QToolTip.showText(e.globalPos(), self.items[i]["path"], self)
            return True
        return super().event(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.items:
            p.setFont(font("mono", 8.4))
            p.setPen(P.muted)
            p.drawText(QRectF(self.rect()).adjusted(6, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, self.message)
            return
        nf, pf, bf = font("display", 10.2), font("mono", 7.8), font("mono", 7.6, QFont.Bold, 1.4)
        for i, it in enumerate(self.items):
            r = QRectF(0, i * self.ROW, self.width(), self.ROW)
            if i == self._hover[0]:
                p.fillRect(r.adjusted(0, 2, 0, -2), P.panel_hi)
            text_w = r.width() - self.ACT_W - 24
            p.setFont(nf)
            p.setPen(P.text if it["status"] != "system" else P.muted)
            p.drawText(QRectF(10, r.top() + 6, text_w, 18), Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetricsF(nf).elidedText(it["name"], Qt.ElideRight, text_w * 0.62))
            p.setFont(pf)
            p.setPen(P.muted)
            p.drawText(QRectF(10, r.top() + 6, text_w, 18), Qt.AlignVCenter | Qt.AlignRight, it.get("info", ""))
            p.drawText(QRectF(10, r.top() + 24, text_w, 16), Qt.AlignVCenter | Qt.AlignLeft,
                       QFontMetricsF(pf).elidedText(it["path"], Qt.ElideMiddle, text_w))
            a = self._act_rect(i)
            label = self.labels.get(it["status"], "")
            p.setFont(bf)
            if it["status"] == "add":
                hov = self._hover == (i, True)
                path = chamfer(a.adjusted(0.5, 0.5, -0.5, -0.5), 6)
                p.fillPath(path, P.accent if hov else P.panel_hi)
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(P.accent if hov else P.line_hi, 1))
                p.drawPath(path)
                p.setPen(P.ink if hov else P.text)
            else:
                p.setPen({"protected": P.accent, "vpn": P.red_soft}.get(it["status"], P.dim))
            p.drawText(a, Qt.AlignCenter, label)
            if i < len(self.items) - 1:
                p.setPen(QPen(P.line, 1))
                p.drawLine(QPointF(10, r.bottom() - 0.5), QPointF(r.right() - 10, r.bottom() - 0.5))


class Segmented(QWidget):
    """Вкладки-переключатель (как фильтры логов в Happ)."""
    changed = Signal(int)

    def __init__(self, labels: list[str]):
        super().__init__()
        self.labels = labels
        self.index = 0
        self._hover = -1
        self._f = font("display", 10)
        self.setFixedHeight(34)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        fm = QFontMetricsF(self._f)
        self._w = [fm.horizontalAdvance(t) + 34 for t in labels]
        self.setFixedWidth(int(sum(self._w)) + 2)

    def _at(self, x: float) -> int:
        acc = 1.0
        for i, w in enumerate(self._w):
            if acc <= x < acc + w:
                return i
            acc += w
        return -1

    def mouseMoveEvent(self, e):
        i = self._at(e.position().x())
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    def mouseReleaseEvent(self, e):
        i = self._at(e.position().x())
        if i >= 0 and i != self.index:
            self.index = i
            self.update()
            self.changed.emit(i)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = chamfer(r, 7)
        p.fillPath(path, P.panel)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(P.line, 1))
        p.drawPath(path)
        p.setFont(self._f)
        x = 1.0
        for i, (t, w) in enumerate(zip(self.labels, self._w)):
            seg = QRectF(x, 1, w, r.height() - 1)
            on = i == self.index
            if on:
                p.fillRect(seg.adjusted(3, 3, -3, -3), P.panel_hi)
                p.fillRect(QRectF(seg.center().x() - 10, seg.bottom() - 5, 20, 2), P.accent)
            p.setPen(P.text if on or i == self._hover else P.muted)
            p.drawText(seg, Qt.AlignCenter, t)
            x += w
