"""Установка в Program Files. Туда пишут только администраторы, поэтому exe, который автозапуск поднимает
с правами админа без UAC, нельзя подменить, как копию в «Загрузках» или в папке проекта."""
import os
import shutil
import subprocess
import sys
import winreg
from pathlib import Path

import guard

INSTALL_DIR = Path(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files") / "ClaudeGuard"
EXE = INSTALL_DIR / "ClaudeGuard.exe"
UNINSTALL_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\ClaudeGuard"
SHORTCUT = Path(os.environ.get("ProgramData") or r"C:\ProgramData") / \
    r"Microsoft\Windows\Start Menu\Programs\Claude Guard.lnk"


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _norm(p) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def is_protected(path) -> bool:
    """Лежит ли exe в нашей папке в Program Files (писать туда может только админ)."""
    return _norm(path).startswith(_norm(INSTALL_DIR) + os.sep)


def installed() -> bool:
    return frozen() and _norm(sys.executable) == _norm(EXE)


def relaunch(exe: Path, extra: tuple[str, ...] = ()) -> None:
    """Запуск новой копии вместо этой: она дождётся нашего выхода и заберёт мьютекс."""
    # без сброса служебных переменных PyInstaller новая копия решит, что она «ребёнок» этой, и станет
    # работать из нашей _MEI-папки, которую наш загрузчик удалит при выходе (так падала 1.3.0)
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI_") and k != "_MEIPASS2"}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    # процесс уже с правами админа — дочерний наследует их, UAC не появится
    subprocess.Popen([str(exe), "--after-update", str(os.getpid()), "--clean", *extra], cwd=str(exe.parent), env=env,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)


def _ps(p) -> str:
    return str(p).replace("'", "''")


def _shortcut() -> None:
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{_ps(SHORTCUT)}');"
          f"$s.TargetPath='{_ps(EXE)}';$s.WorkingDirectory='{_ps(INSTALL_DIR)}';$s.IconLocation='{_ps(EXE)},0';"
          "$s.Description='Claude Guard by pxn1kx';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                   creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)


def _register(key: str = UNINSTALL_KEY) -> None:
    """Запись в «Программы и компоненты»: удалить можно и оттуда."""
    size_kb = EXE.stat().st_size // 1024 if EXE.exists() else 0
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_SET_VALUE) as k:
        for name, val in (("DisplayName", "Claude Guard"), ("DisplayVersion", guard.__version__),
                          ("Publisher", "pxn1kx"), ("DisplayIcon", f"{EXE},0"),
                          ("InstallLocation", str(INSTALL_DIR)), ("UninstallString", f'"{EXE}" --uninstall'),
                          ("URLInfoAbout", "https://github.com/nau4nayarota-oss/claude-guard")):
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
        for name, val in (("NoModify", 1), ("NoRepair", 1), ("EstimatedSize", size_kb)):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, val)


def install(autostart: bool, extra: tuple[str, ...] = ()) -> None:
    """Копирует себя в Program Files, регистрирует, ставит ярлык и запускает установленную копию.
    Вызывающий сразу после этого должен выйти."""
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    tmp = EXE.with_name("ClaudeGuard.new")
    shutil.copy2(sys.executable, tmp)
    os.replace(tmp, EXE)
    _register()
    _shortcut()
    if autostart or guard.autostart_enabled():
        guard.set_autostart(True, exe=EXE)  # старая задача смотрела на незащищённую копию — перенаправляем
    guard.log.info("Установлен в %s", INSTALL_DIR)
    relaunch(EXE, extra)


def remove_entries(key: str = UNINSTALL_KEY) -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_LOCAL_MACHINE, key)
    except OSError:
        pass
    SHORTCUT.unlink(missing_ok=True)


def cleanup_cmd() -> list[str]:
    """Команды cmd, которые после выхода программы удаляют установленную копию целиком."""
    if not installed():
        return []
    return [f'rmdir /s /q "{INSTALL_DIR}"']
