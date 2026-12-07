"""Фильтры WFP: процессам Claude разрешено выходить в сеть только с адреса TUN-адаптера и через loopback.

Работает напрямую через Windows Filtering Platform, поэтому не зависит от того,
включён ли Windows Firewall. Фильтры persistent: переживают ребут и падение программы.
"""
import ctypes
import ipaddress
import uuid
from ctypes import wintypes as wt
from dataclasses import dataclass

_fwp = ctypes.WinDLL("fwpuclnt.dll")
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)

# Ключи из fwpmu.h
LAYER_CONNECT_V4 = uuid.UUID("c38d57d1-05a7-4c33-904f-7fbceee60e82")
LAYER_CONNECT_V6 = uuid.UUID("4a72393b-319f-44bc-84c3-ba54dcb3b6b4")
COND_APP_ID = uuid.UUID("d78e1e87-8644-4ea5-9437-d809ecefc971")
COND_LOCAL_ADDR = uuid.UUID("d9ee00de-c1ef-4617-bfe3-ffd8f5a08957")
COND_FLAGS = uuid.UUID("632ce23b-5167-435c-86d7-e903684aa80c")
COND_REMOTE_ADDR = uuid.UUID("b235ae9a-1d64-49b8-a44c-5ff3d9095045")
COND_REMOTE_PORT = uuid.UUID("c35a604d-d22b-4e1a-91b4-68f674ee674b")
COND_PROTOCOL = uuid.UUID("3971ef2b-623e-4f9a-8cb1-6e79b806b9a7")

# локалка, линк-локал и мультикаст — в режиме «весь ПК» по галке «разрешить локальную сеть»
LAN_V4 = [ipaddress.IPv4Network(n) for n in
          ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "224.0.0.0/4", "255.255.255.255/32")]
LAN_V6 = [ipaddress.IPv6Network(n) for n in ("fe80::/10", "fc00::/7", "ff00::/8")]
# Входящие адреса Anthropic (api.anthropic.com): https://docs.anthropic.com/en/api/ip-addresses
ANTHROPIC_V4 = [ipaddress.IPv4Network("160.79.104.0/23")]
ANTHROPIC_V6 = [ipaddress.IPv6Network("2607:6bc0::/48")]
IPPROTO_UDP = 17

# Свой сублейер — по нему находим и чистим только наши фильтры
SUBLAYER_KEY = uuid.UUID("5c7d2a0e-6f1b-4c1e-9a53-c1a0de9a7d01")

FWP_UINT8, FWP_UINT16, FWP_UINT32, FWP_BYTE_ARRAY16, FWP_BYTE_BLOB_TYPE = 1, 2, 3, 11, 12
FWP_V4_ADDR_MASK, FWP_V6_ADDR_MASK = 0x100, 0x101
MATCH_EQUAL, MATCH_FLAGS_ALL_SET, MATCH_PREFIX = 0, 6, 11
ACTION_BLOCK, ACTION_PERMIT = 0x1001, 0x1002
FLAG_IS_LOOPBACK = 0x1
PERSISTENT = 0x1
SESSION_DYNAMIC = 0x1
RPC_C_AUTHN_WINNT = 10

FWP_E_SUBLAYER_NOT_FOUND = 0x80320007
FWP_E_ALREADY_EXISTS = 0x80320009


class WfpError(OSError):
    pass


def _check(code: int, what: str) -> None:
    if code:
        raise WfpError(f"{what}: 0x{code & 0xFFFFFFFF:08X}")


class GUID(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16), ("d4", ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, u: uuid.UUID) -> "GUID":
        return cls.from_buffer_copy(u.bytes_le)

    def uuid(self) -> uuid.UUID:
        return uuid.UUID(bytes_le=bytes(self))


