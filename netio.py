"""Сетевые запросы самой программы — только с адреса VPN. Без VPN в сеть не выходим вовсе,
чтобы проверка обновлений, сборки или счётчик не засветили реальный IP."""
import functools
import http.client
import urllib.request

import guard

_src: str | None = None


class NoVpn(OSError):
    pass


def set_source(ip: str | None) -> None:
    global _src
    _src = ip


class _ViaVpn(urllib.request.HTTPSHandler):
    """HTTPS с привязкой исходного адреса к TUN: Windows отправит такие пакеты только через VPN."""

    def __init__(self, src: str):
        super().__init__()
        self.src = src

    def https_open(self, req):
        return self.do_open(functools.partial(http.client.HTTPSConnection, source_address=(self.src, 0)), req,
                            context=self._context)


def urlopen(req: urllib.request.Request | str, timeout: float):
    src = _src
    if not src:
        raise NoVpn("нет VPN — в сеть не выхожу, чтобы не засветить реальный IP")
    return urllib.request.build_opener(_ViaVpn(src)).open(req, timeout=timeout)


def claude_view(timeout: float = 10) -> dict[str, str]:
    """Что видит claude.ai: служебный ответ Cloudflare /cdn-cgi/trace — IP и страна, с которых пришёл запрос.
    Идёт тем же путём, что трафик Claude: если VPN-клиент пускает claude.ai напрямую, здесь будет реальная страна."""
    req = urllib.request.Request("https://claude.ai/cdn-cgi/trace",
                                 headers={"User-Agent": f"ClaudeGuard/{guard.__version__}"})
    with urlopen(req, timeout) as r:
        body = r.read(4096).decode("utf-8", "replace")
    kv = dict(line.split("=", 1) for line in body.splitlines() if "=" in line)
    return {"ip": kv.get("ip", ""), "loc": kv.get("loc", ""), "colo": kv.get("colo", "")}
