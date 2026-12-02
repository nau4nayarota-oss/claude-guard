"""Мастер первого запуска: найденный VPN, что защищать, установка — и одна кнопка «Включить защиту»."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout

import installer
from guard import Snapshot
from i18n import tr
from widgets import P, Card, GlitchButton, SectionLabel, SettingRow, SmallButton, Switch, ValueLabel, font


class Wizard(QDialog):
    def __init__(self, parent, s: Snapshot, title: str):
        super().__init__(parent)
        self.setObjectName("root")  # фон и цвета — из общей таблицы стилей окна
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(540)
        v = QVBoxLayout(self)
        v.setContentsMargins(26, 22, 26, 22)
        v.setSpacing(10)
        head = QLabel(tr("wiz_title"))
        head.setFont(font("display", 17, QFont.Bold, 3))
        v.addWidget(head)
        sub = QLabel(tr("wiz_sub"))
        sub.setWordWrap(True)
        sub.setFont(font("mono", 8.4))
        sub.setStyleSheet(f"color: {P.muted.name()};")
        v.addWidget(sub)

        v.addWidget(SectionLabel(tr("wiz_vpn")))
        card = Card()
        n = s.net
        vpn = ValueLabel(f"{n.tun_name} · {n.tun_ips[0]}" if n.tun_name and n.tun_ips else tr("wiz_no_vpn"))
        vpn.set_color(None if n.tun_name else P.red_soft)
        card.add(SettingRow(tr("r_adapter"), tr("wiz_vpn_hint"), vpn))
        v.addWidget(card)

        v.addWidget(SectionLabel(tr("wiz_what")))
        card = Card()
        self.presets: dict[str, Switch] = {}
        for st in s.presets:
            sw = Switch()
            sw.set_silent(bool(st["enabled"]))
            self.presets[st["id"]] = sw
            hint = tr("wiz_found", n=st["found"]) if st["found"] else tr("wiz_not_found")
            card.add(SettingRow(st["name"], hint, sw))
        v.addWidget(card)

        self.install: Switch | None = None
        if installer.frozen() and not installer.installed():
            v.addWidget(SectionLabel(tr("wiz_setup")))
            card = Card()
            self.install = Switch()
            self.install.set_silent(True)
            card.add(SettingRow(tr("wiz_install"), tr("wiz_install_hint"), self.install))
            v.addWidget(card)

        v.addSpacing(6)
        go = GlitchButton(tr("btn_on"))
        go.clicked.connect(self.accept)
        v.addWidget(go)
        row = QHBoxLayout()
        row.addStretch(1)
        later = SmallButton(tr("wiz_later"))
        later.clicked.connect(self.reject)
        row.addWidget(later)
        v.addLayout(row)

    def choice(self) -> dict:
        return {"presets": {pid: sw.isChecked() for pid, sw in self.presets.items()},
                "install": bool(self.install and self.install.isChecked())}