class BLOB(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


class DISPLAY(ctypes.Structure):
    _fields_ = [("name", ctypes.c_wchar_p), ("description", ctypes.c_wchar_p)]


class _ValU(ctypes.Union):
    _fields_ = [("u8", ctypes.c_uint8), ("u16", ctypes.c_uint16), ("u32", ctypes.c_uint32), ("ptr", ctypes.c_void_p)]


class V4MASK(ctypes.Structure):
    _fields_ = [("addr", ctypes.c_uint32), ("mask", ctypes.c_uint32)]


class V6MASK(ctypes.Structure):
    _fields_ = [("addr", ctypes.c_ubyte * 16), ("prefixLength", ctypes.c_uint8)]


class VALUE(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("v", _ValU)]


class CONDITION(ctypes.Structure):
    _fields_ = [("fieldKey", GUID), ("matchType", ctypes.c_int), ("value", VALUE)]


class ACTION(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("filterType", GUID)]


class _CtxU(ctypes.Union):
    _fields_ = [("raw", ctypes.c_uint64), ("key", GUID)]


class FILTER(ctypes.Structure):
    _fields_ = [
        ("filterKey", GUID),
        ("displayData", DISPLAY),
        ("flags", ctypes.c_uint32),
        ("providerKey", ctypes.POINTER(GUID)),
        ("providerData", BLOB),
        ("layerKey", GUID),
        ("subLayerKey", GUID),
        ("weight", VALUE),
        ("numFilterConditions", ctypes.c_uint32),
        ("filterCondition", ctypes.POINTER(CONDITION)),
        ("action", ACTION),
        ("ctx", _CtxU),
        ("reserved", ctypes.POINTER(GUID)),
        ("filterId", ctypes.c_uint64),
        ("effectiveWeight", VALUE),
    ]


class SUBLAYER(ctypes.Structure):
    _fields_ = [
        ("subLayerKey", GUID),
        ("displayData", DISPLAY),
        ("flags", ctypes.c_uint32),
        ("providerKey", ctypes.POINTER(GUID)),
        ("providerData", BLOB),
        ("weight", ctypes.c_uint16),
    ]


class SESSION(ctypes.Structure):
    _fields_ = [
        ("sessionKey", GUID),
        ("displayData", DISPLAY),
        ("flags", ctypes.c_uint32),
        ("txnWaitTimeoutInMSec", ctypes.c_uint32),
        ("processId", wt.DWORD),
        ("sid", ctypes.c_void_p),
        ("username", ctypes.c_wchar_p),
        ("kernelMode", wt.BOOL),
    ]


# --- журнал отброшенных соединений (net events) ---
NE_TYPE_CLASSIFY_DROP = 3
NE_FLAG_IP_PROTOCOL, NE_FLAG_REMOTE_ADDR, NE_FLAG_REMOTE_PORT, NE_FLAG_APP_ID = 0x1, 0x4, 0x10, 0x20
OPT_COLLECT_NET_EVENTS = 0


class FILETIME(ctypes.Structure):
    _fields_ = [("lo", ctypes.c_uint32), ("hi", ctypes.c_uint32)]

    @classmethod
    def of(cls, v: int) -> "FILETIME":
        return cls(v & 0xFFFFFFFF, v >> 32)

    def value(self) -> int:
        return self.hi << 32 | self.lo


class _Addr(ctypes.Union):
    _fields_ = [("v4", ctypes.c_uint32), ("v6", ctypes.c_ubyte * 16)]


class NE_HEADER0(ctypes.Structure):
    _fields_ = [("timeStamp", FILETIME), ("flags", ctypes.c_uint32), ("ipVersion", ctypes.c_int),
                ("ipProtocol", ctypes.c_uint8), ("localAddr", _Addr), ("remoteAddr", _Addr),
                ("localPort", ctypes.c_uint16), ("remotePort", ctypes.c_uint16), ("scopeId", ctypes.c_uint32),
                ("appId", BLOB), ("userId", ctypes.c_void_p)]


class NE_DROP0(ctypes.Structure):
    _fields_ = [("filterId", ctypes.c_uint64), ("layerId", ctypes.c_uint16)]


class NET_EVENT0(ctypes.Structure):
    _fields_ = [("header", NE_HEADER0), ("type", ctypes.c_int), ("detail", ctypes.c_void_p)]


class NE_TEMPLATE0(ctypes.Structure):
    _fields_ = [("startTime", FILETIME), ("endTime", FILETIME), ("numFilterConditions", ctypes.c_uint32),
                ("filterCondition", ctypes.c_void_p)]


@dataclass(frozen=True)
class Drop:
    time: int      # FILETIME
    app: str       # имя exe
    remote: str    # ip:port
    filter: str    # имя нашего фильтра


class FILTER_ENUM_TEMPLATE(ctypes.Structure):
    _fields_ = [("providerKey", ctypes.POINTER(GUID)), ("layerKey", GUID), ("enumType", ctypes.c_int),
                ("flags", ctypes.c_uint32), ("providerContextTemplate", ctypes.c_void_p),
                ("numFilterConditions", ctypes.c_uint32), ("filterCondition", ctypes.c_void_p),
                ("actionMask", ctypes.c_uint32), ("calloutKey", ctypes.POINTER(GUID))]


class FILTER_SUBSCRIPTION(ctypes.Structure):
    _fields_ = [("enumTemplate", ctypes.POINTER(FILTER_ENUM_TEMPLATE)), ("flags", ctypes.c_uint32),
                ("sessionKey", GUID)]


class FILTER_CHANGE(ctypes.Structure):
    _fields_ = [("changeType", ctypes.c_int), ("filterKey", GUID), ("filterId", ctypes.c_uint64)]


CHANGE_CB = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.POINTER(FILTER_CHANGE))
SUB_NOTIFY_ON_DELETE = 0x2
CHANGE_DELETE = 2

