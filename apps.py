"""Программы под защитой: пресеты, поиск установленных программ и анализ процессов с сетевыми соединениями."""
import os
import subprocess
import sys
import winreg
from dataclasses import dataclass
from pathlib import Path

import psutil

import detect

LOCAL = Path(os.environ.get("LOCALAPPDATA", ""))
ROAMING = Path(os.environ.get("APPDATA", ""))
PF = Path(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files")
HOME = Path.home()
WINDIR = os.path.normcase(os.environ.get("SystemRoot", r"C:\Windows")) + "\\"


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    dirs: tuple = ()       # папки установки: под защиту все exe внутри
    app_paths: tuple = ()  # имена из реестра App Paths -> папка exe
    procs: tuple = ()      # имена процессов: берём папку запущенного exe (так ловятся MSIX и нестандартные пути)
    hint: str = ""         # подстрока пути для неоднозначных имён вроде browser.exe


PRESETS = (
    Preset("claude", "Claude"),  # у Claude свой детект: detect.installed_claude
    Preset("codex", "Codex", dirs=(ROAMING / "npm" / "node_modules" / "@openai" / "codex", LOCAL / "Programs" / "Codex",
                                   HOME / ".codex" / "bin"),
           procs=("codex.exe", "codex-x86_64-pc-windows-msvc.exe")),
    Preset("chatgpt", "ChatGPT", dirs=(LOCAL / "Programs" / "ChatGPT",), procs=("chatgpt.exe",)),
    Preset("cursor", "Cursor", dirs=(LOCAL / "Programs" / "cursor",), procs=("cursor.exe",)),
    Preset("windsurf", "Windsurf", dirs=(LOCAL / "Programs" / "Windsurf",), procs=("windsurf.exe",)),
    Preset("vscode", "VS Code", dirs=(LOCAL / "Programs" / "Microsoft VS Code", PF / "Microsoft VS Code"),
           procs=("code.exe",), hint="vs code"),
    Preset("chrome", "Chrome", app_paths=("chrome.exe",), procs=("chrome.exe",), hint="chrome"),
    Preset("edge", "Edge", app_paths=("msedge.exe",), procs=("msedge.exe",), hint="edge"),
    Preset("firefox", "Firefox", app_paths=("firefox.exe",), procs=("firefox.exe",), hint="firefox"),
    Preset("yandex", "Яндекс Браузер", dirs=(LOCAL / "Yandex" / "YandexBrowser" / "Application",
                                            PF / "Yandex" / "YandexBrowser" / "Application"),
           app_paths=("browser.exe",), procs=("browser.exe",), hint="yandex"),
)
PRESET_BY_ID = {p.id: p for p in PRESETS}


def preset_proc_names() -> set[str]:
    return {n for p in PRESETS for n in p.procs}


def _app_path(name: str) -> list[str]:
    out = []
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}") as k:
                v = os.path.expandvars(str(winreg.QueryValue(k, None))).strip('"')
        except OSError:
            continue
        if os.path.isfile(v):  # в реестре бывают пути от удалённых копий
            out.append(v)
    return out


def _root_of(exe: str) -> Path:
    """Папка, которую берём целиком: у MSIX — корень пакета, иначе папка exe."""
    parts = Path(exe).parts
    low = [x.lower() for x in parts]
    if "windowsapps" in low:
        i = low.index("windowsapps")
        if len(parts) > i + 1:
            return Path(*parts[:i + 2])
    return Path(exe).parent


def find(p: Preset, procs: dict[str, set[str]]) -> list[str]:
    roots: set[Path] = {d for d in p.dirs if d.is_dir()}
    for n in p.app_paths:
        roots |= {Path(x).parent for x in _app_path(n) if not p.hint or p.hint in x.lower()}
    for n in p.procs:
        roots |= {_root_of(x) for x in procs.get(n, ()) if not p.hint or p.hint in x.lower()}
    out: list[str] = []
    for r in roots:
        out += detect.exes_in(str(r))
    return out


def protectable(path: str, vpn_apps: set[str]) -> bool:
    """VPN-клиент и системные файлы под защиту не берём: иначе VPN отрежет сам себя или сломается Windows."""
    n = os.path.normcase(os.path.abspath(path))
    return n not in vpn_apps and not n.startswith(WINDIR) and n != os.path.normcase(os.path.abspath(sys.executable))


# --- поиск по запросу из интерфейса ---

def network_processes() -> list[dict]:
    """Процессы с соединениями во внешнюю сеть прямо сейчас, сгруппированные по exe."""
    agg: dict[str, dict] = {}
    info: dict[int, tuple[str, str] | None] = {}
    for c in psutil.net_connections(kind="inet"):
        if not c.pid or not c.raddr:
            continue
        ip = c.raddr.ip
        if ip.startswith("127.") or ip in ("::1", "0.0.0.0", "::") or ip.startswith("::ffff:127."):
            continue
        if c.pid not in info:
            try:
                p = psutil.Process(c.pid)
                info[c.pid] = (p.name(), p.exe())
            except (psutil.Error, OSError):
                info[c.pid] = None
        if not info[c.pid] or not info[c.pid][1]:
            continue
        name, exe = info[c.pid]
        e = agg.setdefault(os.path.normcase(exe), {"name": name, "path": exe, "conns": 0, "ips": set()})
        e["conns"] += 1
        e["ips"].add(ip)
    out = sorted(agg.values(), key=lambda e: (-e["conns"], e["name"].lower()))
    for e in out:
        e["hosts"] = len(e.pop("ips"))
    return out


def _reg_programs() -> dict[str, dict]:
    found: dict[str, dict] = {}
    for root, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                      (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall")):
        try:
            k = winreg.OpenKey(root, sub)
        except OSError:
            continue
        with k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                try:
                    sk = winreg.OpenKey(k, winreg.EnumKey(k, i))
                except OSError:
                    continue
                with sk:
                    def val(n):
                        try:
                            return winreg.QueryValueEx(sk, n)[0]
                        except OSError:
                            return None
                    name = val("DisplayName")
                    if not name or val("SystemComponent") == 1 or val("ParentKeyName"):
                        continue
                    loc = str(val("InstallLocation") or "").strip().strip('"')
                    icon = str(val("DisplayIcon") or "").split(",")[0].strip().strip('"')
                    if not loc and icon.lower().endswith(".exe"):
                        loc = os.path.dirname(icon)
                    loc = loc.rstrip("\\")
                    if not loc or not os.path.isdir(loc) or os.path.normcase(loc + "\\").startswith(WINDIR):
                        continue
                    if "\\package cache\\" in os.path.normcase(loc):  # кэш установщиков (VC++, .NET), не программа
                        continue
                    found.setdefault(os.path.normcase(loc), {"name": str(name), "path": loc, "source": "win32"})
    return found


def _store_programs() -> dict[str, dict]:
    ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-AppxPackage | "
          "Where-Object { -not $_.IsFramework -and $_.SignatureKind -ne 'System' -and -not $_.NonRemovable } | "
          "ForEach-Object { $_.Name + '|' + $_.InstallLocation }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=30,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    found = {}
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        name, _, loc = line.strip().partition("|")
        if loc and os.path.isdir(loc):
            found[os.path.normcase(loc)] = {"name": name, "path": loc, "source": "store"}
    return found


def installed_programs() -> list[dict]:
    found = _reg_programs()
    for k, v in _store_programs().items():
        found.setdefault(k, v)
    return sorted(found.values(), key=lambda e: e["name"].lower())
