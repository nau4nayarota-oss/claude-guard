"""Главная: монстр, статус, кнопка защиты, плитки VPN/маршрут/режим, трафик, программы под защитой."""
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QLabel, QSizePolicy

import monster
from guard import MODE_SYSTEM, Snapshot, State
from i18n import tr
from uikit import Page, SessionStats
from widgets import Chips, font, GlitchButton, GlitchTitle, P, SectionLabel, StatTile, TrafficPanel

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # только для подсказок типов: ui импортирует страницы
    from ui import MainWindow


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
        if s.force_block:
            sub = tr("sub_stop", c=s.stop_country)
        if s.error:
            sub = f"{tr('wfp_error')}: {s.error}"
        elif s.warning == "no_vpn_client":
            sub = tr("warn_no_vpn")
        if sub != self.sub.text():
            self.sub.setText(sub)
        alarm = s.state in (State.LEAK, State.BLOCKED) or s.error or s.warning or s.force_block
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