_H = wt.HANDLE
_fwp.FwpmEngineOpen0.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(SESSION), ctypes.POINTER(_H)]
_fwp.FwpmEngineClose0.argtypes = [_H]
_fwp.FwpmTransactionBegin0.argtypes = [_H, ctypes.c_uint32]
_fwp.FwpmTransactionCommit0.argtypes = [_H]
_fwp.FwpmTransactionAbort0.argtypes = [_H]
_fwp.FwpmSubLayerAdd0.argtypes = [_H, ctypes.POINTER(SUBLAYER), ctypes.c_void_p]
_fwp.FwpmSubLayerDeleteByKey0.argtypes = [_H, ctypes.POINTER(GUID)]
_fwp.FwpmFilterAdd0.argtypes = [_H, ctypes.POINTER(FILTER), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)]
_fwp.FwpmFilterDeleteById0.argtypes = [_H, ctypes.c_uint64]
_fwp.FwpmFilterCreateEnumHandle0.argtypes = [_H, ctypes.c_void_p, ctypes.POINTER(_H)]
_fwp.FwpmFilterEnum0.argtypes = [_H, _H, ctypes.c_uint32, ctypes.POINTER(ctypes.POINTER(ctypes.POINTER(FILTER))), ctypes.POINTER(ctypes.c_uint32)]
_fwp.FwpmFilterDestroyEnumHandle0.argtypes = [_H, _H]
_fwp.FwpmFreeMemory0.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
_fwp.FwpmGetAppIdFromFileName0.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.POINTER(BLOB))]
_fwp.FwpmFilterSubscribeChanges0.argtypes = [_H, ctypes.POINTER(FILTER_SUBSCRIPTION), CHANGE_CB, ctypes.c_void_p,
                                            ctypes.POINTER(_H)]
_fwp.FwpmFilterSubscribeChanges0.restype = ctypes.c_uint32
_fwp.FwpmFilterUnsubscribeChanges0.argtypes = [_H, _H]
_fwp.FwpmFilterUnsubscribeChanges0.restype = ctypes.c_uint32
_fwp.FwpmNetEventCreateEnumHandle0.argtypes = [_H, ctypes.POINTER(NE_TEMPLATE0), ctypes.POINTER(_H)]
_fwp.FwpmNetEventEnum0.argtypes = [_H, _H, ctypes.c_uint32, ctypes.POINTER(ctypes.POINTER(ctypes.POINTER(NET_EVENT0))),
                                   ctypes.POINTER(ctypes.c_uint32)]
