"""Анонимный счётчик активных установок: раз в сутки уходит случайный ID установки и версия — больше ничего.
Сервер — stats-worker/ в этом же репозитории."""
import json
import urllib.request

import guard

URL = "https://claude-guard-stats.claude-guard-stats.workers.dev/ping"


def ping(install_id: str, timeout: float = 10) -> bool:
    body = json.dumps({"id": install_id, "v": guard.__version__}).encode()
    req = urllib.request.Request(URL, data=body, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": f"ClaudeGuard/{guard.__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status in (200, 204)
    except (OSError, ValueError):
        return False
