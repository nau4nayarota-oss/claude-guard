"""Монстр pxn1kx: глаза и пасть отдельными слоями — свечение, дыхание, моргание, взгляд за курсором, глитч."""
import json
import math
import random
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QImage, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

from guard import State
from widgets import font, mix, ticker

ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "assets"
LAYERS = ("eye_l", "eye_r", "mouth", "glow_eyes", "glow_mouth")


@dataclass(frozen=True)
class Look:
    eye: QColor
    mouth: QColor
    glow: float
    open: float           # 1 — глаза открыты, ~0 — спит
    glitch_every: float   # средний интервал самопроизвольного глитча, 0 — без него
    shake: float = 0.0


LOOKS = {
    State.ONLINE: Look(QColor("#f4f4f6"), QColor("#e6e6ea"), 0.85, 1.0, 9.0),
    State.BLOCKED: Look(QColor("#ff2340"), QColor("#e6e6ea"), 1.1, 1.0, 1.8),
    State.OFF: Look(QColor("#5a5a63"), QColor("#2c2c32"), 0.12, 0.05, 0.0),
    State.LEAK: Look(QColor("#ff2340"), QColor("#ff2340"), 1.3, 1.0, 0.9, shake=1.6),
}

_cache: dict = {}


def _layers() -> dict:
    if not _cache:
        _cache["meta"] = json.loads((ASSETS / "monster.json").read_text(encoding="utf-8"))
        _cache["img"] = {k: QImage(str(ASSETS / f"{k}.png")).convertToFormat(QImage.Format_ARGB32_Premultiplied)
                         for k in LAYERS}
        _cache["grain"] = QImage(str(ASSETS / "grain.png"))
        _cache["icons"] = {}
    return _cache


def tint(img: QImage, color: QColor) -> QImage:
    """Перекрашивает белый слой, сохраняя альфу (а значит и текстуру)."""
    out = QImage(img.width(), img.height(), QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    p = QPainter(out)
    r = QRectF(0, 0, img.width(), img.height())
    p.drawImage(r, img, r)
    p.setCompositionMode(QPainter.CompositionMode_SourceIn)
    p.fillRect(out.rect(), color)
    p.end()
    out.setDevicePixelRatio(img.devicePixelRatio())
    return out


def icon_for(state: State) -> QIcon:
    L = _layers()
    if state in L["icons"]:
        return L["icons"][state]
    look = LOOKS[state]
    eye, mouth = (QColor("#9a9aa4"), QColor("#6c6c74")) if state == State.OFF else (look.eye, look.mouth)
    mw, mh = L["meta"]["size"]
    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 128):
        img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        ring = look.eye if state in (State.BLOCKED, State.LEAK) else QColor("#2a2a30")
        p.setPen(QPen(ring, max(1.0, size / 28)))
        p.setBrush(QColor("#000000"))
        p.drawEllipse(QRectF(0.5, 0.5, size - 1, size - 1))
        s = size * (0.86 if size <= 24 else 0.74) / max(mw, mh)
        fw, fh = max(1, round(mw * s)), max(1, round(mh * s))
        o = QPointF((size - fw) / 2, (size - fh) / 2 + size * 0.03)
        for k, col in (("mouth", mouth), ("eye_l", eye), ("eye_r", eye)):
            p.drawImage(o, tint(L["img"][k].scaled(fw, fh, Qt.IgnoreAspectRatio, Qt.SmoothTransformation), col))
        p.end()
        icon.addPixmap(QPixmap.fromImage(img))
    L["icons"][state] = icon
    return icon