_fwp.FwpmNetEventDestroyEnumHandle0.argtypes = [_H, _H]
_fwp.FwpmEngineGetOption0.argtypes = [_H, ctypes.c_int, ctypes.POINTER(ctypes.POINTER(VALUE))]
_fwp.FwpmEngineSetOption0.argtypes = [_H, ctypes.c_int, ctypes.POINTER(VALUE)]
_k32.GetSystemTimeAsFileTime.argtypes = [ctypes.POINTER(FILETIME)]
for _f in ("FwpmNetEventCreateEnumHandle0", "FwpmNetEventEnum0", "FwpmNetEventDestroyEnumHandle0",
           "FwpmEngineGetOption0", "FwpmEngineSetOption0"):
    getattr(_fwp, _f).restype = ctypes.c_uint32
for _f in ("FwpmEngineOpen0", "FwpmEngineClose0", "FwpmTransactionBegin0", "FwpmTransactionCommit0",
           "FwpmTransactionAbort0", "FwpmSubLayerAdd0", "FwpmSubLayerDeleteByKey0", "FwpmFilterAdd0",
           "FwpmFilterDeleteById0", "FwpmFilterCreateEnumHandle0", "FwpmFilterEnum0",
           "FwpmFilterDestroyEnumHandle0", "FwpmGetAppIdFromFileName0"):
    getattr(_fwp, _f).restype = ctypes.c_uint32
_fwp.FwpmFreeMemory0.restype = None
_k32.QueryDosDeviceW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, wt.DWORD]
_k32.QueryDosDeviceW.restype = wt.DWORD


@dataclass(frozen=True)
class Target:
    """path — полный путь к exe (prefix=False) или начало пути каталога (prefix=True)."""
    path: str
    prefix: bool = False


def filetime_now() -> int:
    ft = FILETIME()
    _k32.GetSystemTimeAsFileTime(ctypes.byref(ft))
    return ft.value()


def nt_path(dos_path: str) -> str:
    """C:\\x\\y -> \\device\\harddiskvolume3\\x\\y, в том виде, в каком WFP хранит app id."""
    drive, rest = dos_path[:2], dos_path[2:]
    buf = ctypes.create_unicode_buffer(1024)
    if not _k32.QueryDosDeviceW(drive, buf, len(buf)):
        raise ctypes.WinError(ctypes.get_last_error())
    return (buf.value + rest).lower()


def app_id_from_file(path: str) -> bytes:
    p = ctypes.POINTER(BLOB)()
    _check(_fwp.FwpmGetAppIdFromFileName0(path, ctypes.byref(p)), f"FwpmGetAppIdFromFileName0({path})")
    try:
        return ctypes.string_at(p.contents.data, p.contents.size)
    finally:
        _fwp.FwpmFreeMemory0(ctypes.cast(ctypes.byref(p), ctypes.POINTER(ctypes.c_void_p)))


def target_blob(t: Target) -> bytes:
    if t.prefix:
        # без завершающего нуля, иначе префикс не совпадёт ни с одним полным путём
        return nt_path(t.path).encode("utf-16-le")
    try:
        return app_id_from_file(t.path)
    except WfpError:
        # API открывает файл, а самозащита антивирусов (Kaspersky) отвечает 0x5 — и из-за одного exe
        # не вставал весь набор фильтров. Blob API — тот же NT-путь в нижнем регистре с нулём на конце
        return (nt_path(t.path) + "\0").encode("utf-16-le")


