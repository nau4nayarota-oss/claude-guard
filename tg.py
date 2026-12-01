"""Уведомления в Telegram через своего бота. Идут напрямую, а не через VPN: иначе о падении VPN не сообщить."""
import json
import urllib.error
import urllib.request

API = "https://api.telegram.org/bot{token}/{method}"


def _call(token: str, method: str, data: dict | None = None, timeout: float = 10):
    req = urllib.request.Request(API.format(token=token.strip(), method=method),
                                 data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.load(r)
    except urllib.error.HTTPError as e:  # Telegram объясняет ошибку в теле ответа; токен в текст не попадает
        try:
            d = json.loads(e.read().decode("utf-8", "replace"))
        except ValueError:
            raise ValueError(f"Telegram: HTTP {e.code}") from None
    if not d.get("ok"):
        raise ValueError(f"Telegram: {d.get('description') or 'ошибка'}")
    return d["result"]


def send(token: str, chat: str, text: str) -> None:
    _call(token, "sendMessage", {"chat_id": chat.strip(), "text": text, "disable_web_page_preview": True})


def find_chat(token: str) -> str:
    """ID чата из последнего сообщения боту — чтобы не искать его вручную."""
    for upd in reversed(_call(token, "getUpdates")):
        msg = upd.get("message") or upd.get("channel_post") or {}
        if "id" in (msg.get("chat") or {}):
            return str(msg["chat"]["id"])
    raise ValueError("боту ещё никто не писал — отправь ему /start и нажми снова")
