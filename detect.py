"""Поиск exe Claude, TUN-адаптера VPN и текущего маршрута."""
import ctypes
import os
import re
import socket
import time
from ctypes import wintypes as wt
from dataclasses import dataclass, field
from pathlib import Path

import psutil

# Подстроки в имени адаптера, по которым узнаём TUN от Happ и похожих клиентов
TUN_HINTS = ("happ", "xray", "sing-box", "wintun", "tun2socks", "clash", "mihomo", "hiddify", "v2ray")

CLAUDE_MSIX_FAMILY = "Claude_pzs8sxrjxfjjc"
LOCAL = Path(os.environ.get("LOCALAPPDATA", ""))
HOME = Path.home()
CLAUDE_GLOBS = [
    (LOCAL / "Claude-Data", "*/claude-code/*/*/*.exe"),  # CLI, который скачивает десктоп
    # мост к расширению Chrome копируется из пакета сюда. Остальное в LocalCache не трогаем:
    # это песочница MSIX, туда попадают и сторонние программы, поставленные из сессий Claude
    (LOCAL / "Packages" / CLAUDE_MSIX_FAMILY / "LocalCache" / "Roaming" / "Claude-NativeHost", "*/*.exe"),
    (LOCAL / "AnthropicClaude", "*.exe"),                 # Update.exe десктопа без MSIX
    (HOME / ".local" / "bin", "claude.exe"),              # нативный установщик CLI
]
_scan_cache: dict[str, list[str]] = {}

_k32 = ctypes.WinDLL("kernel32")
_k32.GetPackagesByPackageFamily.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32),
                                            ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
_k32.GetPackagesByPackageFamily.restype = ctypes.c_long
_k32.GetPackagePathByFullName.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_wchar_p]
_k32.GetPackagePathByFullName.restype = ctypes.c_long
ERROR_INSUFFICIENT_BUFFER = 122


def _all_exes(root: Path) -> list[str]:
    # каталог версии после установки не меняется — рекурсивный обход один раз на версию
    key = str(root)
    if key not in _scan_cache:
        _scan_cache[key] = [str(p) for p in root.rglob("*.exe") if p.is_file()]
    return _scan_cache[key]


def _msix_roots(family: str) -> list[Path]:
    # MSIX кладёт каждую версию в новый каталог WindowsApps\Claude_<ver>_..., а листинг
    # WindowsApps закрыт даже админу — поэтому спрашиваем путь у системы по семейству пакета
    count, blen = ctypes.c_uint32(0), ctypes.c_uint32(0)
    rc = _k32.GetPackagesByPackageFamily(family, ctypes.byref(count), None, ctypes.byref(blen), None)
    if rc != ERROR_INSUFFICIENT_BUFFER or not count.value:
        return []
    names = (ctypes.c_wchar_p * count.value)()
    buf = ctypes.create_unicode_buffer(blen.value)
    if _k32.GetPackagesByPackageFamily(family, ctypes.byref(count), names, ctypes.byref(blen), buf):
        return []
    res = []
    for name in names[:count.value]:
        plen = ctypes.c_uint32(0)
        _k32.GetPackagePathByFullName(name, ctypes.byref(plen), None)
        pbuf = ctypes.create_unicode_buffer(plen.value or 1)
        if _k32.GetPackagePathByFullName(name, ctypes.byref(plen), pbuf) == 0 and Path(pbuf.value).is_dir():
            res.append(Path(pbuf.value))
    return res


def installed_claude() -> list[str]:
    # весь пакет целиком: кроме claude.exe в сеть ходят cowork-svc, claude-ssh-*, github-mcp-server
    found: list[str] = []
    for root in _msix_roots(CLAUDE_MSIX_FAMILY):
        found += _all_exes(root)
    for app_dir in (LOCAL / "AnthropicClaude").glob("app-*"):
        found += _all_exes(app_dir)
    for root, pattern in CLAUDE_GLOBS:
        if root.is_dir():
            found += [str(p) for p in root.glob(pattern) if p.is_file()]
    return found


_dir_cache: dict[str, tuple[float, list[str]]] = {}