class Engine:
    def __init__(self, dynamic: bool = False, sublayer: uuid.UUID = SUBLAYER_KEY):
        # тесты обязаны передавать свой sublayer: apply() сначала удаляет все фильтры сублейера,
        # и с общим ключом временная сессия снесла бы боевые фильтры пользователя
        self.sublayer = sublayer
        self.dynamic = dynamic
        self.h = _H()
        sess = SESSION()
        sess.flags = SESSION_DYNAMIC if dynamic else 0
        sess.displayData.name = "ClaudeGuard"
        _check(_fwp.FwpmEngineOpen0(None, RPC_C_AUTHN_WINNT, None, ctypes.byref(sess), ctypes.byref(self.h)),
               "FwpmEngineOpen0")
        self._keep: list = []
        self._subs: list = []  # (handle, callback, структуры) — живут, пока жива подписка

    def close(self) -> None:
        if self.h:
            for sh, *_ in self._subs:
                _fwp.FwpmFilterUnsubscribeChanges0(self.h, sh)
            self._subs.clear()
            _fwp.FwpmEngineClose0(self.h)
            self.h = _H()

    def subscribe_deletes(self, on_delete) -> None:
        """WFP сам сообщит, что фильтр удалён, — без ожидания следующей сверки. on_delete(filter_id)
        вызывается из потока RPC, поэтому внутри — только передать сигнал дальше."""
        def cb(_ctx, change):
            try:
                if change and change.contents.changeType == CHANGE_DELETE:
                    on_delete(change.contents.filterId)
            except Exception:  # исключение из обратного вызова уронило бы поток RPC
                pass
        fn = CHANGE_CB(cb)
        for layer in (LAYER_CONNECT_V4, LAYER_CONNECT_V6):
            tpl = FILTER_ENUM_TEMPLATE()
            tpl.layerKey = GUID.of(layer)
            tpl.actionMask = 0xFFFFFFFF
            sub = FILTER_SUBSCRIPTION(ctypes.pointer(tpl), SUB_NOTIFY_ON_DELETE)
            sh = _H()
            _check(_fwp.FwpmFilterSubscribeChanges0(self.h, ctypes.byref(sub), fn, None, ctypes.byref(sh)),
                   "FwpmFilterSubscribeChanges0")
            self._subs.append((sh, fn, tpl, sub))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @property
    def _pflag(self) -> int:
        return 0 if self.dynamic else PERSISTENT

    # --- низкоуровневое ---

    def _ensure_sublayer(self) -> None:
        sl = SUBLAYER()
        sl.subLayerKey = GUID.of(self.sublayer)
        sl.displayData.name = "ClaudeGuard"
        sl.displayData.description = "Claude только через VPN"
        sl.flags = self._pflag
        # максимальный вес: наш block отрабатывает раньше чужих hard-permit
        sl.weight = 0xFFFF
        code = _fwp.FwpmSubLayerAdd0(self.h, ctypes.byref(sl), None)
        if code != FWP_E_ALREADY_EXISTS:
            _check(code, "FwpmSubLayerAdd0")

    def _cond_blob(self, key: uuid.UUID, match: int, data: bytes) -> CONDITION:
        buf = ctypes.create_string_buffer(data, len(data))
        blob = BLOB(len(data), ctypes.addressof(buf))
        self._keep += [buf, blob]
        c = CONDITION(GUID.of(key), match)
        c.value.type = FWP_BYTE_BLOB_TYPE
        c.value.v.ptr = ctypes.addressof(blob)
        return c

    def _cond_u32(self, key: uuid.UUID, match: int, val: int) -> CONDITION:
        c = CONDITION(GUID.of(key), match)
        c.value.type = FWP_UINT32
        c.value.v.u32 = val
        return c

    def _cond_small(self, key: uuid.UUID, typ: int, val: int) -> CONDITION:
        c = CONDITION(GUID.of(key), MATCH_EQUAL)
        c.value.type = typ
        if typ == FWP_UINT8:
            c.value.v.u8 = val
        else:
            c.value.v.u16 = val
        return c

    def _cond_net(self, key: uuid.UUID, net) -> CONDITION:
        if net.version == 4:
            m = V4MASK(int(net.network_address), int(net.netmask))
            typ = FWP_V4_ADDR_MASK
        else:
            m = V6MASK()
            m.addr[:] = list(net.network_address.packed)
            m.prefixLength = net.prefixlen
            typ = FWP_V6_ADDR_MASK
        self._keep.append(m)
        c = CONDITION(GUID.of(key), MATCH_EQUAL)
        c.value.type = typ
        c.value.v.ptr = ctypes.addressof(m)
        return c

    def _cond_v6(self, key: uuid.UUID, addr: ipaddress.IPv6Address) -> CONDITION:
        arr = (ctypes.c_ubyte * 16).from_buffer_copy(addr.packed)
        self._keep.append(arr)
        c = CONDITION(GUID.of(key), MATCH_EQUAL)
        c.value.type = FWP_BYTE_ARRAY16
        c.value.v.ptr = ctypes.addressof(arr)
        return c

    def _add_filter(self, name: str, layer: uuid.UUID, action: int, weight: int, conds: list[CONDITION]) -> int:
        f = FILTER()
        f.filterKey = GUID.of(uuid.uuid4())
        f.displayData.name = name
        f.flags = self._pflag
        f.layerKey = GUID.of(layer)
        f.subLayerKey = GUID.of(self.sublayer)
        f.weight.type = FWP_UINT8
        f.weight.v.u8 = weight
        f.numFilterConditions = len(conds)
        if conds:  # без условий — фильтр на весь трафик слоя (режим «весь ПК»)
            arr = (CONDITION * len(conds))(*conds)
            f.filterCondition = ctypes.cast(arr, ctypes.POINTER(CONDITION))
        f.action.type = action
        fid = ctypes.c_uint64()
        _check(_fwp.FwpmFilterAdd0(self.h, ctypes.byref(f), None, ctypes.byref(fid)), f"FwpmFilterAdd0({name})")
        return fid.value

    def our_filters(self) -> list[tuple[int, str]]:
        eh = _H()
        _check(_fwp.FwpmFilterCreateEnumHandle0(self.h, None, ctypes.byref(eh)), "FwpmFilterCreateEnumHandle0")
        res: list[tuple[int, str]] = []
        try:
            while True:
                entries = ctypes.POINTER(ctypes.POINTER(FILTER))()
                n = ctypes.c_uint32()
                _check(_fwp.FwpmFilterEnum0(self.h, eh, 512, ctypes.byref(entries), ctypes.byref(n)), "FwpmFilterEnum0")
                try:
                    for i in range(n.value):
                        f = entries[i].contents
                        if f.subLayerKey.uuid() == self.sublayer:
                            res.append((f.filterId, f.displayData.name or ""))
                finally:
                    if entries:
                        _fwp.FwpmFreeMemory0(ctypes.cast(ctypes.byref(entries), ctypes.POINTER(ctypes.c_void_p)))
                if n.value < 512:
                    break
        finally:
            _fwp.FwpmFilterDestroyEnumHandle0(self.h, eh)
        return res

    def ensure_net_events(self) -> bool:
        """Сбор журнала отброшенных соединений обычно включён; если выключен — включаем (настройка BFE)."""
        pv = ctypes.POINTER(VALUE)()
        if _fwp.FwpmEngineGetOption0(self.h, OPT_COLLECT_NET_EVENTS, ctypes.byref(pv)) == 0 and pv:
            on = pv.contents.v.u32 != 0
            _fwp.FwpmFreeMemory0(ctypes.cast(ctypes.byref(pv), ctypes.POINTER(ctypes.c_void_p)))
            if on:
                return True
        v = VALUE()
        v.type = FWP_UINT32
        v.v.u32 = 1
        return _fwp.FwpmEngineSetOption0(self.h, OPT_COLLECT_NET_EVENTS, ctypes.byref(v)) == 0

    def drops_since(self, since: int, ours: dict[int, str]) -> list[Drop]:
        """Соединения, отброшенные нашими фильтрами после момента since (FILETIME)."""
        tpl = NE_TEMPLATE0(FILETIME.of(since + 1), FILETIME.of(filetime_now() + 10_000_000), 0, None)
        eh = _H()
        _check(_fwp.FwpmNetEventCreateEnumHandle0(self.h, ctypes.byref(tpl), ctypes.byref(eh)),
               "FwpmNetEventCreateEnumHandle0")
        out: list[Drop] = []
        try:
            while True:
                entries = ctypes.POINTER(ctypes.POINTER(NET_EVENT0))()
                n = ctypes.c_uint32()
                _check(_fwp.FwpmNetEventEnum0(self.h, eh, 1024, ctypes.byref(entries), ctypes.byref(n)),
                       "FwpmNetEventEnum0")
                try:
                    for i in range(n.value):
                        ev = entries[i].contents
                        if ev.type != NE_TYPE_CLASSIFY_DROP or not ev.detail:
                            continue
                        fid = ctypes.cast(ev.detail, ctypes.POINTER(NE_DROP0)).contents.filterId
                        if fid not in ours:
                            continue
                        h = ev.header
                        app = "?"
                        if h.flags & NE_FLAG_APP_ID and h.appId.data and h.appId.size:
                            raw = ctypes.string_at(h.appId.data, h.appId.size).decode("utf-16-le", "replace")
                            app = raw.rstrip("\0").rsplit("\\", 1)[-1]
                        remote = ""
                        if h.flags & NE_FLAG_REMOTE_ADDR:
                            ip = ipaddress.IPv4Address(h.remoteAddr.v4) if h.ipVersion == 0 \
                                else ipaddress.IPv6Address(bytes(h.remoteAddr.v6))
                            remote = f"{ip}:{h.remotePort}" if h.flags & NE_FLAG_REMOTE_PORT else str(ip)
                        out.append(Drop(h.timeStamp.value(), app, remote, ours[fid]))
                finally:
                    if entries:
                        _fwp.FwpmFreeMemory0(ctypes.cast(ctypes.byref(entries), ctypes.POINTER(ctypes.c_void_p)))
                if n.value < 1024:
                    break
        finally:
            _fwp.FwpmNetEventDestroyEnumHandle0(self.h, eh)
        return out

    # --- высокоуровневое ---

    def apply(self, targets: list[Target], tun_ips: list[str], system: bool = False,
              allow_apps: list[Target] = (), allow_lan: bool = True, anthropic: bool = True) -> int:
        """Атомарно заменяет все наши фильтры на новый набор. Возвращает число фильтров.

        system=False — блокируются только targets (exe Claude).
        system=True  — блокируется весь исходящий трафик ПК, кроме TUN, loopback, allow_apps (VPN-клиент,
                       которому нужен прямой выход к серверу), DHCP и, если allow_lan, локальной сети.
        anthropic    — к адресам Anthropic любая программа ходит только с адреса TUN. Вес 14: выше
                       разрешения VPN-клиенту (13), поэтому и сам xray по правилу «direct» туда не выйдет.

        Веса внутри нашего сублейера: побеждает самый тяжёлый подходящий фильтр.
        15 — TUN, loopback, DHCP, LAN; 14 — блок Anthropic; 13 — VPN-клиент; 1 — блок программ и «весь ПК».
        """
        v4 = [ipaddress.IPv4Address(a) for a in tun_ips if ipaddress.ip_address(a).version == 4]
        v6 = [ipaddress.IPv6Address(a) for a in tun_ips
              if ipaddress.ip_address(a).version == 6 and not ipaddress.ip_address(a).is_link_local]
        # до транзакции: тут могут быть ошибки файлов
        blobs = [] if system else [(t, target_blob(t)) for t in targets]
        allow_blobs = [target_blob(t) for t in allow_apps] if system else []
        _check(_fwp.FwpmTransactionBegin0(self.h, 0), "FwpmTransactionBegin0")
        try:
            for fid, _ in self.our_filters():
                _check(_fwp.FwpmFilterDeleteById0(self.h, fid), "FwpmFilterDeleteById0")
            self._ensure_sublayer()
            count = 0
            for layer in (LAYER_CONNECT_V4, LAYER_CONNECT_V6):
                tag = "v4" if layer == LAYER_CONNECT_V4 else "v6"
                # permit-фильтры глобальные: в режиме «только Claude» блокируются только его процессы,
                # остальной трафик сюда не матчится, и наш soft-permit на него не влияет
                self._add_filter(f"ClaudeGuard permit loopback {tag}", layer, ACTION_PERMIT, 15,
                                 [self._cond_u32(COND_FLAGS, MATCH_FLAGS_ALL_SET, FLAG_IS_LOOPBACK)])
                count += 1
                tun = v4 if tag == "v4" else v6
                if tun:
                    conds = [self._cond_u32(COND_LOCAL_ADDR, MATCH_EQUAL, int(a)) for a in tun] if tag == "v4" \
                        else [self._cond_v6(COND_LOCAL_ADDR, a) for a in tun]
                    self._add_filter(f"ClaudeGuard permit tun {tag}", layer, ACTION_PERMIT, 15, conds)
                    count += 1
                if anthropic:
                    nets = ANTHROPIC_V4 if tag == "v4" else ANTHROPIC_V6
                    self._add_filter(f"ClaudeGuard block anthropic {tag}", layer, ACTION_BLOCK, 14,
                                     [self._cond_net(COND_REMOTE_ADDR, n) for n in nets])
                    count += 1
                if system:
                    if allow_blobs:  # одинаковое поле в нескольких условиях = ИЛИ
                        self._add_filter(f"ClaudeGuard permit vpn-client {tag}", layer, ACTION_PERMIT, 13,
                                         [self._cond_blob(COND_APP_ID, MATCH_EQUAL, b) for b in allow_blobs])
                        count += 1
                    # без DHCP адрес на физическом адаптере протухнет, и VPN не сможет переподключиться
                    self._add_filter(f"ClaudeGuard permit dhcp {tag}", layer, ACTION_PERMIT, 15,
                                     [self._cond_small(COND_PROTOCOL, FWP_UINT8, IPPROTO_UDP),
                                      self._cond_small(COND_REMOTE_PORT, FWP_UINT16, 67 if tag == "v4" else 547)])
                    count += 1
                    if allow_lan:
                        nets = LAN_V4 if tag == "v4" else LAN_V6
                        self._add_filter(f"ClaudeGuard permit lan {tag}", layer, ACTION_PERMIT, 15,
                                         [self._cond_net(COND_REMOTE_ADDR, n) for n in nets])
                        count += 1
                    self._add_filter(f"ClaudeGuard block all {tag}", layer, ACTION_BLOCK, 1, [])
                    count += 1
                for t, blob in blobs:
                    self._add_filter(f"ClaudeGuard block {tag} {t.path}", layer, ACTION_BLOCK, 1,
                                     [self._cond_blob(COND_APP_ID, MATCH_PREFIX if t.prefix else MATCH_EQUAL, blob)])
                    count += 1
            _check(_fwp.FwpmTransactionCommit0(self.h), "FwpmTransactionCommit0")
            return count
        except BaseException:
            _fwp.FwpmTransactionAbort0(self.h)
            raise
        finally:
            self._keep.clear()

    def remove_all(self) -> int:
        _check(_fwp.FwpmTransactionBegin0(self.h, 0), "FwpmTransactionBegin0")
        try:
            ours = self.our_filters()
            for fid, _ in ours:
                _check(_fwp.FwpmFilterDeleteById0(self.h, fid), "FwpmFilterDeleteById0")
            code = _fwp.FwpmSubLayerDeleteByKey0(self.h, ctypes.byref(GUID.of(self.sublayer)))
            if code != FWP_E_SUBLAYER_NOT_FOUND:
                _check(code, "FwpmSubLayerDeleteByKey0")
            _check(_fwp.FwpmTransactionCommit0(self.h), "FwpmTransactionCommit0")
            return len(ours)
        except BaseException:
            _fwp.FwpmTransactionAbort0(self.h)
            raise
