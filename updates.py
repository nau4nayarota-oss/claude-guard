"""Обновления через GitHub Releases: проверка, скачивание с проверкой SHA-256, подмена exe и перезапуск."""
import ctypes
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import guard
import installer
import netio

REPO = "nau4nayarota-oss/claude-guard"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
TAGS = f"https://api.github.com/repos/{REPO}/releases/tags/"
RELEASES = f"https://github.com/{REPO}/releases"
HOME = f"https://github.com/{REPO}"

BUILD_OFFICIAL, BUILD_UNOFFICIAL, BUILD_SOURCE, BUILD_UNKNOWN = "official", "unofficial", "source", "unknown"

# Открытый ключ подписи релизов (ECDSA P-256, X||Y). Закрытый лежит только у автора, вне репозитория:
# SHA-256 берётся с того же GitHub, что и exe, а подпись не подделать, даже получив доступ к аккаунту.
RELEASE_PUBKEY = bytes.fromhex("158e8dc4e955d2c58f26d1c5e9e0f2123ab4578cd316e974d233fa922fa8c445"
                               "cfacf71f4bc48b8e91bc83a412d67372df577a7eb85221336d74d1f6a14dcced")
SIG_SUFFIX = ".sig"  # ClaudeGuard.exe.sig — 64 байта r||s над SHA-256 exe


def verify_sig(digest: bytes, sig: bytes, pub: bytes = RELEASE_PUBKEY) -> bool:
    """Проверка ECDSA P-256 встроенной в Windows криптографией (CNG) — без сторонних библиотек."""
    if len(digest) != 32 or len(sig) != 64 or len(pub) != 64:
        return False
    bc = ctypes.WinDLL("bcrypt")
    bc.BCryptOpenAlgorithmProvider.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_wchar_p, ctypes.c_wchar_p,
                                               ctypes.c_ulong]
    bc.BCryptImportKeyPair.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p,
                                       ctypes.POINTER(ctypes.c_void_p), ctypes.c_char_p, ctypes.c_ulong, ctypes.c_ulong]
    bc.BCryptVerifySignature.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_ulong,
                                         ctypes.c_char_p, ctypes.c_ulong, ctypes.c_ulong]
    bc.BCryptDestroyKey.argtypes = [ctypes.c_void_p]
    bc.BCryptCloseAlgorithmProvider.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    for f in ("BCryptOpenAlgorithmProvider", "BCryptImportKeyPair", "BCryptVerifySignature"):
        getattr(bc, f).restype = ctypes.c_long
    alg, key = ctypes.c_void_p(), ctypes.c_void_p()
    if bc.BCryptOpenAlgorithmProvider(ctypes.byref(alg), "ECDSA_P256", None, 0):
        return False
    try:
        blob = struct.pack("<II", 0x31534345, 32) + pub  # BCRYPT_ECCKEY_BLOB: ECS1, 32 байта на координату
        if bc.BCryptImportKeyPair(alg, None, "ECCPUBLICBLOB", ctypes.byref(key), blob, len(blob), 0):
            return False
        try:
            return bc.BCryptVerifySignature(key, None, digest, 32, sig, 64, 0) == 0
        finally:
            bc.BCryptDestroyKey(key)
    finally:
        bc.BCryptCloseAlgorithmProvider(alg, 0)


def _file_sha256(path: Path) -> bytes:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.digest()


def _fetch_sig(url: str, timeout: float = 15) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": f"ClaudeGuard/{guard.__version__}"})
    with netio.urlopen(req, timeout) as r:
        return r.read(256)


@dataclass
class UpdateInfo:
    ok: bool
    latest: str = ""       # тег последнего релиза, например v1.3.0; пусто — релизов ещё нет
    newer: bool = False
    notes: str = ""        # описание релиза (markdown)
    url: str = RELEASES    # страница релиза
    download: str = ""     # прямая ссылка на exe
    sha256: str = ""       # отпечаток exe, который GitHub считает сам при загрузке ассета
    sig_url: str = ""      # подпись exe нашим ключом; без неё обновление не ставим
    size: int = 0
    published: str = ""
    error: str = ""


