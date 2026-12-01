"""Проверка обновлений через GitHub Releases."""
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

import guard

REPO = "nau4nayarota-oss/claude-guard"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES = f"https://github.com/{REPO}/releases"


@dataclass
class UpdateInfo:
    ok: bool
    latest: str = ""       # тег последнего релиза, например v1.3.0; пусто — релизов ещё нет
    newer: bool = False
    notes: str = ""        # описание релиза (markdown)
    url: str = RELEASES    # страница релиза
    download: str = ""     # прямая ссылка на exe
    published: str = ""
    error: str = ""


def _ver(s: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", s)[:4])


def check(current: str = guard.__version__, timeout: float = 10) -> UpdateInfo:
    req = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": f"ClaudeGuard/{current}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:  # у репозитория ещё нет ни одного релиза
            return UpdateInfo(ok=True)
        return UpdateInfo(ok=False, error=f"HTTP {e.code}")
    except (OSError, ValueError) as e:
        return UpdateInfo(ok=False, error=str(e)[:160])
    tag = str(d.get("tag_name") or "")
    exe = next((a.get("browser_download_url", "") for a in d.get("assets") or []
                if str(a.get("name", "")).lower().endswith(".exe")), "")
    return UpdateInfo(ok=True, latest=tag, newer=bool(tag) and _ver(tag) > _ver(current),
                      notes=str(d.get("body") or ""), url=str(d.get("html_url") or RELEASES), download=exe,
                      published=str(d.get("published_at") or "")[:10])