class MonsterView(QWidget):
    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        L = _layers()
        self._meta = L["meta"]
        self._src = L["img"]
        self._grain = QPixmap.fromImage(L["grain"])
        scan = QImage(4, 3, QImage.Format_ARGB32_Premultiplied)
        scan.fill(Qt.transparent)
        for x in range(4):
            scan.setPixelColor(x, 2, QColor(0, 0, 0, 38))
        self._scan = QPixmap.fromImage(scan)
        self._scaled: dict[str, QImage] = {}
        self._tcache: dict[tuple, QImage] = {}
        self._s = 1.0
        self._origin = QPointF()
        self._fsize = QSizeF()

        self.look = LOOKS[State.OFF]
        self.eye, self.mouth = QColor(self.look.eye), QColor(self.look.mouth)
        self.glow, self.open_base = self.look.glow, self.look.open
        self._clock = QElapsedTimer()
        self._clock.start()
        self._last = 0.0
        self._glitch_until = 0.0
        self._next_glitch = 3.0
        self._blink_at = -1.0
        self._next_blink = 2.0
        self._gaze = QPointF()
        self._dust = [[random.random(), random.random(), random.uniform(0.01, 0.035), random.uniform(0, 6.3),
                       random.uniform(0.5, 1.5)] for _ in range(46)]
        self._fps = 50.0  # на огромной площади (полный экран) — реже: кадр дорогой
        ticker().add(self, self._tick)

    # --- управление ---

    def set_state(self, st: State) -> None:
        self.look = LOOKS[st]

    def glitch(self, ms: int) -> None:
        self._glitch_until = max(self._glitch_until, self._now() + ms / 1000)

    def _now(self) -> float:
        return self._clock.elapsed() / 1000

    # --- геометрия ---

    def resizeEvent(self, e):
        dpr = self.devicePixelRatio()
        mw, mh = self._meta["size"]
        # не растягиваем выше исходника: в полном экране мыльно и дорого по кадру
        s = min(self.width() * 0.70 / mw, self.height() * 0.80 / mh, 1.0)
        area = self.width() * self.height()
        self._fps = 50.0 if area < 500_000 else 33.0 if area < 1_300_000 else 25.0
        self._s = s
        self._fsize = QSizeF(mw * s, mh * s)
        self._origin = QPointF((self.width() - mw * s) / 2, (self.height() - mh * s) / 2 + self.height() * 0.02)
        pw, ph = max(1, round(mw * s * dpr)), max(1, round(mh * s * dpr))
        for k, img in self._src.items():
            im = img.scaled(pw, ph, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            im.setDevicePixelRatio(dpr)
            self._scaled[k] = im
        self._tcache.clear()
        super().resizeEvent(e)

    def _tinted(self, key: str, color: QColor) -> QImage:
        ck = (key, color.rgba())
        img = self._tcache.get(ck)
        if img is None:
            if len(self._tcache) > 80:
                self._tcache.clear()
            img = self._tcache[ck] = tint(self._scaled[key], color)
        return img

    # --- анимация ---

    def _tick(self) -> bool:
        win = self.window()
        if not self.isVisible() or not win.isVisible() or win.isMinimized():
            return True
        if not ticker().due(self._fps):
            return True
        now = self._now()
        dt = min(0.1, now - self._last)
        self._last = now
        lk = self.look
        k = 1 - math.exp(-dt * 5)
        self.eye = mix(self.eye, lk.eye, k)
        self.mouth = mix(self.mouth, lk.mouth, k)
        self.glow += (lk.glow - self.glow) * k
        self.open_base += (lk.open - self.open_base) * (1 - math.exp(-dt * 3.2))
        if lk.open > 0.5 and now >= self._next_blink:
            self._blink_at, self._next_blink = now, now + random.uniform(2.5, 7.0)
        if lk.glitch_every and now >= self._next_glitch:
            self.glitch(random.randint(80, 260))
            self._next_glitch = now + random.uniform(0.4, 1.6) * lk.glitch_every
        # глаза следят за курсором по всему экрану
        c = self.mapFromGlobal(QCursor.pos())
        cx = self._origin.x() + self._fsize.width() / 2
        cy = self._origin.y() + self._fsize.height() * 0.28
        tx = max(-1.0, min(1.0, (c.x() - cx) / 320))
        ty = max(-1.0, min(1.0, (c.y() - cy) / 320))
        self._gaze += (QPointF(tx * 9, ty * 5) - self._gaze) * (1 - math.exp(-dt * 6))
        for d in self._dust:
            d[1] -= d[2] * dt
            if d[1] < -0.02:
                d[0], d[1] = random.random(), 1.02
        self.update()
        return True

    def _openness(self, now: float) -> float:
        f = 1.0
        if self._blink_at >= 0 and now - self._blink_at < 0.24:
            f = 1 - 0.95 * math.sin(math.pi * (now - self._blink_at) / 0.24)
        return max(0.035, self.open_base * f)

    def _face(self, now: float) -> QImage:
        sc, s = self._scaled, self._s
        face = QImage(sc["mouth"].size(), QImage.Format_ARGB32_Premultiplied)
        face.fill(Qt.transparent)
        face.setDevicePixelRatio(self.devicePixelRatio())
        p = QPainter(face)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        g = self.glow * (0.8 + 0.2 * math.sin(now * 1.7))
        op = self._openness(now)
        gx, gy = self._gaze.x() * op, self._gaze.y() * op
        p.setOpacity(min(1.0, g * 0.55))
        p.drawImage(QPointF(0, 0), self._tinted("glow_mouth", self.mouth))
        p.setOpacity(min(1.0, g * 0.95) * min(1.0, op * 1.2))
        p.drawImage(QPointF(gx, gy), self._tinted("glow_eyes", self.eye))
        p.setOpacity(1.0)
        p.drawImage(QPointF(0, 0), self._tinted("mouth", self.mouth))
        hot = self.eye.red() > 200 and self.eye.green() < 140
        for k in ("eye_l", "eye_r"):
            x, y, w, h = self._meta[k]
            cx, cy = (x + w / 2) * s, (y + h / 2) * s
            p.save()
            p.translate(cx + gx, cy + gy)
            p.scale(1, op)
            p.translate(-cx, -cy)
            p.drawImage(QPointF(0, 0), self._tinted(k, self.eye))
            if hot:  # у красных глаз — раскалённая светлая сердцевина
                p.setOpacity(0.3)
                p.setCompositionMode(QPainter.CompositionMode_Plus)
                p.drawImage(QPointF(0, 0), sc[k])
            p.restore()
        p.end()
        return face

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.Antialiasing)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), Qt.black)
        if not self._scaled:
            return
        now = self._now()

        rg = QRadialGradient(QPointF(W / 2, H * 0.46), max(W, H) * 0.55)
        amb = QColor(self.eye)
        amb.setAlpha(int(min(255, 34 * self.glow)))
        rg.setColorAt(0, amb)
        rg.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(self.rect(), rg)

        p.setPen(Qt.NoPen)
        for x, y, _, ph, r in self._dust:
            p.setBrush(QColor(255, 255, 255, int(max(0.0, 60 + 60 * math.sin(now * 1.4 + ph)))))
            p.drawEllipse(QPointF(x * W, y * H), r * 0.6, r * 0.6)

        face = self._face(now)
        # случайные эффекты (дрожь, глитч, зерно) меняются ~30 раз в секунду, как задумано, а не каждый кадр
        rnd = random.Random(int(now * 30))
        o = QPointF(self._origin)
        if self.look.shake:
            o += QPointF(rnd.uniform(-1, 1), rnd.uniform(-1, 1)) * self.look.shake
        if now < self._glitch_until:
            amp = rnd.uniform(3, 8)
            p.setCompositionMode(QPainter.CompositionMode_Plus)
            p.setOpacity(0.55)
            p.drawImage(o + QPointF(-amp, 0), tint(face, QColor(255, 20, 50)))
            p.setOpacity(0.45)
            p.drawImage(o + QPointF(amp, rnd.uniform(-1.5, 1.5)), tint(face, QColor(20, 220, 255)))
            p.setOpacity(1.0)
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            dpr = face.devicePixelRatio()
            fw, fh = self._fsize.width(), self._fsize.height()
            y = 0.0
            while y < fh:
                bh = rnd.uniform(3, 24)
                dx = rnd.uniform(-20, 20) if rnd.random() < 0.3 else 0.0
                p.drawImage(QRectF(o.x() + dx, o.y() + y, fw, bh), face, QRectF(0, y * dpr, face.width(), bh * dpr))
                y += bh
        else:
            p.drawImage(o, face)

        p.setOpacity(0.10)
        p.drawTiledPixmap(QRectF(self.rect()), self._grain, QPointF(rnd.randint(0, 255), rnd.randint(0, 255)))
        p.setOpacity(1.0)
        p.drawTiledPixmap(QRectF(self.rect()), self._scan)
        vg = QRadialGradient(QPointF(W / 2, H / 2), max(W, H) * 0.62)
        vg.setColorAt(0.55, QColor(0, 0, 0, 0))
        vg.setColorAt(1.0, QColor(0, 0, 0, 245))
        p.fillRect(self.rect(), vg)
        self._hud(p, now)

    def _hud(self, p: QPainter, now: float) -> None:
        """Уголки видоискателя и мелкие подписи; при тревоге уголки пульсируют красным."""
        W, H = self.width(), self.height()
        alarm = self.look.eye.red() > 200 and self.look.eye.green() < 140
        col = QColor(255, 35, 64, int(120 + 110 * (0.5 + 0.5 * math.sin(now * 6)))) if alarm else QColor(90, 90, 100, 150)
        p.setPen(QPen(col, 1.6))
        m, L = 8.5, 16
        for x, y, sx, sy in ((m, m, 1, 1), (W - m, m, -1, 1), (m, H - m, 1, -1), (W - m, H - m, -1, -1)):
            p.drawLine(QPointF(x, y), QPointF(x + sx * L, y))
            p.drawLine(QPointF(x, y), QPointF(x, y + sy * L))
        f = font("mono", 7, QFont.Normal, 1.6)
        p.setFont(f)
        p.setPen(QColor(110, 110, 120))
        p.drawText(QRectF(22, 12, W / 2, 14), Qt.AlignLeft | Qt.AlignVCenter, "PXN1KX // GUARD")
        p.drawText(QRectF(W / 2, H - 26, W / 2 - 22, 14), Qt.AlignRight | Qt.AlignVCenter, time.strftime("%H:%M:%S"))
        if alarm and int(now * 2) % 2 == 0:
            p.setPen(col)
            p.drawText(QRectF(W / 2, 12, W / 2 - 22, 14), Qt.AlignRight | Qt.AlignVCenter, "● NO VPN")
