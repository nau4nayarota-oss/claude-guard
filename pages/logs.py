"""Журнал событий с фильтрами, копированием и сохранением в файл."""
import os
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout, QPlainTextEdit, QWidget

import guard
from i18n import tr
from uikit import _heading, LOG_GROUPS, log_html, log_match, LogBridge, Page
from widgets import font, Segmented, SmallButton


class LogsPage(Page):
    def __init__(self, bridge: LogBridge):
        super().__init__(scroll=False)
        self.bridge = bridge
        self.group = None
        head = QHBoxLayout()
        head.addWidget(_heading(tr("page_logs")))
        head.addStretch(1)
        for text, fn in ((tr("copy_btn"), self._copy), (tr("save_btn"), self._save), (tr("clear"), self._clear),
                         (tr("open_file"), self._open)):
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

    def _save(self) -> None:
        save_log(self)

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.view.toPlainText())

    def _clear(self) -> None:
        self.bridge.entries.clear()
        self.view.clear()

    def _open(self) -> None:
        f = guard.APP_DIR / "guard.log"
        if f.exists():
            os.startfile(f)


def save_log(parent: QWidget) -> None:
    """Весь журнал с диска (с ротированными частями, от старых к новым) — в файл, куда скажут."""
    name = time.strftime("claude-guard-log-%Y%m%d-%H%M.txt")
    path, _ = QFileDialog.getSaveFileName(parent, tr("save_btn"), str(Path.home() / "Desktop" / name), "Text (*.txt)")
    if not path:
        return
    parts = [p.read_text(encoding="utf-8", errors="replace")
             for p in (guard.APP_DIR / "guard.log.2", guard.APP_DIR / "guard.log.1", guard.APP_DIR / "guard.log")
             if p.exists()]
    Path(path).write_text("".join(parts), encoding="utf-8")
