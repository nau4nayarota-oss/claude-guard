"""Программы под защитой: пресеты, свои папки и exe, поиск по процессам и установленным."""
import os

from PySide6.QtWidgets import QLineEdit, QVBoxLayout, QWidget

import apps
from guard import Snapshot
from i18n import tr
from uikit import _heading, _padded, Page
from widgets import AppList, Card, font, PathList, SectionLabel, SettingRow, SmallButton, Switch

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # только для подсказок типов: ui импортирует страницы
    from ui import MainWindow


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