def _ver(s: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", s)[:4])


def _get_json(url: str, current: str, timeout: float) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": f"ClaudeGuard/{current}"})
    with netio.urlopen(req, timeout) as r:
        return json.load(r)


def _sig_url(d: dict) -> str:
    a = next((a for a in d.get("assets") or [] if str(a.get("name", "")).lower().endswith(".exe" + SIG_SUFFIX)), {})
    return str(a.get("browser_download_url") or "")


def _exe_asset(d: dict) -> tuple[dict, str]:
    """exe-ассет релиза и его SHA-256, который GitHub посчитал сам при загрузке."""
    asset = next((a for a in d.get("assets") or [] if str(a.get("name", "")).lower().endswith(".exe")), {})
    digest = str(asset.get("digest") or "")
    return asset, digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else ""


def check(current: str = guard.__version__, timeout: float = 10) -> UpdateInfo:
    try:
        d = _get_json(API, current, timeout)
    except urllib.error.HTTPError as e:
        if e.code == 404:  # у репозитория ещё нет ни одного релиза
            return UpdateInfo(ok=True)
        return UpdateInfo(ok=False, error=f"HTTP {e.code}")
    except (OSError, ValueError) as e:
        return UpdateInfo(ok=False, error=str(e)[:160])
    tag = str(d.get("tag_name") or "")
    asset, sha = _exe_asset(d)
    return UpdateInfo(ok=True, latest=tag, newer=bool(tag) and _ver(tag) > _ver(current),
                      notes=str(d.get("body") or ""), url=str(d.get("html_url") or RELEASES),
                      download=str(asset.get("browser_download_url") or ""), sha256=sha, sig_url=_sig_url(d),
                      size=int(asset.get("size") or 0), published=str(d.get("published_at") or "")[:10])


def verify_build(current: str = guard.__version__, timeout: float = 10) -> str:
    """Сверяет SHA-256 запущенного exe с релизом той же версии: перепакованную или изменённую копию
    (например, перепроданную) видно сразу, даже если номер версии в ней настоящий."""
    if not can_self_update():
        return BUILD_SOURCE
    try:
        d = _get_json(TAGS + f"v{current}", current, timeout)
    except urllib.error.HTTPError as e:
        if e.code != 404:
            return BUILD_UNKNOWN
        # релиза с такой версией нет — exe не наш; но только если сам репозиторий отвечает,
        # иначе переезд или закрытие репозитория пометит неофициальными всех
        try:
            _get_json(API, current, timeout)
        except (OSError, ValueError):
            return BUILD_UNKNOWN
        return BUILD_UNOFFICIAL
    except (OSError, ValueError):
        return BUILD_UNKNOWN
    want = _exe_asset(d)[1]
    if not want:
        return BUILD_UNKNOWN
    try:
        mine = _file_sha256(Path(sys.executable))
    except OSError:
        return BUILD_UNKNOWN
    if mine.hex() != want:
        return BUILD_UNOFFICIAL
    sig_url = _sig_url(d)
    if not sig_url:  # релизы до 1.5.0 без подписи — достаточно совпадения с GitHub
        return BUILD_OFFICIAL
    try:
        sig = _fetch_sig(sig_url, timeout)
    except (OSError, ValueError):
        return BUILD_UNKNOWN
    return BUILD_OFFICIAL if verify_sig(mine, sig) else BUILD_UNOFFICIAL


def can_self_update() -> bool:
    """Подменять себя умеет только собранный exe; из исходников обновляются через git."""
    return bool(getattr(sys, "frozen", False))


def download(info: UpdateInfo, progress: Callable[[int, int], None]) -> Path:
    """Качает exe рядом с текущим (тот же диск — подмена будет атомарной) и сверяет SHA-256 из релиза."""
    if not info.sha256:
        raise ValueError("в релизе нет SHA-256 для exe — ставить непроверенный файл не буду")
    cur = Path(sys.executable)
    tmp = cur.with_name(cur.stem + ".download")
    req = urllib.request.Request(info.download, headers={"User-Agent": f"ClaudeGuard/{guard.__version__}"})
    h = hashlib.sha256()
    done = 0
    with netio.urlopen(req, 30) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or info.size or 0)
        while chunk := r.read(256 * 1024):
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            progress(done, total)
    if h.hexdigest() != info.sha256:
        tmp.unlink(missing_ok=True)
        raise ValueError("SHA-256 скачанного файла не совпал с релизом — файл повреждён или подменён")
    try:
        ok = bool(info.sig_url) and verify_sig(h.digest(), _fetch_sig(info.sig_url))
    except (OSError, ValueError):
        ok = False
    if not ok:
        tmp.unlink(missing_ok=True)
        raise ValueError("подпись релиза не сошлась с ключом автора — обновление не ставлю")
    return tmp


def prev_exe() -> Path:
    """Прошлая версия, сохранённая при обновлении, — для отката."""
    cur = Path(sys.executable)
    return cur.with_name(f"{cur.stem}.prev.exe")


def file_version(path: Path) -> str:
    """Версия из ресурса exe (FileVersion), например 1.3.8; пусто, если не прочитать."""
    ver = ctypes.WinDLL("version")
    ver.GetFileVersionInfoSizeW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
    ver.GetFileVersionInfoW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    ver.VerQueryValueW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p),
                                   ctypes.POINTER(ctypes.c_uint)]
    size = ver.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return ""
    buf = ctypes.create_string_buffer(size)
    ptr, n = ctypes.c_void_p(), ctypes.c_uint()
    if not ver.GetFileVersionInfoW(str(path), 0, size, buf) or \
            not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(n)) or n.value < 52:
        return ""
    ms, ls = ctypes.cast(ptr.value + 8, ctypes.POINTER(ctypes.c_uint32 * 2)).contents  # VS_FIXEDFILEINFO.dwFileVersion*
    return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}"


def install_and_restart(new_exe: Path) -> None:
    """Windows не даёт перезаписать запущенный exe, но даёт переименовать: текущий уходит в .prev.exe
    (из него потом можно откатиться), новый — на его место."""
    cur = Path(sys.executable)
    prev = prev_exe()
    os.replace(cur, prev)
    try:
        os.replace(new_exe, cur)
    except OSError:
        os.replace(prev, cur)
        raise
    installer.relaunch(cur)


def rollback() -> None:
    """Откат на сохранённую прошлую версию тем же путём, что обновление: текущая станет «прошлой»,
    так что вернуться вперёд тоже можно."""
    tmp = Path(sys.executable).with_name(Path(sys.executable).stem + ".download")
    shutil.copy2(prev_exe(), tmp)
    install_and_restart(tmp)


def cleanup_old() -> None:
    if not can_self_update():
        return
    cur = Path(sys.executable)
    for p in [*cur.parent.glob(f"{cur.stem}.old-*.exe"), cur.with_name(cur.stem + ".download")]:
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass  # старый процесс ещё не до конца вышел — уберём при следующем запуске
