"""Виджеты: строка настроек не зацикливается ни на одной ширине, график растягивает окно и усредняет точки."""
import time

from conftest import wait


def test_setting_row_no_relayout_loop(qapp):
    from PySide6.QtWidgets import QVBoxLayout, QWidget

    import widgets
    counts = {"n": 0}
    orig = widgets.SettingRow.resizeEvent

    def counted(self, e):
        counts["n"] += 1
        orig(self, e)
    # подмену ставим ДО создания строк: PySide6 запоминает переопределённый метод при создании объекта,
    # и счётчик, поставленный позже, просто не вызывался бы — тест проходил бы и со старой ошибкой
    widgets.SettingRow.resizeEvent = counted
    host = QWidget()
    try:
        lay = QVBoxLayout(host)
        for text in ("↓ 2.8 КБ/с   ↑ 12.4 КБ/с", "17:11:17 · 00:00:15", "Выбранные программы"):
            lay.addWidget(widgets.SettingRow("Сейчас", "", widgets.ValueLabel(text)))
        lay.addStretch(1)  # как на странице: строка получает ровно свою высоту
        host.move(-4000, -3000)
        host.show()
        for w in range(300, 700, 2):
            host.resize(w, 400)
            wait(25)
            counts["n"] = 0
            wait(60)
            assert counts["n"] == 0, f"строки зациклились при ширине {w}"
    finally:
        widgets.SettingRow.resizeEvent = orig
        host.close()


def test_chart_window_grows_with_data_and_buckets(qapp):
    import widgets
    tp = widgets.TrafficPanel("T", "peak", n=301, height=210)
    now = time.monotonic()
    for i in range(40):
        tp.push(1000 + i, 500, "x")
        tp.ts[-1] = now - (39 - i)
    _, window = tp._view(280, now)
    assert abs(window - 39) < 0.01  # окно по данным, а не пустые 5 минут
    for i in range(300):
        tp.push(1000, 500, "x")
        tp.ts[-1] = now + 1 + i
    rows, window = tp._view(280, now + 300)
    assert window == 299 and len(rows) < 150  # 5 минут на 280 px — точки усреднены
