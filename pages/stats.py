"""Статистика сессии, проверка утечек и график трафика за 5 минут."""
import os
import time

from PySide6.QtWidgets import QGridLayout, QMessageBox, QWidget

from guard import MODE_SYSTEM, Snapshot
from i18n import tr
from uikit import _heading, _vbox, APP_TITLE, clock_text, dur_text, Page, SessionStats
from widgets import bytes_text, Card, P, rate_text, SectionLabel, SettingRow, SmallButton, TrafficPanel, ValueLabel

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # только для подсказок типов: ui импортирует страницы
    from ui import MainWindow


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
        self.leak_card = lc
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
