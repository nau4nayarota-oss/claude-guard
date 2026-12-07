"""Поиск exe Claude, TUN-адаптера VPN и текущего маршрута."""
import ctypes
import ipaddress
import os
import re
import socket
import subprocess
import time
import winreg
from ctypes import wintypes as wt
from dataclasses import dataclass, field
from pathlib import Path

import psutil

# Подстроки в имени или описании адаптера, по которым узнаём VPN. Описание выручает, когда имя задаёт пользователь:
# у WireGuard адаптер зовётся как туннель («wg0», «Дом»), а в описании — «WireGuard Tunnel»; у клиентов на xray,
# sing-box и clash — «Wintun Userspace Tunnel»
TUN_HINTS = ("happ", "xray", "sing-box", "singbox", "wintun", "tun2socks", "clash", "mihomo", "hiddify", "v2ray",
             "nekoray", "throne", "wireguard", "amnezia", "tap-windows", "openvpn", "cloudflare", "nordlynx",
             "surfshark", "mullvad", "windscribe", "outline", "vpn")
# сети между своими устройствами, а не выход в интернет — VPN для нас не они, даже если в имени есть «VPN»
TUN_EXCLUDE = ("tailscale", "zerotier", "hamachi", "radmin")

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


def proc_scan(names: set[str]) -> dict[str, set[str]]:
    """Имя процесса -> пути exe, только для нужных имён: exe() дорогой, остальные процессы не трогаем."""
    want = {n.lower() for n in names}
    out: dict[str, set[str]] = {}
    for p in psutil.process_iter(["name"]):
        n = (p.info["name"] or "").lower()
        if n in want:
            try:
                out.setdefault(n, set()).add(p.exe())
            except (psutil.Error, OSError):
                pass
    return out


def vpn_client_exes(procs: dict[str, set[str]]) -> list[str]:
    """Все exe из папок запущенных VPN-клиентов (у Happ рядом лежат core\\xray, tun\\sing-box и т.д.)."""
    roots = set()
    for n in VPN_PROCS:
        for exe in procs.get(n, ()):
            d = Path(exe).parent
            roots.add(d.parent if d.name.lower() in _SUBDIRS else d)
    out = []
    for r in roots:
        out += _all_exes(r)
    return out


_VER_DESKTOP = re.compile(r"\\Claude_(\d+(?:\.\d+)+)_", re.I)
_VER_CODE = re.compile(r"\\claude-code\\(\d+(?:\.\d+)+)\\", re.I)


class _PE32(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


_k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
_k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
_k32.Process32FirstW.argtypes = _k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_PE32)]
_k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_k32.OpenProcess.restype = wt.HANDLE
_k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_wchar_p, ctypes.POINTER(wt.DWORD)]
_k32.CloseHandle.argtypes = [wt.HANDLE]
_k32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4


def _proc_table() -> list[tuple[int, int, str]]:
    """(pid, ppid, имя exe) всех процессов одним снимком. psutil для ppid снимает таблицу заново
    на каждый процесс — 3 с с GIL, окно бы замирало."""
    snap = _k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wt.HANDLE(-1).value:
        return []
    out, e = [], _PE32()
    e.dwSize = ctypes.sizeof(_PE32)
    try:
        ok = _k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out.append((e.th32ProcessID, e.th32ParentProcessID, e.szExeFile.lower()))
            ok = _k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        _k32.CloseHandle(snap)
    return out


def _exe_of(pid: int) -> str:
    h = _k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), wt.DWORD(1024)
        return buf.value if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        _k32.CloseHandle(h)


def _created(pid: int) -> int:
    h = _k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return 0
    try:
        t = [wt.FILETIME() for _ in range(4)]
        if not _k32.GetProcessTimes(h, *(ctypes.byref(x) for x in t)):
            return 0
        return t[0].dwHighDateTime << 32 | t[0].dwLowDateTime
    finally:
        _k32.CloseHandle(h)


def descendants(parent_paths) -> list[str]:
    """exe всех процессов, запущенных программами под защитой (на любую глубину)."""
    want = {os.path.normcase(os.path.abspath(p)) for p in parent_paths}
    names = {os.path.basename(p) for p in want}
    table = _proc_table()
    kids: dict[int, list[int]] = {}
    for pid, ppid, _ in table:
        kids.setdefault(ppid, []).append(pid)
    parents = {pid for pid, _, name in table if name in names and os.path.normcase(_exe_of(pid)) in want}
    born = {p: _created(p) for p in parents}
    out, seen, stack = set(), set(parents), list(parents)
    while stack:
        par = stack.pop()
        for c in kids.get(par, ()):
            if c in seen:
                continue
            # Windows не переназначает родителя: у сироты ppid указывает на умерший процесс. Если этот pid
            # потом достался программе под защитой, сирота (у wininit.exe — вместе со всеми службами)
            # выглядит её потомком. Настоящий потомок всегда запущен позже родителя
            t = _created(c)
            if not t or t < born[par]:
                continue
            seen.add(c)
            born[c] = t
            stack.append(c)
            exe = _exe_of(c)
            if exe and os.path.normcase(exe) not in want:
                out.add(exe)
    return sorted(out)


