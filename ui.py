"""Окно и трей Claude Guard by pxn1kx: боковое меню и страницы Главная / Статистика / Логи / Настройки."""
import ctypes.wintypes
import logging
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import (QByteArray, QEasingCurve, QEvent, QObject, QPropertyAnimation, Qt, QThread, QTimer, QUrl,
                            Signal, Slot)
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QFrame, QGraphicsOpacityEffect, QHBoxLayout,
                               QLabel, QMenu, QMessageBox, QScrollArea, QStackedWidget, QSystemTrayIcon, QVBoxLayout,
                               QWidget)

import apps
import guard
import i18n
import installer
import monster
import netio
import telemetry
import tg
import updates
import wizard
from guard import MODE_CLAUDE, MODE_SYSTEM, Snapshot, State
from i18n import tr
from pages.apps import AppsPage
from pages.home import HomePage
from pages.logs import LogsPage
from pages.settings import SettingsPage
from pages.stats import StatsPage
from uikit import _dark_titlebar, _vbox, APP_TITLE, load_prefs, LogBridge, PAGES, save_prefs, SessionStats, stylesheet
from widgets import Banner, bytes_text, font, IconButton, LiveDot, NavButton, P, SmallButton, Snow, snow_season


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

    @Slot(str, bool)
    def set_stop(self, country: str, block: bool) -> None:
        self.g.set_stop(country, block)
        self.snapshot.emit(self.g.tick())

    @Slot(str)
    def set_view(self, loc: str) -> None:
        self.g.set_view(loc)
        self.snapshot.emit(self.g.tick())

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
    req_stop = Signal(str, bool)
    req_view = Signal(str)
    req_wake = Signal()  # WFP сообщил об удалении нашего фильтра — сверяемся сразу, не ждём секунду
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
        self._page = min(max(int(self.prefs.get("page", 0)), 0), len(PAGES) - 1)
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
        # задача автозапуска смотрит на exe вне Program Files — его может подменить любой процесс
        self.autostart_unsafe = installer.frozen() and guard.autostart_unsafe()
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
        self.req_stop.connect(self._worker.set_stop)
        self.req_view.connect(self._worker.set_view)
        self.req_wake.connect(self._worker.tick)
        g.on_filters_deleted = self.req_wake.emit  # из потока RPC: emit безопасен, слот выполнит воркер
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
        self._view_timer = QTimer(self, interval=60 * 1000, timeout=self._view_tick)
        self._view_n = 0
        self._view_timer.start()
        QTimer.singleShot(6000, self.check_view)
        if "--after-update" in sys.argv:
            logging.getLogger("guard").info("Обновление установлено: v%s", guard.__version__)
            QTimer.singleShot(2500, lambda: self.tray.showMessage(APP_TITLE, tr("upd_done", v=guard.__version__),
                                                                  self.tray.icon(), 6000))

        self.tray.show()
        self._apply_hotkey()
        self._fresh = g.fresh
        # запуск не из Program Files — сначала окно установки; после установки копия из Program Files
        # получит --wizard и покажет мастер (её конфиг уже не «свежий» — его создала эта копия)
        if installer.frozen() and not installer.installed() and "--after-update" not in sys.argv \
                and self.prefs.get("install_prompt") != "skip":
            QTimer.singleShot(500, self.show_install)
        elif "--wizard" in sys.argv or (g.fresh and not self.prefs.get("wizard_done")):
            QTimer.singleShot(700, self.show_wizard)
        self.setMinimumSize(560, 600)
        avail = self.screen().availableGeometry().height() if self.screen() else 1000
        self.resize(600, min(940, avail - 60))
        geo = self.prefs.get("geometry")
        if geo:  # размер и место окна — как оставил в прошлый раз (Qt сам вернёт окно на экран, если монитор сменился)
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))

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
        ib = SmallButton(tr("install_btn"), danger=True)
        ib.clicked.connect(lambda: self.install(autostart=True))
        self.ban_unsafe = Banner(tr("ban_unsafe"), tr("ban_unsafe_hint"), ib, danger=True)
        bl.addWidget(self.ban_unsafe)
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
        mm = self.tray_menu.addMenu(tr("r_mode"))
        grp = QActionGroup(self)
        self.tray_modes = []
        for i, key in enumerate(("opt_claude", "opt_system")):
            a = QAction(tr(key), self, checkable=True, triggered=lambda _=False, i=i: self.on_mode(i))
            grp.addAction(a)
            mm.addAction(a)
            self.tray_modes.append(a)
        self.tray_menu.addSeparator()
        self.tray_view = QAction(self._view_text(), self, triggered=self.check_view)
        self.tray_menu.addAction(self.tray_view)
        self.tray_menu.addAction(QAction(tr("tray_leaks"), self, triggered=self.open_leaks))
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(QAction(tr("tray_quit"), self, triggered=self.quit))

        self.snow = Snow(self._body) if snow_season() and self.prefs.get("snow", True) else None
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
        self.prefs["page"] = i
        save_prefs(self.prefs)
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
        if installer.installed():
            parts += installer.cleanup_cmd()
        elif updates.can_self_update():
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

    def _view_text(self) -> str:
        v = self.claude_view
        return tr("tray_view_item", loc=v["loc"], ip=v["ip"]) if v and v.get("loc") else tr("tray_view_unknown")

    def open_leaks(self) -> None:
        self.show_window()
        self.go(PAGES.index("stats"))
        sa = self.statsp.findChild(QScrollArea)
        if sa:
            QTimer.singleShot(250, lambda: sa.ensureWidgetVisible(self.statsp.leak_card, 0, 40))
        self.check_view()

    def _view_tick(self) -> None:
        # обычно раз в 5 минут; со стоп-страной — каждую минуту, чтобы прямой маршрут не жил долго
        self._view_n += 1
        if (self._last and self._last.stop_country) or self._view_n % 5 == 0:
            self.check_view()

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
        self.req_view.emit(res["loc"])
        self.tray_view.setText(self._view_text())
        stop = self._last.stop_country if self._last else ""
        if stop and res["loc"].upper() == stop:
            self._notify(tr("tray_stop", loc=res["loc"]), True)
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
        unsafe = self.autostart_unsafe
        free = not bad and not unsafe and not self.prefs.get("free_ack")
        self.ban_unsafe.setVisible(unsafe)
        self.ban_bad.setVisible(bad)
        self.ban_free.setVisible(free)
        self.banners.setVisible(bad or free or unsafe)

    def install(self, autostart: bool, wizard: bool = False) -> None:
        """Установка в Program Files: копия перезапускается оттуда, эта выходит."""
        if not installer.frozen():
            QMessageBox.information(self, APP_TITLE, tr("install_source"))
            return
        try:
            installer.install(autostart, ("--wizard",) if wizard else ())
        except OSError as e:
            QMessageBox.critical(self, APP_TITLE, f"{tr('install_failed')}\n{e}")
            return
        self.quit()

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
        except guard.UnsafeAutostart:
            self.settings.auto.set_silent(False)
            if QMessageBox.question(self, APP_TITLE, tr("confirm_install_autostart")) == QMessageBox.Yes:
                self.install(autostart=True)
        except OSError as e:
            QMessageBox.critical(self, APP_TITLE, f"{tr('autostart')}: {e}")
            self.settings.auto.set_silent(guard.autostart_enabled())

    def on_snow(self, on: bool) -> None:
        self.set_pref("snow", on)
        if self.snow:
            self.snow.deleteLater()
            self.snow = None
        if on and snow_season():
            self.snow = Snow(self._body)
            self.snow.show()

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

    def show_install(self) -> None:
        self.show_window()
        dlg = wizard.InstallDialog(self, self._last.state if self._last else State.OFF, APP_TITLE)
        if dlg.exec() == QDialog.Accepted:
            self.install(dlg.autostart(), wizard=self._fresh and not self.prefs.get("wizard_done"))
            return
        self.set_pref("install_prompt", "skip")  # один раз: дальше — плашка и кнопка в «О версии»
        if self._fresh and not self.prefs.get("wizard_done"):
            QTimer.singleShot(300, self.show_wizard)

    def show_wizard(self) -> None:
        if self._last is None:
            return
        self.show_window()
        dlg = wizard.Wizard(self, self._last, APP_TITLE)
        ok = dlg.exec() == QDialog.Accepted
        self.set_pref("wizard_done", True)
        if not ok:
            return
        res = dlg.choice()
        current = {st["id"]: bool(st["enabled"]) for st in self._last.presets}
        for pid, on in res["presets"].items():
            if current.get(pid) != on:
                self.req_preset.emit(pid, on)
        if not self._enabled:
            self.toggle()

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

    def _save_geometry(self) -> None:
        if not self.isFullScreen() and self.isVisible():
            self.prefs["geometry"] = bytes(self.saveGeometry().toBase64()).decode()
            save_prefs(self.prefs)

    def quit(self) -> None:
        self._save_geometry()
        self._quitting = True
        self.tray.hide()
        self._stop_worker()
        QApplication.quit()

    def closeEvent(self, e):
        self._save_geometry()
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
        self.tray_modes[1 if s.mode == MODE_SYSTEM else 0].setChecked(True)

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