def exes_in(path: str) -> list[str]:
    """exe из папки (рекурсивно, кэш 15 с — папку мог выбрать пользователь, она может меняться) или сам exe."""
    p = Path(path)
    if p.is_file():
        return [str(p)] if p.suffix.lower() == ".exe" else []
    if not p.is_dir():
        return []
    now = time.monotonic()
    hit = _dir_cache.get(str(p))
    if hit and now - hit[0] < 15:
        return hit[1]
    found = []
    for f in p.rglob("*.exe"):
        found.append(str(f))
        if len(found) >= 500:  # случайно выбранный C:\ не должен повесить программу
            break
    _dir_cache[str(p)] = (now, found)
    return found


# процессы VPN-клиентов: в режиме «весь ПК» им нужен прямой выход к серверу
VPN_PROCS = {"happ.exe", "happd.exe", "xray.exe", "sing-box.exe", "v2ray.exe", "clash.exe", "mihomo.exe",
             "hiddify.exe", "nekobox.exe", "nekoray.exe", "throne.exe", "amneziavpn.exe", "wireguard.exe"}
_SUBDIRS = {"core", "tun", "tun2", "bin", "cores", "app"}


def vpn_client_exes() -> list[str]:
    """Все exe из папок запущенных VPN-клиентов (у Happ рядом лежат core\\xray, tun\\sing-box и т.д.)."""
    roots = set()
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() in VPN_PROCS:
            try:
                d = Path(p.exe()).parent
            except (psutil.Error, OSError):
                continue
            roots.add(d.parent if d.name.lower() in _SUBDIRS else d)
    out = []
    for r in roots:
        out += _all_exes(r)
    return out


_VER_DESKTOP = re.compile(r"\\Claude_(\d+(?:\.\d+)+)_", re.I)
_VER_CODE = re.compile(r"\\claude-code\\(\d+(?:\.\d+)+)\\", re.I)


def _vkey(v: str) -> tuple:
    return tuple(int(x) for x in v.split("."))


def claude_versions(paths) -> dict[str, str]:
    desk = {m.group(1) for p in paths if (m := _VER_DESKTOP.search(p))}
    code = {m.group(1) for p in paths if (m := _VER_CODE.search(p))}
    return {"desktop": max(desk, key=_vkey) if desk else "", "code": max(code, key=_vkey) if code else ""}


def running_claude(names: set[str] = frozenset()) -> list[str]:
    """Пути запущенных claude.exe и процессов с именами из names (exe() дорогой — берём только у них)."""
    want = {n.lower() for n in names} | {"claude.exe"}
    res = []
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() in want:
            try:
                res.append(p.exe())
            except (psutil.Error, OSError):
                pass
    return res


def dedup(paths) -> dict[str, str]:
    """casefold-путь -> путь как есть: Windows отдаёт один и тот же exe в разном регистре."""
    out: dict[str, str] = {}
    for p in paths:
        out.setdefault(os.path.normcase(os.path.abspath(p)), p)
    return out


@dataclass
class NetStatus:
    tun_name: str | None = None
    tun_ips: list[str] = field(default_factory=list)
    tun_up: bool = False
    route_src: str | None = None
    rx: int = 0
    tx: int = 0

    @property
    def via_vpn(self) -> bool:
        return self.tun_up and self.route_src in self.tun_ips


def _route_source_ip() -> str | None:
    # connect() у UDP ничего не отправляет, но заставляет ОС выбрать маршрут и исходный адрес —
    # ровно тот, с которого сейчас пошло бы соединение Claude в интернет
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("1.1.1.1", 443))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def net_status() -> NetStatus:
    st = NetStatus(route_src=_route_source_ip())
    addrs = psutil.net_if_addrs()
    stats = psutil.net_if_stats()
    for name, lst in addrs.items():
        if any(h in name.lower() for h in TUN_HINTS):
            ips = [a.address.split("%")[0] for a in lst if a.family in (socket.AF_INET, socket.AF_INET6)]
            ips = [ip for ip in ips if not ip.lower().startswith("fe80")]
            if not ips:
                continue
            st.tun_name, st.tun_ips = name, ips
            st.tun_up = bool(stats.get(name) and stats[name].isup)
            io = psutil.net_io_counters(pernic=True).get(name)
            if io:
                st.rx, st.tx = io.bytes_recv, io.bytes_sent
            break
    return st
