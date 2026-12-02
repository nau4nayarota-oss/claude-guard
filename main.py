"""Claude Guard: пускает Claude в интернет только через VPN (TUN Happ)."""
import os
import sys

# 1.3.0 при самообновлении запускала новую копию с унаследованными переменными PyInstaller: та работала
# из _MEI-папки старой и падала, когда старая её удаляла. Такой запуск (без --clean) сразу повторяем
# начисто — до любых импортов, пока папка ещё на месте. --clean не даёт уйти в цикл.
if getattr(sys, "frozen", False) and "--after-update" in sys.argv and "--clean" not in sys.argv:
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    os.execv(sys.executable, [f'"{a}"' if " " in a else a for a in (sys.executable, *sys.argv[1:], "--clean")])

import ctypes  # noqa: E402
import logging  # noqa: E402
from pathlib import Path  # noqa: E402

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


def _uninstall() -> int:
    """ClaudeGuard.exe --uninstall: снять фильтры и автозапуск, удалить данные — даже если окно не открывается."""
    import shutil

    import psutil

    import guard
    me = os.path.normcase(os.path.abspath(sys.executable))
    name = os.path.basename(me) if getattr(sys, "frozen", False) else "claudeguard.exe"
    for p in psutil.process_iter(["exe", "name"]):  # запущенная копия вернула бы фильтры проверкой целостности
        try:
            exe = os.path.normcase(p.info["exe"] or "")
            if p.pid != os.getpid() and (exe == me or (p.info["name"] or "").lower() == name):
                p.kill()
        except psutil.Error:
            pass
    try:
        n = guard.uninstall()
        text = f"Claude Guard удалён: снято фильтров WFP — {n}, автозапуск убран, данные стёрты.\n" \
               f"Сам exe можно удалить вручную."
    except OSError as e:
        text = f"Не удалось снять фильтры WFP: {e}"
    shutil.rmtree(guard.APP_DIR, ignore_errors=True)
    import installer
    parts = installer.cleanup_cmd()  # запущенный из Program Files exe сам себя не удалит — после выхода
    if parts:
        import subprocess
        subprocess.Popen(["cmd", "/c", "ping -n 3 127.0.0.1 >nul & " + " & ".join(parts)],
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS)
    ctypes.windll.user32.MessageBoxW(None, text, "Claude Guard", 0x40)
    return 0


def main() -> int:
    # WFP-фильтры может менять только админ
    if not ctypes.windll.shell32.IsUserAnAdmin():
        _relaunch_as_admin()
        return 0

    if "--uninstall" in sys.argv:
        return _uninstall()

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

    # DirectWrite игнорирует NoSubpixelAntialias и красит текст ClearType-каймой на чёрном фоне;
    # FreeType даёт чистое серое сглаживание
    os.environ.setdefault("QT_QPA_PLATFORM", "windows:fontengine=freetype")
    from PySide6.QtWidgets import QApplication

    import guard
    import ui

    guard.APP_DIR.mkdir(parents=True, exist_ok=True)
    bridge = ui.LogBridge()
    # три файла по 2 МБ: пока VPN лежит, «Заблокировано» пишется каждые 5 с — без ротации лог рос бы бесконечно
    from logging.handlers import RotatingFileHandler
    fh = RotatingFileHandler(guard.APP_DIR / "guard.log", maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8")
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
