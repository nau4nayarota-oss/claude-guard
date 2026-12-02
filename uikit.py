"""Общая основа окна: настройки интерфейса, стили, журнал, статистика сессии, базовая страница."""
import ctypes.wintypes
import html
import json
import logging
import os
import re
import time

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

import guard
from guard import Snapshot, State
from i18n import tr
from widgets import font, P


APP_TITLE = "Claude Guard by pxn1kx"


PREFS_PATH = guard.APP_DIR / "ui.json"


THEMES = ("black", "graphite", "light")


def load_prefs() -> dict:
    d = {"theme": "black", "lang": "ru", "notify": True, "autocheck": True, "notified": "", "stats": True}
    try:
        d.update(json.loads(PREFS_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return d


def save_prefs(d: dict) -> None:
    guard.atomic_write(PREFS_PATH, json.dumps(d, ensure_ascii=False, indent=2))


def stylesheet() -> str:
    c = {k: getattr(P, k).name() for k in ("bg", "side", "panel", "panel_hi", "line", "line_hi", "text", "muted",
                                          "dim", "accent", "ink", "red", "log_bg")}
    return f"""
QWidget#root {{ background: {c['bg']}; }}
QWidget#side {{ background: {c['side']}; }}
QLabel {{ color: {c['text']}; background: transparent; }}
QScrollArea#page {{ background: transparent; border: none; }}
QScrollArea#page > QWidget#qt_scrollarea_viewport {{ background: transparent; }}
QWidget#pageInner, QStackedWidget {{ background: transparent; }}
QPlainTextEdit {{ background: {c['log_bg']}; color: {c['muted']}; border: 1px solid {c['line']}; padding: 6px 8px;
                 selection-background-color: {c['red']}; selection-color: #ffffff; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['dim']}; border-radius: 3px; min-height: 24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
QMenu {{ background: {c['panel']}; color: {c['text']}; border: 1px solid {c['line']}; padding: 4px; }}
QMenu::item {{ padding: 7px 22px 7px 12px; }}
QMenu::item:selected {{ background: {c['accent']}; color: {c['ink']}; }}
QMenu::separator {{ height: 1px; background: {c['line']}; margin: 4px 6px; }}
QToolTip {{ background: {c['panel']}; color: {c['text']}; border: 1px solid {c['line_hi']}; padding: 4px; }}
QMessageBox {{ background: {c['panel']}; }}
QMessageBox QLabel {{ color: {c['text']}; }}
QMessageBox QPushButton {{ background: {c['panel_hi']}; color: {c['text']}; border: 1px solid {c['line_hi']};
                          padding: 6px 18px; min-width: 70px; }}
QMessageBox QPushButton:hover {{ background: {c['accent']}; color: {c['ink']}; }}
QFrame#vline {{ background: {c['line']}; }}
QLineEdit {{ background: {c['panel_hi']}; color: {c['text']}; border: 1px solid {c['line']}; padding: 6px 10px;
            selection-background-color: {c['red']}; }}
QLineEdit:focus {{ border-color: {c['line_hi']}; }}
QTextBrowser {{ background: {c['log_bg']}; color: {c['text']}; border: 1px solid {c['line']}; padding: 8px; }}
"""


_EXE_PATH = re.compile(r"[A-Za-z]:\\(?:[^\\\n]*\\)+([^\\\n]+?\.(?:exe|dll))", re.I)


# метка слева от строки журнала: по началу сообщения
_TAGS = (("VPN упал", "VPN"), ("VPN вернулся", "VPN"), ("VPN-клиент", "VPN"), ("VPN-адаптер", "VPN"), ("Закрыто при падении", "-EXE"), ("Закрытие программ", "CFG"), ("Адреса Anthropic", "CFG"), ("Дочерн", "CFG"), ("Перезапуск VPN", "CFG"), ("VPN не вернулся", "VPN"), ("Telegram", "CFG"),
         ("Горячая клавиша", "CFG"), ("Стоп-страна", "VPN"), ("Параллельные DNS", "CFG"), ("Адрес TUN", "TUN"),
         ("Защита включена", "ON"), ("Защита выключена", "OFF"), ("Все фильтры", "WFP"), ("Фильтры", "WFP"),
         ("Режим защиты", "MODE"), ("Локальная сеть", "LAN"), ("Под защитой", "EXE"), ("Новый exe", "+EXE"),
         ("Найден claude", "+EXE"), ("Пропал", "-EXE"), ("Своя программа", "CFG"), ("Пресет", "CFG"),
         ("Заблокировано", "BLK"), ("Обновление", "UPD"), ("Сборка", "UPD"), ("Автозапуск", "SYS"), ("Старт", "SYS"))


LOG_GROUPS = (None, {"VPN", "TUN"}, {"WFP", "ON", "OFF", "MODE", "LAN", "BLK"}, {"EXE", "+EXE", "-EXE", "CFG", "UPD"}, "err")


PAGES = ("home", "apps", "stats", "logs", "settings")


class LogBridge(QObject, logging.Handler):
    line = Signal(object)

    def __init__(self):
        QObject.__init__(self)
        logging.Handler.__init__(self)
        self.entries: list[dict] = []

    def emit(self, record):  # noqa: D401 — переопределение logging.Handler.emit
        raw = record.getMessage()
        tag = "ERR" if record.levelno >= logging.ERROR else next((t for pre, t in _TAGS if raw.startswith(pre)), "·")
        e = {"ts": time.strftime("%H:%M:%S", time.localtime(record.created)), "tag": tag, "level": record.levelno,
             "msg": _EXE_PATH.sub(r"\1", raw), "raw": raw}  # в окне хватает имени exe, полный путь — в guard.log
        self.entries = (self.entries + [e])[-1000:]
        self.line.emit(e)


def log_html(e: dict) -> str:
    warn = e["level"] >= logging.WARNING
    tcol = P.red if warn else (P.text if e["tag"] not in ("·", "SYS", "OFF", "-EXE") else P.muted)
    mcol = P.red_soft if warn else P.muted
    return (f'<span style="color:{P.dim.name()}">{e["ts"]}</span>&nbsp;&nbsp;'
            f'<span style="color:{tcol.name()}">{e["tag"].ljust(4).replace(" ", "&nbsp;")}</span>&nbsp;&nbsp;'
            f'<span style="color:{mcol.name()}">{html.escape(e["msg"])}</span>')


def log_match(e: dict, group) -> bool:
    if group is None:
        return True
    if group == "err":
        return e["level"] >= logging.WARNING
    return e["tag"] in group


class SessionStats:
    def __init__(self):
        self.started = time.time()
        self.vpn_since: float | None = None
        self.drops = 0
        self.last_drop: float | None = None
        self.offline = 0.0
        self.rx = self.tx = 0
        self.rate = (0.0, 0.0)
        self.prot_since: float | None = None
        self.blocked = 0.0
        self.attempts = 0
        self._io: tuple[int, int] | None = None
        self._last: float | None = None
        self._via: bool | None = None

    def update(self, s: Snapshot) -> None:
        now = time.time()
        dt = now - self._last if self._last else 0.0
        self._last = now
        self.attempts += s.attempts
        via = s.net.via_vpn
        if via and not self._via:
            self.vpn_since = now
        if self._via and not via:
            self.drops += 1
            self.last_drop = now
            self.vpn_since = None
        if self._via is not None and not via:
            self.offline += dt
        self._via = via
        if s.enabled and self.prot_since is None:
            self.prot_since = now
        elif not s.enabled:
            self.prot_since = None
        if s.state == State.BLOCKED:
            self.blocked += dt
        n = s.net
        if n.tun_name and self._io and n.rx >= self._io[0] and n.tx >= self._io[1] and dt > 0.2:
            drx, dtx = n.rx - self._io[0], n.tx - self._io[1]
            self.rx += drx
            self.tx += dtx
            self.rate = (drx / dt, dtx / dt)
        elif not n.tun_name:
            self.rate = (0.0, 0.0)
        self._io = (n.rx, n.tx) if n.tun_name else None


def dur_text(sec: float) -> str:
    d, rem = divmod(int(sec), 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    base = f"{h:02d}:{m:02d}:{s:02d}"
    return f"{d} {tr('d')} {base}" if d else base


def clock_text(ts: float | None) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts)) if ts else "—"


def _short(path: str) -> str:
    # .exe не пишем — в заголовке секции и так «N EXE», а плашки становятся короче
    name, low = os.path.splitext(os.path.basename(path))[0], path.lower()
    if "\\claude-code\\" in low:
        return f"{name} · Code"
    if "\\localcache\\" in low:
        return f"{name} · {tr('copy')}"
    return name


def _dark_titlebar(w: QWidget) -> None:
    try:
        hwnd = int(w.winId())
        dark = P.bg.lightness() < 128
        cap = P.bg
        colorref = cap.red() | (cap.green() << 8) | (cap.blue() << 16)
        txt = P.text
        tref = txt.red() | (txt.green() << 8) | (txt.blue() << 16)
        for attr, val in ((20, int(dark)), (35, colorref), (36, tref)):
            v = ctypes.c_int(val)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), 4)
    except (OSError, AttributeError):
        pass


def _vbox(parent: QWidget | None = None, spacing: int = 10) -> QVBoxLayout:
    lay = QVBoxLayout(parent) if parent else QVBoxLayout()
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    return lay


def _padded(w: QWidget) -> QWidget:
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(10, 2, 10, 8)
    lay.addWidget(w)
    return box


def _heading(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setFont(font("display", 17, QFont.Bold, 4))
    return lab


class Page(QWidget):
    """Страница со скроллом; колонка контента не шире max_w и по центру."""

    def __init__(self, max_w: int = 1120, scroll: bool = True):
        super().__init__()
        self.max_w = max_w
        outer = _vbox(self, 0)
        self.inner = QWidget()
        self.inner.setObjectName("pageInner")
        self.v = _vbox(self.inner, 12)
        if scroll:
            sa = QScrollArea()
            sa.setObjectName("page")
            sa.setWidgetResizable(True)
            sa.setFrameShape(QFrame.NoFrame)
            sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            sa.setWidget(self.inner)
            outer.addWidget(sa)
        else:
            outer.addWidget(self.inner)

    def resizeEvent(self, e):
        side = max(0, (self.width() - self.max_w) // 2)
        self.v.setContentsMargins(side + 22, 6, side + 22, 18)
        super().resizeEvent(e)