def leak_report() -> dict:
    """DNS и IPv6 мимо VPN — для карточки «Проверка утечек»."""
    found = [a for a in _adapters(with_dns=True) if not a.loopback and a.up]
    vpn = {a.name for a in found if a.vpn_like}
    dns = [(a.name, a.dns) for a in found if a.name not in vpn and a.dns]
    ipv6 = [(a.name, ip) for a in found if a.name not in vpn for ip in a.ips
            if ":" in ip and ipaddress.ip_address(ip).is_global]
    return {"dns": dns, "ipv6": ipv6, "smhnr_off": smhnr_disabled()}


_SMHNR_KEY = r"SOFTWARE\Policies\Microsoft\Windows NT\DNSClient"


def smhnr_disabled() -> bool:
    """Выключена ли рассылка DNS-запросов сразу во все адаптеры (Smart Multi-Homed Name Resolution)."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _SMHNR_KEY) as k:
            return bool(winreg.QueryValueEx(k, "DisableSmartNameResolution")[0])
    except OSError:
        return False


def set_smhnr_disabled(on: bool) -> None:
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, _SMHNR_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, "DisableSmartNameResolution", 0, winreg.REG_DWORD, 1)
        else:
            try:
                winreg.DeleteValue(k, "DisableSmartNameResolution")
            except FileNotFoundError:
                pass


# окна VPN-клиентов: их перезапуск обычно и поднимает туннель заново (ядра и службы не трогаем)
VPN_GUI = {"happ.exe", "v2rayn.exe", "hiddify.exe", "nekoray.exe", "nekobox.exe", "throne.exe", "clash-verge.exe",
           "amneziavpn.exe"}


def restart_vpn_gui() -> list[str]:
    """Закрывает запущенный VPN-клиент и открывает заново через explorer.exe — от имени пользователя,
    а не нашего администратора: иначе подменённый «happ.exe» получил бы права админа."""
    exes: dict[str, list[int]] = {}
    for pid, _, name in _proc_table():
        if name in VPN_GUI:
            exe = _exe_of(pid)
            if exe:
                exes.setdefault(exe, []).append(pid)
    for pids in exes.values():
        for pid in pids:
            try:
                p = psutil.Process(pid)
                for c in p.children(recursive=True):
                    c.kill()
                p.kill()
            except psutil.Error:
                pass
    if exes:
        time.sleep(1.5)  # даём процессу освободить туннель и мьютекс единственного экземпляра
    for exe in exes:
        subprocess.Popen(["explorer.exe", exe])
    return [os.path.basename(e) for e in exes]


def kill_exes(paths) -> list[str]:
    """Завершает все процессы с этими exe; возвращает имена закрытых."""
    want = {os.path.normcase(os.path.abspath(p)) for p in paths}
    closed = []
    for p in psutil.process_iter(["exe", "name"]):
        try:
            exe = p.info["exe"]
            if p.pid != os.getpid() and exe and os.path.normcase(os.path.abspath(exe)) in want:
                p.kill()
                closed.append(p.info["name"] or os.path.basename(exe))
        except (psutil.Error, OSError):
            pass
    return closed


def _vkey(v: str) -> tuple:
    return tuple(int(x) for x in v.split("."))


def claude_versions(paths) -> dict[str, str]:
    desk = {m.group(1) for p in paths if (m := _VER_DESKTOP.search(p))}
    code = {m.group(1) for p in paths if (m := _VER_CODE.search(p))}
    return {"desktop": max(desk, key=_vkey) if desk else "", "code": max(code, key=_vkey) if code else ""}


def dedup(paths) -> dict[str, str]:
    """casefold-путь -> путь как есть: Windows отдаёт один и тот же exe в разном регистре."""
    out: dict[str, str] = {}
    for p in paths:
        out.setdefault(os.path.normcase(os.path.abspath(p)), p)
    return out


@dataclass
class Adapter:
    name: str
    desc: str
    index: int
    up: bool
    ips: list[str]
    loopback: bool
    hardware: bool  # физическая сетевая карта или Hyper-V — VPN-адаптером быть не может
    dns: list[str] = field(default_factory=list)

    @property
    def vpn_like(self) -> bool:
        text = f"{self.name} {self.desc}".lower()
        return any(h in text for h in TUN_HINTS) and not any(x in text for x in TUN_EXCLUDE)


@dataclass
class NetStatus:
    tun_name: str | None = None
    tun_ips: list[str] = field(default_factory=list)
    tun_up: bool = False
    route_src: str | None = None
    rx: int = 0
    tx: int = 0
    # все адаптеры с адресами (имя, адреса) — для выбора вручную в настройках
    adapters: list[tuple[str, list[str]]] = field(default_factory=list)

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


# Адаптеры и счётчики байт — напрямую через iphlpapi. psutil делает то же самое, но держит GIL все ~20 мс
# вызова, и раз в секунду окно замирало на пару кадров; ctypes на время вызова GIL отпускает.
_iphlp = ctypes.WinDLL("iphlpapi")
GAA_FLAGS = 0x2 | 0x4 | 0x8  # без anycast, multicast и DNS-серверов
ERROR_BUFFER_OVERFLOW = 111
IF_OPER_UP = 1
IF_TYPE_LOOPBACK = 24


class _SOCKET_ADDRESS(ctypes.Structure):
    _fields_ = [("lpSockaddr", ctypes.c_void_p), ("iSockaddrLength", ctypes.c_int)]


class _UNICAST(ctypes.Structure):
    pass


_UNICAST._fields_ = [("Length", ctypes.c_ulong), ("Flags", ctypes.c_ulong), ("Next", ctypes.POINTER(_UNICAST)),
                     ("Address", _SOCKET_ADDRESS)]


class _ADAPTER(ctypes.Structure):  # IP_ADAPTER_ADDRESSES_LH до OperStatus — дальше не нужно
    pass


_ADAPTER._fields_ = [
    ("Length", ctypes.c_ulong), ("IfIndex", ctypes.c_ulong), ("Next", ctypes.POINTER(_ADAPTER)),
    ("AdapterName", ctypes.c_char_p), ("FirstUnicastAddress", ctypes.POINTER(_UNICAST)),
    ("FirstAnycastAddress", ctypes.c_void_p), ("FirstMulticastAddress", ctypes.c_void_p),
    ("FirstDnsServerAddress", ctypes.c_void_p), ("DnsSuffix", ctypes.c_wchar_p), ("Description", ctypes.c_wchar_p),
    ("FriendlyName", ctypes.c_wchar_p), ("PhysicalAddress", ctypes.c_ubyte * 8),
    ("PhysicalAddressLength", ctypes.c_ulong), ("Flags", ctypes.c_ulong), ("Mtu", ctypes.c_ulong),
    ("IfType", ctypes.c_ulong), ("OperStatus", ctypes.c_int)]


class _MIB_IF_ROW2(ctypes.Structure):
    _fields_ = [
        ("InterfaceLuid", ctypes.c_uint64), ("InterfaceIndex", ctypes.c_ulong), ("InterfaceGuid", ctypes.c_ubyte * 16),
        ("Alias", ctypes.c_wchar * 257), ("Description", ctypes.c_wchar * 257),
        ("PhysicalAddressLength", ctypes.c_ulong), ("PhysicalAddress", ctypes.c_ubyte * 32),
        ("PermanentPhysicalAddress", ctypes.c_ubyte * 32), ("Mtu", ctypes.c_ulong), ("Type", ctypes.c_ulong),
        ("TunnelType", ctypes.c_int), ("MediaType", ctypes.c_int), ("PhysicalMediumType", ctypes.c_int),
        ("AccessType", ctypes.c_int), ("DirectionType", ctypes.c_int), ("InterfaceAndOperStatusFlags", ctypes.c_ubyte),
        ("OperStatus", ctypes.c_int), ("AdminStatus", ctypes.c_int), ("MediaConnectState", ctypes.c_int),
        ("NetworkGuid", ctypes.c_ubyte * 16), ("ConnectionType", ctypes.c_int),
        ("TransmitLinkSpeed", ctypes.c_uint64), ("ReceiveLinkSpeed", ctypes.c_uint64),
        ("InOctets", ctypes.c_uint64), ("InUcastPkts", ctypes.c_uint64), ("InNUcastPkts", ctypes.c_uint64),
        ("InDiscards", ctypes.c_uint64), ("InErrors", ctypes.c_uint64), ("InUnknownProtos", ctypes.c_uint64),
        ("InUcastOctets", ctypes.c_uint64), ("InMulticastOctets", ctypes.c_uint64),
        ("InBroadcastOctets", ctypes.c_uint64), ("OutOctets", ctypes.c_uint64), ("OutUcastPkts", ctypes.c_uint64),
        ("OutNUcastPkts", ctypes.c_uint64), ("OutDiscards", ctypes.c_uint64), ("OutErrors", ctypes.c_uint64),
        ("OutUcastOctets", ctypes.c_uint64), ("OutMulticastOctets", ctypes.c_uint64),
        ("OutBroadcastOctets", ctypes.c_uint64), ("OutQLen", ctypes.c_uint64)]


_iphlp.GetAdaptersAddresses.argtypes = [ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.POINTER(ctypes.c_ulong)]
_iphlp.GetAdaptersAddresses.restype = ctypes.c_ulong
_iphlp.GetIfEntry2.argtypes = [ctypes.POINTER(_MIB_IF_ROW2)]
_iphlp.GetIfEntry2.restype = ctypes.c_ulong
_gaa_buf = ctypes.create_string_buffer(32 * 1024)


def _sockaddr_ip(sa: _SOCKET_ADDRESS) -> str | None:
    if not sa.lpSockaddr:
        return None
    raw = ctypes.string_at(sa.lpSockaddr, sa.iSockaddrLength)
    family = int.from_bytes(raw[:2], "little")
    if family == socket.AF_INET:
        return socket.inet_ntop(socket.AF_INET, raw[4:8])
    if family == socket.AF_INET6:
        return socket.inet_ntop(socket.AF_INET6, raw[8:24])
    return None


def _adapters(with_dns: bool = False) -> list[Adapter]:
    """Сетевые адаптеры с адресами; имена — те же, что показывает psutil и «Сетевые подключения»."""
    global _gaa_buf
    size = ctypes.c_ulong(len(_gaa_buf))
    rc = ERROR_BUFFER_OVERFLOW
    for _ in range(3):
        flags = GAA_FLAGS & ~0x8 if with_dns else GAA_FLAGS
        rc = _iphlp.GetAdaptersAddresses(socket.AF_UNSPEC, flags, None, _gaa_buf, ctypes.byref(size))
        if rc != ERROR_BUFFER_OVERFLOW:
            break
        _gaa_buf = ctypes.create_string_buffer(size.value + 4096)
        size = ctypes.c_ulong(len(_gaa_buf))
    if rc != 0:
        return []
    out = []
    node = ctypes.cast(_gaa_buf, ctypes.POINTER(_ADAPTER))
    while node:
        a = node.contents
        ips, u = [], a.FirstUnicastAddress
        while u:
            ip = _sockaddr_ip(u.contents.Address)
            if ip:
                ips.append(ip)
            u = u.contents.Next
        # fe80:: и 169.254.x — автоадреса без сети: у выключенного TAP они есть, но в интернет не ведут
        ips = [ip for ip in ips if not ip.lower().startswith(("fe80", "169.254."))]
        row = _MIB_IF_ROW2(InterfaceIndex=a.IfIndex)
        hw = _iphlp.GetIfEntry2(ctypes.byref(row)) == 0 and bool(row.InterfaceAndOperStatusFlags & 1)
        desc = a.Description or ""
        dns, d = [], ctypes.cast(a.FirstDnsServerAddress, ctypes.POINTER(_UNICAST)) if with_dns else None
        while d:  # у IP_ADAPTER_DNS_SERVER_ADDRESS те же первые поля, что у unicast
            ip = _sockaddr_ip(d.contents.Address)
            if ip and not ip.lower().startswith("fec0:"):  # fec0::… — устаревшие «site-local» заглушки Windows
                dns.append(ip)
            d = d.contents.Next
        out.append(Adapter(a.FriendlyName or "", desc, int(a.IfIndex), a.OperStatus == IF_OPER_UP,
                           ips, a.IfType == IF_TYPE_LOOPBACK, hw or "hyper-v" in desc.lower(), dns))
        node = a.Next
    return out


def net_status(adapter: str = "") -> NetStatus:
    """adapter — имя адаптера, выбранного вручную; пусто — ищем VPN сами."""
    st = NetStatus(route_src=_route_source_ip())
    # реальная карта в роли «VPN» пустила бы трафик с настоящего IP — такие не предлагаем и не принимаем
    found = [a for a in _adapters() if not a.loopback and not a.hardware]
    st.adapters = [(a.name, a.ips) for a in found if a.ips]
    cands = [a for a in found if a.ips and (a.name == adapter if adapter else a.vpn_like)]
    # из нескольких VPN-адаптеров берём тот, через который сейчас идёт маршрут в интернет,
    # иначе первый поднятый: установленный, но выключенный WARP не должен перебить рабочий Happ
    pick = (next((a for a in cands if st.route_src in a.ips), None) or next((a for a in cands if a.up), None)
            or (cands[0] if cands else None))
    if pick:
        st.tun_name, st.tun_ips, st.tun_up = pick.name, pick.ips, pick.up
        row = _MIB_IF_ROW2(InterfaceIndex=pick.index)
        if _iphlp.GetIfEntry2(ctypes.byref(row)) == 0:
            st.rx, st.tx = row.InOctets, row.OutOctets
    return st
