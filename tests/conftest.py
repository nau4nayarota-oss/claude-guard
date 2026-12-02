"""Общая подготовка: корень проекта в sys.path, одно QApplication на все тесты, окна — за экраном."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "windows:fontengine=freetype")


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def wait(ms: int) -> None:
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


class FakeEngine:
    """WFP не трогаем: тесты идут без прав администратора и не задевают боевые фильтры."""

    def our_filters(self):
        return []

    def apply(self, *a, **k):
        return 1

    def remove_all(self):
        return 0

    def ensure_net_events(self):
        return False

    def close(self):
        pass
