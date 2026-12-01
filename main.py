"""Claude Guard: пускает Claude в интернет только через VPN (TUN Happ)."""
import ctypes
import logging
import sys
from pathlib import Path

ERROR_ALREADY_EXISTS = 183


def _relaunch_as_admin() -> None:
    if getattr(sys, "frozen", False):
        exe, params = sys.executable, " ".join(f'"{a}"' for a in sys.argv[1:])
    else:
        exe = str(Path(sys.executable).with_name("pythonw.exe"))
        if not Path(exe).exists():
            exe = sys.executable
        params = " ".join(f'"{a}"' for a in [str(Path(__file__).resolve()), *sys.argv[1:]])
    ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, str(Path(__file__).parent), 1)


def main() -> int:
    # WFP-фильтры может менять только админ
    if not ctypes.windll.shell32.IsUserAnAdmin():
        _relaunch_as_admin()
        return 0

    if "--after-update" in sys.argv:
        # после самообновления старая копия ещё закрывается и держит мьютекс — ждём её выхода
        import psutil
        try:
            psutil.Process(int(sys.argv[sys.argv.index("--after-update") + 1])).wait(timeout=30)
        except (IndexError, ValueError, psutil.Error):
            pass

    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\ClaudeGuardSingleInstance")
    if ctypes.windll.kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        return 0

    import os
    # DirectWrite игнорирует NoSubpixelAntialias и красит текст ClearType-каймой на чёрном фоне;
    # FreeType даёт чистое серое сглаживание
    os.environ.setdefault("QT_QPA_PLATFORM", "windows:fontengine=freetype")
    from PySide6.QtWidgets import QApplication

    import guard
    import ui

    guard.APP_DIR.mkdir(parents=True, exist_ok=True)
    bridge = ui.LogBridge()
    fh = logging.FileHandler(guard.APP_DIR / "guard.log", encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[fh, bridge])

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    try:
        g = guard.Guard()
    except OSError as e:
        logging.exception("Не удалось открыть WFP")
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.critical(None, ui.APP_TITLE, f"Не удалось открыть WFP (служба BFE):\n{e}")
        return 1
    win = ui.MainWindow(g, bridge)
    if "--tray" not in sys.argv:
        win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
