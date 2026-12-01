"""Окно и трей Claude Guard by pxn1kx: боковое меню и страницы Главная / Статистика / Логи / Настройки."""
import ctypes
import ctypes.wintypes
import html
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QEvent, QObject, QPropertyAnimation, Qt, QThread, QTimer, QUrl, Signal,
                            Slot)
from PySide6.QtGui import QAction, QDesktopServices, QFont, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QScrollArea, QSizePolicy,
                               QStackedWidget, QSystemTrayIcon, QTextBrowser, QVBoxLayout, QWidget)

import apps
import guard
import i18n
import monster
import netio
import telemetry
import tg
import updates
from guard import MODE_CLAUDE, MODE_SYSTEM, Snapshot, State
from i18n import tr
from widgets import (P, AppList, Banner, Card, Chips, GlitchButton, GlitchTitle, IconButton, LiveDot, NavButton, PathList,
                     SectionLabel, Segmented, Select, SettingRow, SmallButton, StatTile, Switch, TrafficPanel,
                     ValueLabel, bytes_text, font, rate_text)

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
    guard.APP_DIR.mkdir(parents=True, exist_ok=True)
    PREFS_PATH.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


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


# --- журнал ---

_EXE_PATH = re.compile(r"[A-Za-z]:\\(?:[^\\\n]*\\)+([^\\\n]+?\.(?:exe|dll))", re.I)
# метка слева от строки журнала: по началу сообщения
_TAGS = (("VPN упал", "VPN"), ("VPN вернулся", "VPN"), ("VPN-клиент", "VPN"), ("VPN-адаптер", "VPN"), ("Закрыто при падении", "-EXE"), ("Закрытие программ", "CFG"), ("Адреса Anthropic", "CFG"), ("Дочерн", "CFG"), ("Перезапуск VPN", "CFG"), ("VPN не вернулся", "VPN"), ("Telegram", "CFG"),
         ("Горячая клавиша", "CFG"), ("Параллельные DNS", "CFG"), ("Адрес TUN", "TUN"),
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


# --- фоновый поток ---

class UpdateBridge(QObject):
    """Сигнал из потока проверки обновлений в GUI-поток (сеть может думать до 10 с — окно не ждёт)."""
    done = Signal(object)
    progress = Signal(int, int)
    ready = Signal(str)
    failed = Signal(str)
    build = Signal(str)
    stats = Signal(str)
    view = Signal(object)  # dict от netio.claude_view или текст ошибки
    tg = Signal(str, str)  # (что делали, результат) — ответ Telegram на кнопки «Найти» и «Проверить»


class GuardWorker(QObject):
    """Опрос процессов/сети и работа с WFP — в отдельном потоке, чтобы не дёргать анимации."""
    snapshot = Signal(object)
    toggled = Signal(object)
    scanned = Signal(str, object)

    def __init__(self, g: guard.Guard):
        super().__init__()
        self.g = g

    @Slot()
    def tick(self) -> None:
        self.snapshot.emit(self.g.tick())

    @Slot(bool)
    def set_enabled(self, on: bool) -> None:
        self.g.set_enabled(on)
        self.toggled.emit(self.g.tick())

    @Slot(str)
    def set_mode(self, mode: str) -> None:
        self.g.set_mode(mode)
        self.snapshot.emit(self.g.tick())

    @Slot(bool)
    def set_lan(self, on: bool) -> None:
        self.g.set_allow_lan(on)
        self.snapshot.emit(self.g.tick())

    uninstalled = Signal(object)  # число снятых фильтров или текст ошибки

    @Slot()
    def uninstall(self) -> None:
        try:
            self.uninstalled.emit(self.g.uninstall())
        except OSError as e:
            self.uninstalled.emit(str(e))

    @Slot(bool)
    def set_restart(self, on: bool) -> None:
        self.g.set_restart_vpn(on)
        self.snapshot.emit(self.g.tick())

    @Slot(bool)
    def set_children(self, on: bool) -> None:
        self.g.set_protect_children(on)
        self.snapshot.emit(self.g.tick())

    @Slot(bool)
    def set_smhnr(self, disable: bool) -> None:
        try:
            self.g.set_smhnr(disable)
        except OSError as e:
            logging.getLogger("guard").error("DNS: не удалось изменить политику: %s", e)
        self.snapshot.emit(self.g.tick())

    @Slot(bool)
    def set_anthropic(self, on: bool) -> None:
        self.g.set_guard_anthropic(on)
        self.snapshot.emit(self.g.tick())

    @Slot(bool)
    def set_kill(self, on: bool) -> None:
        self.g.set_kill_on_drop(on)
        self.snapshot.emit(self.g.tick())

    @Slot(str)
    def set_adapter(self, name: str) -> None:
        self.g.set_tun_adapter(name)
        self.snapshot.emit(self.g.tick())

    @Slot(str, str, bool)
    def edit_list(self, which: str, path: str, add: bool) -> None:
        self.g.edit_list(which, path, add)
        self.snapshot.emit(self.g.tick())

    @Slot()
    def drop_all(self) -> None:
        self.g.drop_all_filters()
        self.snapshot.emit(self.g.tick())

    @Slot(str, bool)
    def set_preset(self, pid: str, on: bool) -> None:
        self.g.set_preset(pid, on)
        self.snapshot.emit(self.g.tick())

    @Slot(str)
    def scan(self, kind: str) -> None:
        try:
            res = apps.network_processes() if kind == "net" else apps.installed_programs()
        except OSError as e:
            logging.getLogger("guard").error("Поиск программ: %s", e)
            res = []
        self.scanned.emit(kind, res)


# --- статистика сессии ---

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


# --- страницы ---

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


class HomePage(Page):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.monster = monster.MonsterView()
        self.v.addWidget(self.monster)
        self.title = GlitchTitle()
        self.v.addWidget(self.title)
        self.sub = QLabel()
        self.sub.setAlignment(Qt.AlignCenter)
        self.sub.setWordWrap(True)
        self.sub.setFont(font("mono", 8.6))
        self.v.addWidget(self.sub)
        self.btn = GlitchButton()
        self.btn.setMaximumWidth(620)
        self.btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn.clicked.connect(win.toggle)
        self.v.addWidget(self.btn, 0, Qt.AlignHCenter)
        self.v.addSpacing(4)
        self.grid = QGridLayout()
        self.grid.setSpacing(8)
        self.t_vpn = StatTile(tr("t_vpn"))
        self.t_route = StatTile(tr("t_route"))
        self.t_mode = StatTile(tr("t_mode"))
        self.v.addLayout(self.grid)
        self._cols = 0
        self.traffic = TrafficPanel(tr("traffic"), tr("peak"))
        self.v.addWidget(self.traffic)
        self.v.addSpacing(2)
        self.sec = SectionLabel(tr("sec_protected"))
        self.v.addWidget(self.sec)
        self.chips = Chips()
        self.v.addWidget(self.chips)
        self.v.addStretch(1)
        self._place_tiles(2)

    def _place_tiles(self, cols: int) -> None:
        if cols == self._cols:
            return
        self._cols = cols
        for w in (self.t_vpn, self.t_route, self.t_mode):
            self.grid.removeWidget(w)
        self.grid.addWidget(self.t_vpn, 0, 0)
        self.grid.addWidget(self.t_route, 0, 1)
        if cols == 3:
            self.grid.addWidget(self.t_mode, 0, 2)
        else:
            self.grid.addWidget(self.t_mode, 1, 0, 1, 2)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # монстр — баннер сверху, основное место отдаём статистике
        self.monster.setFixedHeight(max(170, min(300, int(self.height() * 0.30))))
        col = min(self.width(), self.max_w)
        self._place_tiles(3 if col >= 640 else 2)
        self.title.set_pt(26 if self.width() >= 900 else 20)

    def render(self, s: Snapshot, st: SessionStats, win: "MainWindow") -> None:
        sysm = s.system_active
        title = tr({State.ONLINE: "st_online", State.BLOCKED: "st_blocked", State.OFF: "st_off",
                    State.LEAK: "st_leak"}[s.state])
        sub_key = {State.ONLINE: "sub_online_sys" if sysm else "sub_online",
                   State.BLOCKED: "sub_blocked_sys" if sysm else "sub_blocked",
                   State.OFF: "sub_off", State.LEAK: "sub_leak"}[s.state]
        self.monster.set_state(s.state)
        self.title.set_text(title, P.muted if s.state == State.OFF else P.text, animate=win.animate_title)
        sub = tr(sub_key)
        if s.error:
            sub = f"{tr('wfp_error')}: {s.error}"
        elif s.warning == "no_vpn_client":
            sub = tr("warn_no_vpn")
        if sub != self.sub.text():
            self.sub.setText(sub)
        alarm = s.state in (State.LEAK, State.BLOCKED) or s.error or s.warning
        css = f"color: {(P.red_soft if alarm else P.muted).name()};"
        if css != self.sub.styleSheet():  # setStyleSheet дорогой — только при реальной смене
            self.sub.setStyleSheet(css)
        self.btn.setText(tr("btn_off") if s.enabled else tr("btn_on"))
        self.btn.set_danger(s.state == State.LEAK)

        n = s.net
        if n.tun_name:
            self.t_vpn.set(", ".join(n.tun_ips), f"{n.tun_name} · {tr('tun_up') if n.tun_up else tr('tun_down')}",
                           None, P.accent if n.tun_up else P.red)
        else:
            self.t_vpn.set(tr("not_found"), tr("no_tun"), P.red, P.red)
        if n.via_vpn:
            cv = win.claude_view
            sub = f"src {n.route_src}" + (f" · Claude: {cv['loc']}" if cv and cv.get("loc") else "")
            self.t_route.set(tr("via_vpn"), sub, None, P.accent)
        elif n.route_src:
            self.t_route.set(tr("direct"), f"src {n.route_src}", P.red, P.red)
        else:
            self.t_route.set(tr("no_net"), tr("no_route"), P.muted, P.dim)
        mode_txt = tr("mode_system") if s.mode == MODE_SYSTEM else tr("mode_claude")
        self.t_mode.set(mode_txt, tr("mode_sub_on", n=s.filters) if s.enabled else tr("mode_sub_off"),
                        None, P.accent if s.enabled else P.dim)
        self.traffic.push(st.rate[0], st.rate[1], n.tun_name or tr("no_tun"))

        # плашка на программу, а не на каждый exe: у браузеров и IDE их десятки
        items = []
        for gid, name, exes in s.groups:
            name = tr("grp_children") if gid == "children" else name
            n_run = sum(1 for p in exes if os.path.normcase(os.path.abspath(p)) in s.running)
            items.append((f"{name} · {len(exes)}", "\n".join(exes), n_run > 0))
        items.sort(key=lambda it: (not it[2], it[0].lower()))
        self.chips.set_items(items)
        self.sec.set_right(tr("sec_counts", g=len(s.groups), n=len(s.paths), k=len(s.running),
                              f=tr("on") if s.enabled else tr("off")), P.text if s.enabled else P.muted)


class StatsPage(Page):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        self._smhnr_off = False
        self.v.addWidget(_heading(tr("page_stats")))
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(6)
        self.v.addLayout(self.grid)
        self.vals: dict[str, ValueLabel] = {}
        self.groups = []
        for title, keys in (("c_session", ("s_started", "s_uptime")),
                            ("c_vpn", ("s_status", "s_view", "s_since", "s_drops", "s_last_drop", "s_offline")),
                            ("c_traffic", ("s_down", "s_up", "s_now")),
                            ("c_prot", ("s_mode", "s_enabled_since", "s_blocked", "s_attempts", "s_filters",
                                        "s_exe"))):
            box = QWidget()
            bl = _vbox(box, 6)
            bl.addWidget(SectionLabel(tr(title)))
            card = Card()
            for k in keys:
                lab = ValueLabel()
                self.vals[k] = lab
                card.add(SettingRow(tr(k), "", lab))
            bl.addWidget(card)
            bl.addStretch(1)
            self.groups.append(box)
        self._cols = 0
        self.v.addSpacing(6)
        self.v.addWidget(SectionLabel(tr("c_leaks")))
        lc = Card()
        self.leak: dict[str, ValueLabel] = {}
        for k in ("l_view", "l_anth", "l_dns", "l_ipv6", "l_children"):
            self.leak[k] = ValueLabel()
            if k == "l_dns":
                self.dns_btn = SmallButton(tr("fix_btn"))
                self.dns_btn.clicked.connect(self._dns_clicked)
                lc.add(SettingRow(tr(k), "", self.leak[k], self.dns_btn))
            elif k == "l_view":
                vb = SmallButton(tr("check_btn"))
                vb.clicked.connect(win.check_view)
                lc.add(SettingRow(tr(k), tr("l_view_hint"), self.leak[k], vb))
            else:
                lc.add(SettingRow(tr(k), "", self.leak[k]))
        self.v.addWidget(lc)
        self.v.addSpacing(6)
        self.v.addWidget(SectionLabel(tr("traffic_5m")))
        self.chart = TrafficPanel(tr("traffic"), tr("peak"), n=301, height=210)
        self.v.addWidget(self.chart)
        self.v.addStretch(1)
        self._place(1)

    def _place(self, cols: int) -> None:
        if cols == self._cols:
            return
        self._cols = cols
        for g in self.groups:
            self.grid.removeWidget(g)
        for i, g in enumerate(self.groups):
            self.grid.addWidget(g, i // cols, i % cols)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place(2 if min(self.width(), self.max_w) >= 820 else 1)

    def render(self, s: Snapshot, st: SessionStats, view: dict | None = None) -> None:
        now = time.time()
        v = self.vals
        v["s_view"].setText(f"{view['loc']} · {view['ip']}" if view and view.get("loc") else tr("view_unknown"))
        v["s_started"].setText(clock_text(st.started))
        v["s_uptime"].setText(dur_text(now - st.started))
        v["s_status"].setText(tr("s_connected") if s.net.via_vpn else tr("s_disconnected"))
        v["s_status"].set_color(None if s.net.via_vpn else P.red)
        v["s_since"].setText(f"{clock_text(st.vpn_since)} · {dur_text(now - st.vpn_since)}" if st.vpn_since else "—")
        v["s_drops"].setText(str(st.drops))
        v["s_drops"].set_color(P.red if st.drops else None)
        v["s_last_drop"].setText(clock_text(st.last_drop))
        v["s_offline"].setText(dur_text(st.offline))
        v["s_down"].setText(bytes_text(st.rx))
        v["s_up"].setText(bytes_text(st.tx))
        v["s_now"].setText(f"↓ {rate_text(st.rate[0])}   ↑ {rate_text(st.rate[1])}")
        v["s_mode"].setText(tr("opt_system") if s.mode == MODE_SYSTEM else tr("opt_claude"))
        v["s_enabled_since"].setText(clock_text(st.prot_since) if st.prot_since else tr("s_disabled"))
        v["s_blocked"].setText(dur_text(st.blocked))
        self._render_leaks(s, view)
        v["s_attempts"].setText(str(st.attempts))
        v["s_attempts"].set_color(P.red_soft if st.attempts else None)
        v["s_filters"].setText(str(s.filters))
        run = sum(1 for p in s.paths if os.path.normcase(os.path.abspath(p)) in s.running)
        v["s_exe"].setText(f"{len(s.paths)} / {run}")
        self.chart.push(st.rate[0], st.rate[1], s.net.tun_name or tr("no_tun"))


    def _dns_clicked(self) -> None:
        off = self._smhnr_off
        if QMessageBox.question(self, APP_TITLE, tr("confirm_dns_restore" if off else "confirm_dns_fix")) \
                == QMessageBox.Yes:
            self.win.req_smhnr.emit(not off)

    def _render_leaks(self, s: Snapshot, view: dict | None) -> None:
        L, red, ok = self.leak, P.red_soft, None
        if view and view.get("loc"):
            L["l_view"].setText(f"{view['loc']} · {view['ip']}")
            L["l_view"].set_color(ok)
        else:
            L["l_view"].setText(tr("view_unknown"))
            L["l_view"].set_color(P.muted)
        prot = s.enabled and s.guard_anthropic
        L["l_anth"].setText(tr("l_anth_ok") if prot else tr("l_anth_open"))
        L["l_anth"].set_color(ok if prot else red)
        lk = s.leaks or {}
        self._smhnr_off = bool(lk.get("smhnr_off"))
        dns = lk.get("dns") or []
        if not dns:
            L["l_dns"].setText(tr("l_none"))
            L["l_dns"].set_color(ok)
        else:
            where = "; ".join(f"{n} → {', '.join(d[:2])}" for n, d in dns)
            L["l_dns"].setText(where + " · " + tr("l_dns_par_off" if self._smhnr_off else "l_dns_par_on"))
            L["l_dns"].set_color(P.muted if self._smhnr_off else red)
        self.dns_btn.setVisible(bool(dns) or self._smhnr_off)
        self.dns_btn.setText(tr("restore_btn") if self._smhnr_off else tr("fix_btn"))
        v6 = lk.get("ipv6") or []
        if not v6:
            L["l_ipv6"].setText(tr("l_none"))
            L["l_ipv6"].set_color(ok)
        else:
            L["l_ipv6"].setText(f"{v6[0][0]}: {v6[0][1]} · " + tr("l_ipv6_blocked" if s.enabled else "l_ipv6_open"))
            L["l_ipv6"].set_color(P.muted if s.enabled else red)
        if s.protect_children:
            L["l_children"].setText(tr("l_children_on"))
            L["l_children"].set_color(ok)
        elif s.children_free:
            L["l_children"].setText(tr("l_children_free", n=", ".join(s.children_free[:6])))
            L["l_children"].set_color(red)
        else:
            L["l_children"].setText(tr("l_none"))
            L["l_children"].set_color(ok)


class LogsPage(Page):
    def __init__(self, bridge: LogBridge):
        super().__init__(scroll=False)
        self.bridge = bridge
        self.group = None
        head = QHBoxLayout()
        head.addWidget(_heading(tr("page_logs")))
        head.addStretch(1)
        for text, fn in ((tr("copy_btn"), self._copy), (tr("clear"), self._clear), (tr("open_file"), self._open)):
            b = SmallButton(text)
            b.clicked.connect(fn)
            head.addWidget(b, 0, Qt.AlignVCenter)
        self.v.addLayout(head)
        self.tabs = Segmented([tr("tab_all"), tr("tab_vpn"), tr("tab_wfp"), tr("tab_exe"), tr("tab_err")])
        self.tabs.changed.connect(self._set_group)
        self.v.addWidget(self.tabs)
        self.view = QPlainTextEdit(readOnly=True)
        self.view.setMaximumBlockCount(1000)
        self.view.setFont(font("mono", 8.6))
        self.v.addWidget(self.view, 1)
        self._fill()
        bridge.line.connect(self._append)

    def _set_group(self, i: int) -> None:
        self.group = LOG_GROUPS[i]
        self._fill()

    def _fill(self) -> None:
        self.view.clear()
        for e in self.bridge.entries:
            if log_match(e, self.group):
                self.view.appendHtml(log_html(e))

    def _append(self, e: dict) -> None:
        if log_match(e, self.group):
            self.view.appendHtml(log_html(e))

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.view.toPlainText())

    def _clear(self) -> None:
        self.bridge.entries.clear()
        self.view.clear()

    def _open(self) -> None:
        f = guard.APP_DIR / "guard.log"
        if f.exists():
            os.startfile(f)


class AppsPage(Page):
    """Какие программы держать только на VPN: пресеты, свои пути и поиск по ПК."""

    def __init__(self, win: "MainWindow"):
        super().__init__(max_w=980)
        self.win = win
        self._kind: str | None = None
        self._raw: list[dict] = []
        self._snap: Snapshot | None = None
        self.v.addWidget(_heading(tr("page_apps")))

        self.v.addSpacing(4)
        self.v.addWidget(SectionLabel(tr("g_presets")))
        card = Card()
        self.v.addWidget(card)
        self.presets: dict[str, tuple[SettingRow, Switch]] = {}
        for pr in apps.PRESETS:
            sw = Switch()
            sw.toggled.connect(lambda on, pid=pr.id: win.req_preset.emit(pid, on))
            row = card.add(SettingRow(pr.name, tr("p_none"), sw))
            self.presets[pr.id] = (row, sw)

        self.v.addSpacing(4)
        self.v.addWidget(SectionLabel(tr("g_own")))
        card = Card()
        self.v.addWidget(card)
        bf, be = SmallButton(tr("add_folder")), SmallButton(tr("add_exe"))
        bf.clicked.connect(lambda: win.pick_path("custom_paths", folder=True))
        be.clicked.connect(lambda: win.pick_path("custom_paths", folder=False))
        card.add(SettingRow(tr("r_own"), tr("r_own_hint"), bf, be))
        self.own = PathList(tr("own_empty"))
        self.own.removed.connect(lambda p: win.req_list.emit("custom_paths", p, False))
        card.add(_padded(self.own))

        self.v.addSpacing(4)
        self.v.addWidget(SectionLabel(tr("g_scan")))
        card = Card()
        self.v.addWidget(card)
        bn, bi = SmallButton(tr("scan_net")), SmallButton(tr("scan_inst"))
        bn.clicked.connect(lambda: self._scan("net"))
        bi.clicked.connect(lambda: self._scan("inst"))
        card.add(SettingRow(tr("g_scan"), tr("r_scan_hint"), bn, bi))
        self.filter = QLineEdit()
        self.filter.setPlaceholderText(tr("scan_filter"))
        self.filter.setFont(font("mono", 8.6))
        self.filter.textChanged.connect(self._refill)
        self.results = AppList(tr("scan_idle"))
        self.results.labels = {"add": tr("act_add"), "protected": tr("st_protected"), "vpn": tr("st_vpn"),
                               "system": tr("st_system")}
        self.results.add.connect(lambda p: win.req_list.emit("custom_paths", p, True))
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(10, 4, 10, 10)
        bl.setSpacing(8)
        bl.addWidget(self.filter)
        bl.addWidget(self.results)
        card.add(box)
        self.v.addStretch(1)

    def _scan(self, kind: str) -> None:
        self._kind, self._raw = kind, []
        self.results.set_items([], tr("scan_busy"))
        self.win.req_scan.emit(kind)

    def on_scanned(self, kind: str, res: list) -> None:
        if kind == self._kind:
            self._raw = res
            self._refill()

    def _status(self, path: str, is_dir: bool) -> str:
        s = self._snap
        norm = lambda p: os.path.normcase(os.path.abspath(p))  # noqa: E731
        n = norm(path)
        vpn = {norm(p) for p in s.vpn_apps} if s else set()
        prot = {norm(p) for p in s.paths} if s else set()
        if n.startswith(apps.WINDIR):
            return "system"
        if is_dir:
            pre = n.rstrip("\\") + "\\"
            if any(v.startswith(pre) for v in vpn):
                return "vpn"
            return "protected" if any(p.startswith(pre) for p in prot) else "add"
        if n in vpn:
            return "vpn"
        return "protected" if n in prot else "add"

    def _refill(self) -> None:
        if self._kind is None:
            return
        q = self.filter.text().strip().lower()
        items = []
        for e in self._raw:
            if q and q not in e["name"].lower() and q not in e["path"].lower():
                continue
            if self._kind == "net":
                info = tr("conns", n=e["conns"], h=e["hosts"])
                status = self._status(e["path"], False)
            else:
                info = tr("src_store") if e.get("source") == "store" else ""
                status = self._status(e["path"], True)
            items.append({"name": e["name"], "path": e["path"], "info": info, "status": status})
            if len(items) >= 150:  # дальше — фильтром
                break
        self.results.set_items(items, tr("scan_nothing"))

    def render(self, s: Snapshot) -> None:
        self._snap = s
        for st in s.presets:
            row, sw = self.presets[st["id"]]
            if sw.isChecked() != st["enabled"]:
                sw.set_silent(st["enabled"])
            hint = tr("p_found", n=st["found"]) if st["found"] else tr("p_none")
            if st["running"]:
                hint += " · " + tr("p_running", n=st["running"])
            if row.hint.text() != hint:
                row.hint.setText(hint)
        self.own.set_items([(p, True) for p in s.custom_paths])
        if self._raw:
            self._refill()


class SettingsPage(Page):
    def __init__(self, win: "MainWindow"):
        super().__init__(max_w=900)
        self.win = win
        self.v.addWidget(_heading(tr("page_settings")))

        def group(title: str) -> Card:
            self.v.addSpacing(4)
            self.v.addWidget(SectionLabel(tr(title)))
            card = Card()
            self.v.addWidget(card)
            return card

        g = group("g_protect")
        self.mode = Select([tr("opt_claude"), tr("opt_system")])
        self.mode.changed.connect(win.on_mode)
        g.add(SettingRow(tr("r_mode"), tr("r_mode_hint"), self.mode))
        self.lan = Switch()
        self.lan.toggled.connect(win.req_lan.emit)
        g.add(SettingRow(tr("r_lan"), tr("r_lan_hint"), self.lan))
        self.anth = Switch()
        self.anth.toggled.connect(win.req_anthropic.emit)
        g.add(SettingRow(tr("r_anth"), tr("r_anth_hint"), self.anth))
        self.children = Switch()
        self.children.toggled.connect(win.req_children.emit)
        g.add(SettingRow(tr("r_children"), tr("r_children_hint"), self.children))
        self.kill = Switch()
        self.kill.toggled.connect(win.req_kill.emit)
        g.add(SettingRow(tr("r_kill"), tr("r_kill_hint"), self.kill))
        self.restart = Switch()
        self.restart.toggled.connect(win.req_restart.emit)
        g.add(SettingRow(tr("r_restart"), tr("r_restart_hint"), self.restart))
        self.hotkey = Switch()
        self.hotkey.set_silent(win.prefs.get("hotkey", False))
        self.hotkey.toggled.connect(win.on_hotkey)
        g.add(SettingRow(tr("r_hotkey"), tr("r_hotkey_hint"), self.hotkey))
        self.notify = Switch()
        self.notify.set_silent(win.prefs["notify"])
        self.notify.toggled.connect(win.on_notify)
        g.add(SettingRow(tr("r_notify"), tr("r_notify_hint"), self.notify))
        self.auto = Switch()
        self.auto.set_silent(guard.autostart_enabled())
        self.auto.toggled.connect(win.on_autostart)
        g.add(SettingRow(tr("r_autostart"), tr("r_autostart_hint"), self.auto))

        g = group("g_vpn")
        self.adapter = Select([tr("tun_auto_none")])
        self.adapter.changed.connect(lambda i: win.req_adapter.emit(self._adapter_names[i]))
        self._adapter_names = [""]
        g.add(SettingRow(tr("r_adapter"), tr("r_adapter_hint"), self.adapter))
        bv = SmallButton(tr("add_exe"))
        bv.clicked.connect(lambda: win.pick_path("vpn_apps", folder=False))
        g.add(SettingRow(tr("r_vpn"), tr("r_vpn_hint"), bv))
        self.vpn = PathList(tr("vpn_empty"))
        self.vpn.removed.connect(lambda p: win.req_list.emit("vpn_apps", p, False))
        g.add(_padded(self.vpn))

        g = group("g_tg")
        self.tg_on = Switch()
        self.tg_on.set_silent(win.prefs.get("tg_on", False))
        self.tg_on.toggled.connect(lambda on: win.set_pref("tg_on", on))
        g.add(SettingRow(tr("r_tg"), tr("r_tg_hint"), self.tg_on))
        self.tg_token = QLineEdit(win.prefs.get("tg_token", ""))
        self.tg_token.setEchoMode(QLineEdit.Password)
        self.tg_token.setPlaceholderText("123456:ABC…")
        self.tg_token.setMinimumWidth(200)
        self.tg_token.editingFinished.connect(lambda: win.set_pref("tg_token", self.tg_token.text().strip()))
        g.add(SettingRow(tr("r_tg_token"), tr("r_tg_token_hint"), self.tg_token))
        self.tg_chat = QLineEdit(win.prefs.get("tg_chat", ""))
        self.tg_chat.setMinimumWidth(140)
        self.tg_chat.editingFinished.connect(lambda: win.set_pref("tg_chat", self.tg_chat.text().strip()))
        fb = SmallButton(tr("tg_find"))
        fb.clicked.connect(win.tg_find)
        g.add(SettingRow(tr("r_tg_chat"), tr("r_tg_chat_hint"), self.tg_chat, fb))
        tb = SmallButton(tr("tg_test"))
        tb.clicked.connect(win.tg_test)
        g.add(SettingRow(tr("r_tg_test"), "", tb))

        g = group("g_ui")
        langs = Select(["Русский", "English"], i18n.LANGS.index(i18n.lang()))
        langs.changed.connect(lambda i: win.on_lang(i18n.LANGS[i]))
        g.add(SettingRow(tr("r_lang"), "", langs))
        themes = Select([tr("th_black"), tr("th_graphite"), tr("th_light")], THEMES.index(P.name))
        themes.changed.connect(lambda i: win.on_theme(THEMES[i]))
        g.add(SettingRow(tr("r_theme"), "", themes))

        g = group("g_about")
        g.add(SettingRow(tr("r_installed"), "", ValueLabel(f"v{guard.__version__}")))
        self.v_build = ValueLabel()
        g.add(SettingRow(tr("r_build"), "", self.v_build))
        self.render_build(win.build_state)
        gh = SmallButton(tr("github_btn"))
        gh.clicked.connect(lambda: win.open_url(updates.HOME))
        g.add(SettingRow(tr("r_free"), tr("r_free_hint"), gh))
        self.v_latest = ValueLabel(tr("not_checked"))
        g.add(SettingRow(tr("r_latest"), "", self.v_latest))
        prev = updates.prev_exe() if updates.can_self_update() else None
        if prev is not None and prev.is_file():
            pv = updates.file_version(prev)
            rb = SmallButton(tr("rollback_btn"))
            rb.clicked.connect(lambda: win.rollback(pv))
            g.add(SettingRow(tr("r_prev"), tr("r_prev_hint", v=pv or "?"), rb))
        self.check_btn = SmallButton(tr("check_btn"))
        self.check_btn.clicked.connect(lambda: win.check_updates(manual=True))
        g.add(SettingRow(tr("r_check"), tr("r_check_hint"), self.check_btn))
        self.autocheck = Switch()
        self.autocheck.set_silent(win.prefs.get("autocheck", True))
        self.autocheck.toggled.connect(win.on_autocheck)
        g.add(SettingRow(tr("r_autocheck"), tr("r_autocheck_hint"), self.autocheck))
        self.stats = Switch()
        self.stats.set_silent(win.prefs.get("stats", True))
        self.stats.toggled.connect(win.on_stats)
        g.add(SettingRow(tr("r_stats"), tr("r_stats_hint"), self.stats))
        self.notes_box = QWidget()
        nl = QVBoxLayout(self.notes_box)
        nl.setContentsMargins(16, 8, 16, 14)
        nl.setSpacing(8)
        self.notes_title = QLabel()
        self.notes_title.setFont(font("display", 10.5, QFont.DemiBold))
        self.notes = QTextBrowser()
        self.notes.setOpenExternalLinks(True)
        self.notes.setFont(font("mono", 8.6))
        self.notes.setMinimumHeight(150)
        self.notes.setMaximumHeight(260)
        self.notes.document().setDefaultStyleSheet(f"a {{ color: {P.red_soft.name()}; }}")
        btns = QHBoxLayout()
        self.upd_btn = SmallButton(tr("update_btn"), danger=True)
        self.upd_btn.clicked.connect(win.start_update)
        self.dl_btn, rel_btn = SmallButton(tr("download")), SmallButton(tr("open_release"))
        self.dl_btn.clicked.connect(lambda: win.open_url(win.update_info.download))
        rel_btn.clicked.connect(lambda: win.open_url(win.update_info.url))
        btns.addWidget(self.upd_btn)
        btns.addWidget(self.dl_btn)
        btns.addWidget(rel_btn)
        btns.addStretch(1)
        nl.addWidget(self.notes_title)
        nl.addWidget(self.notes)
        nl.addLayout(btns)
        self.notes_box.setVisible(False)
        g.add(self.notes_box)
        self.render_update(win.update_info, win.update_busy)

        g = group("g_versions")
        self.ver: dict[str, ValueLabel] = {}
        for k, title in (("desktop", tr("v_desktop")), ("code", tr("v_code")), ("updated", tr("v_updated"))):
            self.ver[k] = ValueLabel()
            g.add(SettingRow(title, "", self.ver[k]))

        g = group("g_other")
        bo = SmallButton(tr("open"))
        bo.clicked.connect(lambda: os.startfile(guard.APP_DIR))
        g.add(SettingRow(tr("r_folder"), str(guard.APP_DIR), bo))
        bd = SmallButton(tr("drop"), danger=True)
        bd.clicked.connect(win.on_drop)
        g.add(SettingRow(tr("r_drop"), tr("r_drop_hint"), bd))
        bu = SmallButton(tr("uninstall_btn"), danger=True)
        bu.clicked.connect(win.on_uninstall)
        g.add(SettingRow(tr("r_uninstall"), tr("r_uninstall_hint"), bu))
        self.v.addStretch(1)

    def render_build(self, state: str | None) -> None:
        self.v_build.setText(tr(f"build_{state or 'checking'}"))
        self.v_build.set_color(P.red_soft if state == updates.BUILD_UNOFFICIAL
                               else None if state == updates.BUILD_OFFICIAL else P.muted)

    def render_update(self, info: "updates.UpdateInfo | None", busy: bool) -> None:
        self.check_btn.setEnabled(not busy)
        show_notes = False
        if busy:
            self.v_latest.setText(tr("checking"))
            self.v_latest.set_color(P.muted)
        elif info is None:
            self.v_latest.setText(tr("not_checked"))
            self.v_latest.set_color(P.muted)
        elif not info.ok:
            self.v_latest.setText(tr("upd_err", e=info.error))
            self.v_latest.set_color(P.red_soft)
        elif not info.latest:
            self.v_latest.setText(tr("upd_no_releases"))
            self.v_latest.set_color(P.muted)
        else:
            state = tr("upd_avail", v=info.latest) if info.newer else tr("upd_none")
            self.v_latest.setText(f"{info.latest} · {info.published} — {state}")
            self.v_latest.set_color(P.red_soft if info.newer else None)
            self.notes_title.setText(tr("whats_new", v=info.latest))
            self.notes.setMarkdown(info.notes or "—")
            can = info.newer and bool(info.download)
            # в exe — обновление в один клик; из исходников остаётся ссылка на загрузку
            self.upd_btn.setVisible(can and updates.can_self_update())
            self.dl_btn.setVisible(can and not updates.can_self_update())
            show_notes = True
        self.notes_box.setVisible(show_notes)

    def render(self, s: Snapshot) -> None:
        self.mode.set_index(1 if s.mode == MODE_SYSTEM else 0)
        if self.lan.isChecked() != s.allow_lan:
            self.lan.set_silent(s.allow_lan)
        if self.anth.isChecked() != s.guard_anthropic:
            self.anth.set_silent(s.guard_anthropic)
        if self.children.isChecked() != s.protect_children:
            self.children.set_silent(s.protect_children)
        if self.restart.isChecked() != s.restart_vpn:
            self.restart.set_silent(s.restart_vpn)
        if self.kill.isChecked() != s.kill_on_drop:
            self.kill.set_silent(s.kill_on_drop)
        self.vpn.set_items([(p, True) for p in s.vpn_apps])
        ips = dict(s.net.adapters)
        names = list(ips)
        if s.tun_adapter and s.tun_adapter not in ips:
            names.append(s.tun_adapter)  # выбранный, но сейчас отключённый — чтобы выбор не «пропадал»
        auto = tr("tun_auto", n=s.net.tun_name) if not s.tun_adapter and s.net.tun_name else tr("tun_auto_none")
        labels = [auto, *(f"{n} · {ips[n][0]}" if ips.get(n) else f"{n} · {tr('tun_absent')}" for n in names)]
        self._adapter_names = ["", *names]
        self.adapter.set_options(labels, self._adapter_names.index(s.tun_adapter))
        self.ver["desktop"].setText(s.versions.get("desktop") or tr("v_none"))
        self.ver["code"].setText(s.versions.get("code") or tr("v_none"))
        self.ver["updated"].setText(s.versions_updated or "—")


class SideBar(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.setObjectName("side")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedWidth(68)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 14, 8, 12)
        lay.setSpacing(6)
        logo = QLabel()
        logo.setPixmap(monster.icon_for(State.ONLINE).pixmap(34, 34))
        logo.setAlignment(Qt.AlignCenter)
        lay.addWidget(logo)
        lay.addSpacing(14)
        self.buttons: list[NavButton] = []
        for i, kind in enumerate(PAGES):
            b = NavButton(kind, tr(f"nav_{kind}"))
            b.clicked.connect(lambda _=False, i=i: win.go(i))
            lay.addWidget(b, 0, Qt.AlignHCenter)
            self.buttons.append(b)
        lay.addStretch(1)
        ver = QLabel(f"v{guard.__version__}")
        ver.setAlignment(Qt.AlignCenter)
        ver.setFont(font("mono", 7))
        ver.setStyleSheet(f"color: {P.dim.name()};")
        lay.addWidget(ver)

    def select(self, i: int) -> None:
        for j, b in enumerate(self.buttons):
            b.setChecked(i == j)


# --- окно ---

class MainWindow(QWidget):
    req_tick = Signal()
    req_enable = Signal(bool)
    req_mode = Signal(str)
    req_lan = Signal(bool)
    req_adapter = Signal(str)
    req_kill = Signal(bool)
    req_anthropic = Signal(bool)
    req_uninstall = Signal()
    req_children = Signal(bool)
    req_restart = Signal(bool)
    req_smhnr = Signal(bool)
    req_list = Signal(str, str, bool)
    req_drop = Signal()
    req_preset = Signal(str, bool)
    req_scan = Signal(str)

    def __init__(self, g: guard.Guard, log_bridge: LogBridge):
        super().__init__()
        self.setObjectName("root")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setWindowTitle(APP_TITLE)
        self.prefs = load_prefs()
        i18n.set_lang(self.prefs["lang"])
        P.set(self.prefs["theme"])
        QApplication.instance().setStyleSheet(stylesheet())
        self.bridge = log_bridge
        self.stats = SessionStats()
        self._enabled = g.enabled
        self._toggle_pending = False
        self._prev_state: State | None = None
        self._last: Snapshot | None = None
        self._tray_hint_shown = False
        self._quitting = False
        self._page = 0
        self.animate_title = False
        self._root = QHBoxLayout(self)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(0)
        self._body: QWidget | None = None
        self.update_info: updates.UpdateInfo | None = None
        self.update_busy = False
        self._tray_url = ""  # куда вести по клику на уведомление об обновлении
        self._upd = UpdateBridge()
        self._upd.done.connect(self._on_update)
        self._upd.progress.connect(self._on_upd_progress)
        self._upd.ready.connect(self._on_upd_ready)
        self._upd.failed.connect(self._on_upd_failed)
        self._upd.build.connect(self._on_build)
        self._upd.stats.connect(self._on_stats)
        self._upd.view.connect(self._on_view)
        self.claude_view: dict | None = None
        self._view_busy = False
        self._stats_busy = False
        self.installing = False
        self.build_state: str | None = None  # None — ещё проверяется
        self._build_busy = False

        self.tray = QSystemTrayIcon(self)
        self.tray_menu = QMenu()
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.messageClicked.connect(self._on_tray_message)

        QShortcut(QKeySequence("F11"), self, activated=self.toggle_fullscreen)
        QShortcut(QKeySequence("Esc"), self, activated=lambda: self.isFullScreen() and self.showNormal())
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(320)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)

        self._build()
        # первый снимок синхронно — окно открывается уже заполненным
        self.render(g.tick())

        self._thread = QThread(self)
        self._worker = GuardWorker(g)
        self._worker.moveToThread(self._thread)
        self.req_tick.connect(self._worker.tick)
        self.req_enable.connect(self._worker.set_enabled)
        self.req_mode.connect(self._worker.set_mode)
        self.req_lan.connect(self._worker.set_lan)
        self.req_adapter.connect(self._worker.set_adapter)
        self.req_kill.connect(self._worker.set_kill)
        self.req_anthropic.connect(self._worker.set_anthropic)
        self.req_uninstall.connect(self._worker.uninstall)
        self.req_children.connect(self._worker.set_children)
        self.req_restart.connect(self._worker.set_restart)
        self._upd.tg.connect(self._on_tg)
        self.req_smhnr.connect(self._worker.set_smhnr)
        self._worker.uninstalled.connect(self._on_uninstalled)
        self.req_list.connect(self._worker.edit_list)
        self.req_drop.connect(self._worker.drop_all)
        self.req_preset.connect(self._worker.set_preset)
        self.req_scan.connect(self._worker.scan)
        self._worker.scanned.connect(lambda kind, res: self.appsp.on_scanned(kind, res))
        self._worker.snapshot.connect(self.render)
        self._worker.toggled.connect(self._on_toggled)
        self._thread.start()
        QApplication.instance().aboutToQuit.connect(self._stop_worker)
        self.timer = QTimer(self, interval=1000, timeout=self.req_tick.emit)
        self.timer.start()
        self._upd_timer = QTimer(self, interval=6 * 3600 * 1000, timeout=lambda: self.check_updates(False))
        if self.prefs.get("autocheck", True):
            self._upd_timer.start()
            QTimer.singleShot(8000, lambda: self.check_updates(False))
        QTimer.singleShot(20000, updates.cleanup_old)
        QTimer.singleShot(5000, self.verify_build)
        # раз в сутки: таймер раз в час только проверяет, наступил ли новый день
        self._stats_timer = QTimer(self, interval=3600 * 1000, timeout=self.send_stats)
        self._stats_timer.start()
        QTimer.singleShot(30000, self.send_stats)
        # «что видит Claude» — раз в 5 минут и сразу после возврата VPN
        self._view_timer = QTimer(self, interval=5 * 60 * 1000, timeout=self.check_view)
        self._view_timer.start()
        QTimer.singleShot(6000, self.check_view)
        if "--after-update" in sys.argv:
            logging.getLogger("guard").info("Обновление установлено: v%s", guard.__version__)
            QTimer.singleShot(2500, lambda: self.tray.showMessage(APP_TITLE, tr("upd_done", v=guard.__version__),
                                                                  self.tray.icon(), 6000))

        self.tray.show()
        self._apply_hotkey()
        self.setMinimumSize(560, 600)
        avail = self.screen().availableGeometry().height() if self.screen() else 1000
        self.resize(600, min(940, avail - 60))

    # --- сборка интерфейса (заново при смене языка/темы) ---

    def _build(self) -> None:
        if self._body is not None:
            self._root.removeWidget(self._body)
            self._body.deleteLater()
        self._body = QWidget()
        lay = QHBoxLayout(self._body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.side = SideBar(self)
        lay.addWidget(self.side)
        line = QFrame()
        line.setObjectName("vline")
        line.setFixedWidth(1)
        lay.addWidget(line)

        content = QWidget()
        cv = _vbox(content, 0)
        top = QHBoxLayout()
        top.setContentsMargins(22, 14, 18, 8)
        names = _vbox(spacing=0)
        t1 = QLabel("CLAUDE GUARD")
        t1.setFont(font("display", 15, QFont.Bold, 5))
        t1.setMinimumWidth(t1.sizeHint().width())  # название не поджимаем, ужимается остальное
        t2 = QLabel("by pxn1kx")
        t2.setFont(font("mono", 8, QFont.Normal, 2))
        t2.setStyleSheet(f"color: {P.muted.name()};")
        names.addWidget(t1)
        names.addWidget(t2)
        top.addLayout(names)
        top.addStretch(1)
        self.live = LiveDot()
        top.addWidget(self.live, 0, Qt.AlignVCenter)
        self.fs_btn = IconButton(tr("fullscreen"))
        self.fs_btn.set_full(self.isFullScreen())
        self.fs_btn.clicked.connect(self.toggle_fullscreen)
        self.upd_btn = SmallButton("", danger=True)
        self.upd_btn.clicked.connect(lambda: self.go(PAGES.index("settings")))
        self.upd_btn.setVisible(False)
        top.addWidget(self.upd_btn, 0, Qt.AlignVCenter)
        top.addSpacing(6)
        top.addWidget(self.fs_btn, 0, Qt.AlignVCenter)
        cv.addLayout(top)

        self.banners = QWidget()
        bl = _vbox(self.banners, 8)
        bl.setContentsMargins(22, 0, 18, 8)
        get = SmallButton(tr("ban_get"), danger=True)
        get.clicked.connect(lambda: self.open_url(updates.RELEASES + "/latest"))
        self.ban_bad = Banner(tr("ban_bad"), tr("ban_bad_hint"), get, danger=True)
        gh, ok = SmallButton(tr("github_btn")), SmallButton(tr("ban_ok"))
        gh.clicked.connect(lambda: self.open_url(updates.HOME))
        ok.clicked.connect(self._ack_free)
        self.ban_free = Banner(tr("ban_free"), tr("ban_free_hint"), gh, ok)
        bl.addWidget(self.ban_bad)
        bl.addWidget(self.ban_free)
        cv.addWidget(self.banners)

        self.stack = QStackedWidget()
        self.home = HomePage(self)
        self.appsp = AppsPage(self)
        self.statsp = StatsPage(self)
        self.logs = LogsPage(self.bridge)
        self.settings = SettingsPage(self)
        for p in (self.home, self.appsp, self.statsp, self.logs, self.settings):
            self.stack.addWidget(p)
        cv.addWidget(self.stack, 1)
        lay.addWidget(content, 1)
        self._root.addWidget(self._body)

        self.tray_menu.clear()
        self.tray_menu.addAction(QAction(tr("tray_open"), self, triggered=self.show_window))
        self.tray_toggle = QAction("", self, triggered=self.toggle)
        self.tray_menu.addAction(self.tray_toggle)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(QAction(tr("tray_quit"), self, triggered=self.quit))

        self.stack.setCurrentIndex(self._page)
        self.side.select(self._page)
        self._apply_update_badge()
        self._apply_banners()
        _dark_titlebar(self)
        if self._last is not None:
            self._prev_state = None
            self.render(self._last)

    def go(self, i: int) -> None:
        self.side.select(i)
        if i == self._page:
            return
        self._page = i
        self.stack.setCurrentIndex(i)
        w = self.stack.currentWidget()
        eff = QGraphicsOpacityEffect(w)
        w.setGraphicsEffect(eff)
        anim = QPropertyAnimation(eff, b"opacity", w)
        anim.setDuration(180)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(lambda: w.setGraphicsEffect(None))  # эффект тормозит кастомную отрисовку
        anim.start()

    # --- реакции настроек ---

    def on_mode(self, i: int) -> None:
        if i == 0:
            self.req_mode.emit(MODE_CLAUDE)
            return
        apps = sorted({os.path.basename(p) for p in (self._last.vpn_apps if self._last else []) if os.path.isfile(p)})
        if not apps:
            QMessageBox.warning(self, APP_TITLE, tr("no_vpn_client"))
            self.settings.mode.set_index(0)
            return
        if QMessageBox.question(self, APP_TITLE, tr("confirm_system", apps=", ".join(apps))) == QMessageBox.Yes:
            self.req_mode.emit(MODE_SYSTEM)
        else:
            self.settings.mode.set_index(0)

    # --- обновления ---

    def check_updates(self, manual: bool = False) -> None:
        if self.update_busy:
            return
        self.update_busy = True
        self.settings.render_update(self.update_info, True)
        threading.Thread(target=lambda: self._upd.done.emit(updates.check()), daemon=True).start()

    def _on_update(self, info: updates.UpdateInfo) -> None:
        self.update_busy = False
        self.update_info = info
        self.settings.render_update(info, False)
        self._apply_update_badge()
        if self.build_state == updates.BUILD_UNKNOWN:  # при старте не было сети — пробуем заодно с обновлениями
            self.verify_build()
        # пуш про каждую новую версию — один раз, иначе надоест каждые 6 часов
        if info.ok and info.newer and self.prefs.get("notified") != info.latest:
            self.prefs["notified"] = info.latest
            save_prefs(self.prefs)
            # в exe клик ведёт к кнопке «Обновить», из исходников — на загрузку
            self._tray_url = "settings" if updates.can_self_update() else (info.download or info.url)
            self.tray.showMessage(APP_TITLE, tr("tray_update", v=info.latest), self.tray.icon(), 10000)

    def start_update(self) -> None:
        info = self.update_info
        if self.installing or not (info and info.newer and info.download):
            return
        self.installing = True
        self.settings.upd_btn.setEnabled(False)
        self.settings.check_btn.setEnabled(False)
        logging.getLogger("guard").info("Обновление до %s: скачиваю %s", info.latest, info.download)

        def run():
            try:
                path = updates.download(info, lambda d, t: self._upd.progress.emit(d, t))
                self._upd.ready.emit(str(path))
            except (OSError, ValueError) as e:
                self._upd.failed.emit(str(e))
        threading.Thread(target=run, daemon=True).start()

    def _on_upd_progress(self, done: int, total: int) -> None:
        self.settings.v_latest.setText(tr("upd_downloading", d=bytes_text(done), t=bytes_text(total) if total else "?"))
        self.settings.v_latest.set_color(None)

    def _on_upd_ready(self, path: str) -> None:
        self.settings.v_latest.setText(tr("upd_installing"))
        logging.getLogger("guard").info("Обновление до %s: SHA-256 совпал, перезапускаюсь", self.update_info.latest)
        try:
            updates.install_and_restart(Path(path))
        except OSError as e:
            self._on_upd_failed(str(e))
            return
        self.quit()  # новая копия ждёт выхода этой и забирает мьютекс; фильтры WFP всё это время на месте

    def rollback(self, version: str) -> None:
        if self.installing or QMessageBox.question(self, APP_TITLE, tr("confirm_rollback", v=version or "?")) \
                != QMessageBox.Yes:
            return
        self.installing = True
        logging.getLogger("guard").info("Обновление: откат на v%s", version or "?")
        try:
            updates.rollback()
        except OSError as e:
            self._on_upd_failed(str(e))
            return
        self.quit()

    def on_uninstall(self) -> None:
        if QMessageBox.question(self, APP_TITLE, tr("confirm_uninstall")) == QMessageBox.Yes:
            self.timer.stop()  # тики вернули бы фильтры, пока воркер их снимает
            self.req_uninstall.emit()

    def _on_uninstalled(self, res: object) -> None:
        if isinstance(res, str):
            self.timer.start()
            QMessageBox.critical(self, APP_TITLE, f"{tr('uninstall_failed')}\n{res}")
            return
        # лог открыт, а запущенный exe не удалить — чистим отдельным cmd, когда процесс уже выйдет
        parts = [f'rmdir /s /q "{guard.APP_DIR}"']
        if updates.can_self_update():
            exe = Path(sys.executable)
            parts += [f'del /f /q "{exe}"', f'del /f /q "{updates.prev_exe()}"',
                      f'del /f /q "{exe.with_name(exe.stem + ".download")}"']
        subprocess.Popen(["cmd", "/c", "ping -n 3 127.0.0.1 >nul & " + " & ".join(parts)],
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS)
        QMessageBox.information(self, APP_TITLE, tr("uninstall_done", n=res))
        self.quit()

    def _on_upd_failed(self, msg: str) -> None:
        self.installing = False
        logging.getLogger("guard").error("Обновление не удалось: %s", msg)
        self.settings.render_update(self.update_info, False)
        self.settings.upd_btn.setEnabled(True)
        QMessageBox.critical(self, APP_TITLE, f"{tr('upd_failed')}\n{msg}")

    def verify_build(self) -> None:
        if self._build_busy:
            return
        self._build_busy = True
        threading.Thread(target=lambda: self._upd.build.emit(updates.verify_build()), daemon=True).start()

    def _on_build(self, state: str) -> None:
        self._build_busy = False
        first = self.build_state is None
        self.build_state = state
        self.settings.render_build(state)
        self._apply_banners()
        log = logging.getLogger("guard")
        if state == updates.BUILD_UNOFFICIAL:
            log.warning("Сборка не совпадает с релизом v%s на GitHub — exe мог быть изменён", guard.__version__)
            if first:
                self._tray_url = updates.RELEASES + "/latest"
                self.tray.showMessage(APP_TITLE, f"{tr('ban_bad')}. {tr('ban_bad_hint')}", QSystemTrayIcon.Warning,
                                      10000)
        elif state == updates.BUILD_OFFICIAL:
            log.info("Сборка официальная: SHA-256 совпал с релизом v%s", guard.__version__)

    def check_view(self) -> None:
        if self._view_busy:
            return
        self._view_busy = True

        def run():
            try:
                res: object = netio.claude_view()
            except (OSError, ValueError) as e:
                res = str(e)
            self._upd.view.emit(res)
        threading.Thread(target=run, daemon=True).start()

    def _on_view(self, res: object) -> None:
        self._view_busy = False
        if not isinstance(res, dict) or not res.get("loc"):
            return  # нет VPN или claude.ai не ответил — оставляем прошлый результат
        prev = self.prefs.get("claude_loc", "")
        self.claude_view = res
        if res["loc"] != prev:
            log = logging.getLogger("guard")
            log.warning("Claude видит страну %s (IP %s)%s", res["loc"], res["ip"], f", было {prev}" if prev else "")
            if prev:
                self._notify(tr("tray_view", loc=res["loc"], prev=prev), True)
            self.prefs["claude_loc"] = res["loc"]
            save_prefs(self.prefs)
        if self._last is not None:
            self.render(self._last)

    def send_stats(self) -> None:
        today = time.strftime("%Y-%m-%d")
        # считаем только настоящие установки (exe), запуски из исходников при разработке — нет
        if (not updates.can_self_update() or not self.prefs.get("stats", True) or self._stats_busy
                or self.prefs.get("stats_day") == today):
            return
        if not self.prefs.get("stats_id"):
            self.prefs["stats_id"] = uuid.uuid4().hex
            save_prefs(self.prefs)
        self._stats_busy = True
        sid = self.prefs["stats_id"]
        threading.Thread(target=lambda: self._upd.stats.emit(today if telemetry.ping(sid) else ""),
                         daemon=True).start()

    def _on_stats(self, day: str) -> None:
        self._stats_busy = False
        if day:
            self.prefs["stats_day"] = day
            save_prefs(self.prefs)

    def on_stats(self, on: bool) -> None:
        self.prefs["stats"] = on
        save_prefs(self.prefs)
        self.send_stats()

    def _apply_banners(self) -> None:
        bad = self.build_state == updates.BUILD_UNOFFICIAL
        free = not bad and not self.prefs.get("free_ack")
        self.ban_bad.setVisible(bad)
        self.ban_free.setVisible(free)
        self.banners.setVisible(bad or free)

    def _ack_free(self) -> None:
        self.prefs["free_ack"] = True
        save_prefs(self.prefs)
        self._apply_banners()

    def _apply_update_badge(self) -> None:
        info = self.update_info
        newer = bool(info and info.ok and info.newer)
        self.upd_btn.setVisible(newer)
        if newer:
            self.upd_btn.setText(tr("top_update", v=info.latest))
            self.upd_btn.setToolTip(tr("tray_update", v=info.latest))
            self.upd_btn.setFixedWidth(self.upd_btn.sizeHint().width())

    def _on_tray_message(self) -> None:
        url, self._tray_url = self._tray_url, ""
        if url and url != "settings":
            self.open_url(url)
            return
        self.show_window()
        if url == "settings":
            self.go(PAGES.index("settings"))

    @staticmethod
    def open_url(url: str) -> None:
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def on_autocheck(self, on: bool) -> None:
        self.prefs["autocheck"] = on
        save_prefs(self.prefs)
        if on:
            self._upd_timer.start()
            self.check_updates(False)
        else:
            self._upd_timer.stop()

    def on_notify(self, on: bool) -> None:
        self.prefs["notify"] = on
        save_prefs(self.prefs)

    def on_autostart(self, on: bool) -> None:
        try:
            guard.set_autostart(on)
        except OSError as e:
            QMessageBox.critical(self, APP_TITLE, f"{tr('autostart')}: {e}")
            self.settings.auto.set_silent(guard.autostart_enabled())

    def on_lang(self, lang: str) -> None:
        self.prefs["lang"] = lang
        save_prefs(self.prefs)
        i18n.set_lang(lang)
        self._build()

    def on_theme(self, name: str) -> None:
        self.prefs["theme"] = name
        save_prefs(self.prefs)
        P.set(name)
        QApplication.instance().setStyleSheet(stylesheet())
        self._build()

    def on_drop(self) -> None:
        if QMessageBox.question(self, APP_TITLE, tr("confirm_drop")) == QMessageBox.Yes:
            self.req_drop.emit()

    def pick_path(self, which: str, folder: bool) -> None:
        if folder:
            path = QFileDialog.getExistingDirectory(self, tr("pick_folder"))
        else:
            title = tr("pick_vpn") if which == "vpn_apps" else tr("pick_exe")
            path, _ = QFileDialog.getOpenFileName(self, title, "", "exe (*.exe)")
        if path:
            self.req_list.emit(which, os.path.normpath(path), True)

    # --- окно, трей ---

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def changeEvent(self, e):
        if e.type() == QEvent.WindowStateChange:
            self.fs_btn.set_full(self.isFullScreen())
        super().changeEvent(e)

    def toggle(self) -> None:
        if self._toggle_pending:
            return
        self._toggle_pending = True
        self.home.monster.glitch(380)
        self.req_enable.emit(not self._enabled)

    def _on_toggled(self, s: Snapshot) -> None:
        self._toggle_pending = False
        self.render(s)
        if s.error:
            QMessageBox.critical(self, APP_TITLE, f"{tr('wfp_fail')}\n{s.error}")

    def show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def showEvent(self, e):
        self.setWindowOpacity(0.0)
        self._fade.stop()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        self.home.monster.glitch(300)
        _dark_titlebar(self)
        super().showEvent(e)

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_window()

    def _notify(self, text: str, warn: bool) -> None:
        if self.prefs.get("notify", True):
            self._tray_url = ""  # клик по уведомлению о VPN открывает окно, а не страницу релиза
            self.tray.showMessage(APP_TITLE, text, QSystemTrayIcon.Warning if warn else self.tray.icon(),
                                  5000 if warn else 3000)
        if self.prefs.get("tg_on") and self.prefs.get("tg_token") and self.prefs.get("tg_chat"):
            token, chat = self.prefs["tg_token"], self.prefs["tg_chat"]

            def run():
                try:
                    tg.send(token, chat, f"{'⚠️' if warn else '✅'} Claude Guard: {text}")
                except (OSError, ValueError) as e:
                    logging.getLogger("guard").warning("Telegram: %s", e)
            threading.Thread(target=run, daemon=True).start()

    def set_pref(self, key: str, value) -> None:
        if self.prefs.get(key) != value:
            self.prefs[key] = value
            save_prefs(self.prefs)

    def _tg_call(self, what: str, fn) -> None:
        token = self.settings.tg_token.text().strip()
        self.set_pref("tg_token", token)
        if not token:
            QMessageBox.warning(self, APP_TITLE, tr("tg_no_token"))
            return

        def run():
            try:
                self._upd.tg.emit(what, str(fn(token)))
            except (OSError, ValueError) as e:
                self._upd.tg.emit("error", str(e))
        threading.Thread(target=run, daemon=True).start()

    def tg_find(self) -> None:
        self._tg_call("find", tg.find_chat)

    def tg_test(self) -> None:
        chat = self.settings.tg_chat.text().strip()
        self.set_pref("tg_chat", chat)
        self._tg_call("test", lambda token: tg.send(token, chat, tr("tg_test_msg")))

    def _on_tg(self, what: str, res: str) -> None:
        if what == "find":
            self.settings.tg_chat.setText(res)
            self.set_pref("tg_chat", res)
            QMessageBox.information(self, APP_TITLE, tr("tg_found", id=res))
        elif what == "test":
            QMessageBox.information(self, APP_TITLE, tr("tg_sent"))
        else:
            QMessageBox.warning(self, APP_TITLE, res)

    # --- горячая клавиша: Ctrl+Alt+G из любого окна включает и выключает защиту ---
    HOTKEY_ID = 0xC6A1

    def _apply_hotkey(self) -> None:
        user32 = ctypes.windll.user32
        hwnd = int(self.winId())
        user32.UnregisterHotKey(hwnd, self.HOTKEY_ID)
        if self.prefs.get("hotkey", False):
            # MOD_ALT | MOD_CONTROL | MOD_NOREPEAT
            if not user32.RegisterHotKey(hwnd, self.HOTKEY_ID, 0x1 | 0x2 | 0x4000, ord("G")):
                logging.getLogger("guard").warning("Горячая клавиша Ctrl+Alt+G занята другой программой")

    def on_hotkey(self, on: bool) -> None:
        self.set_pref("hotkey", on)
        self._apply_hotkey()
        logging.getLogger("guard").info("Горячая клавиша Ctrl+Alt+G: %s", "включена" if on else "выключена")

    def nativeEvent(self, event_type, message):
        if bytes(event_type) == b"windows_generic_MSG":
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312 and msg.wParam == self.HOTKEY_ID:  # WM_HOTKEY
                self.toggle()
                return True, 0
        return super().nativeEvent(event_type, message)

    def _stop_worker(self) -> None:
        self.timer.stop()
        if self._thread.isRunning():
            self._thread.quit()
            self._thread.wait(3000)

    def quit(self) -> None:
        self._quitting = True
        self.tray.hide()
        self._stop_worker()
        QApplication.quit()

    def closeEvent(self, e):
        if self._quitting:
            e.accept()
            return
        e.ignore()
        self.hide()
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            self.tray.showMessage(APP_TITLE, tr("tray_hint"), self.tray.icon(), 3000)

    # --- отрисовка состояния ---

    def render(self, s: Snapshot) -> None:
        fresh = s is not self._last  # тот же снимок перерисовываем при смене темы или результата проверки
        if fresh:
            self.stats.update(s)
        self._last = s
        v4 = [ip for ip in s.net.tun_ips if ":" not in ip]
        netio.set_source((v4 or s.net.tun_ips)[0] if s.net.via_vpn and s.net.tun_ips else None)
        self._enabled = s.enabled
        first = self._prev_state is None
        self.animate_title = not first
        self.home.render(s, self.stats, self)
        self.statsp.render(s, self.stats, self.claude_view)
        self.appsp.render(s)
        self.settings.render(s)
        accent = {State.ONLINE: P.accent, State.BLOCKED: P.red, State.OFF: P.muted, State.LEAK: P.red}[s.state]
        self.live.set_color(accent)
        if s.state != self._prev_state:
            if not first:
                self.home.monster.glitch(480)
            icon = monster.icon_for(s.state)
            self.setWindowIcon(icon)
            self.tray.setIcon(icon)
        title = tr({State.ONLINE: "st_online", State.BLOCKED: "st_blocked", State.OFF: "st_off",
                    State.LEAK: "st_leak"}[s.state])
        self.tray.setToolTip(f"{APP_TITLE}\n{title} — {self.home.sub.text()}")
        self.tray_toggle.setText(tr("tray_off") if s.enabled else tr("tray_on"))

        prev = self._prev_state
        if fresh and s.closed:
            self._notify(tr("tray_closed", n=len(s.closed), names=", ".join(sorted(set(s.closed)))), True)
        if prev is not None and s.state != prev:
            if s.state in (State.BLOCKED, State.LEAK) and prev in (State.ONLINE, State.OFF):
                self._notify(self.home.sub.text(), True)
            elif s.state in (State.ONLINE, State.OFF) and prev in (State.BLOCKED, State.LEAK):
                self._notify(tr("tray_back"), False)
                QTimer.singleShot(3000, self.check_view)  # VPN мог вернуться через другой сервер или страну
        self._prev_state = s.state
