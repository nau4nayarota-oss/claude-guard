"""Окна первого запуска: установка в Program Files (одно окно, один раз) и мастер — VPN, что защищать,
кнопка «Включить защиту»."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout

import monster
from guard import Snapshot, State
from i18n import tr
from widgets import P, Card, GlitchButton, SectionLabel, SettingRow, SmallButton, Switch, ValueLabel, font


def _dialog_base(dlg: QDialog, title: str) -> QVBoxLayout:
    dlg.setObjectName("root")  # фон и цвета — из общей таблицы стилей окна
    dlg.setAttribute(Qt.WA_StyledBackground, True)
    dlg.setWindowTitle(title)
    dlg.setModal(True)
    v = QVBoxLayout(dlg)
    v.setContentsMargins(26, 22, 26, 22)
    v.setSpacing(10)
    return v


class InstallDialog(QDialog):
    """Запуск не из Program Files: предлагаем установиться. Одно окно, один раз, можно пропустить."""

    def __init__(self, parent, state: State, title: str):
        super().__init__(parent)
        v = _dialog_base(self, title)
        self.setFixedWidth(480)
        self.monster = monster.MonsterView()
        self.monster.setFixedHeight(190)
        self.monster.set_state(state)
        v.addWidget(self.monster)
        head = QLabel("CLAUDE GUARD")
        head.setFont(font("display", 18, QFont.Bold, 5))
        head.setAlignment(Qt.AlignHCenter)
        v.addWidget(head)
        by = QLabel("by pxn1kx")
        by.setFont(font("mono", 8, QFont.Normal, 2))
        by.setAlignment(Qt.AlignHCenter)
        by.setStyleSheet(f"color: {P.muted.name()};")
        v.addWidget(by)
        text = QLabel(tr("inst_text"))
        text.setWordWrap(True)
        text.setAlignment(Qt.AlignHCenter)
        text.setFont(font("mono", 8.4))
        text.setStyleSheet(f"color: {P.muted.name()};")
        v.addSpacing(4)
        v.addWidget(text)
        card = Card()
        self.auto = Switch()
        self.auto.set_silent(True)
        card.add(SettingRow(tr("inst_auto"), tr("inst_auto_hint"), self.auto))
        v.addWidget(card)
        v.addSpacing(4)
        go = GlitchButton(tr("inst_go"))
        go.clicked.connect(self.accept)
        v.addWidget(go)
        skip = QLabel(f'<a href="#" style="color:{P.muted.name()}; text-decoration: underline;">{tr("inst_skip")}</a>')
        skip.setAlignment(Qt.AlignHCenter)
        skip.setFont(font("mono", 8.4))
        skip.linkActivated.connect(lambda _: self.reject())
        v.addWidget(skip)

    def autostart(self) -> bool:
        return self.auto.isChecked()


class Wizard(QDialog):
    def __init__(self, parent, s: Snapshot, title: str):
        super().__init__(parent)
        v = _dialog_base(self, title)
        self.setMinimumWidth(540)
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
        return {"presets": {pid: sw.isChecked() for pid, sw in self.presets.items()}}
