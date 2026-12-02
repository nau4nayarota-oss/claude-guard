"""Настройки: защита, VPN, Telegram, интерфейс, о версии, прочее."""
import os

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QTextBrowser, QVBoxLayout, QWidget

import guard
import i18n
import installer
import updates
from guard import MODE_SYSTEM, Snapshot
from i18n import tr
from uikit import _heading, _padded, Page, THEMES
from widgets import Card, font, P, PathList, SectionLabel, Select, SettingRow, SmallButton, Switch, ValueLabel

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # только для подсказок типов: ui импортирует страницы
    from ui import MainWindow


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
        self.stop_cc = QLineEdit()
        self.stop_cc.setMaxLength(2)
        self.stop_cc.setFixedWidth(64)
        self.stop_cc.setPlaceholderText("RU")
        self.stop_block = Switch()
        self.stop_cc.editingFinished.connect(self._stop_changed)
        self.stop_block.toggled.connect(lambda _: self._stop_changed())
        g.add(SettingRow(tr("r_stop"), tr("r_stop_hint"), self.stop_cc, self.stop_block))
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
        snow = Switch()
        snow.set_silent(win.prefs.get("snow", True))
        snow.toggled.connect(win.on_snow)
        g.add(SettingRow(tr("r_snow"), tr("r_snow_hint"), snow))

        g = group("g_about")
        g.add(SettingRow(tr("r_installed"), "", ValueLabel(f"v{guard.__version__}")))
        if installer.installed():
            g.add(SettingRow(tr("r_install"), str(installer.INSTALL_DIR), ValueLabel(tr("install_ok"))))
        elif installer.frozen():
            ib = SmallButton(tr("install_btn"))
            ib.clicked.connect(lambda: win.install(autostart=guard.autostart_enabled()))
            g.add(SettingRow(tr("r_install"), tr("install_portable"), ib))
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

    def _stop_changed(self) -> None:
        cc = self.stop_cc.text().strip().upper()
        self.stop_cc.setText(cc)
        self.win.req_stop.emit(cc, self.stop_block.isChecked())
        self.win.check_view()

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
        if not self.stop_cc.hasFocus() and self.stop_cc.text() != s.stop_country:
            self.stop_cc.setText(s.stop_country)
        if self.stop_block.isChecked() != s.stop_block:
            self.stop_block.set_silent(s.stop_block)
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
