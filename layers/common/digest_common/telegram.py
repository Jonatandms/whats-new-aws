"""Cliente mínimo del Bot API de Telegram y helpers de teclado inline."""
import json
import time
from typing import Any, Optional

import boto3
import requests

from . import config

_ssm = None
_credentials_cache: Optional[dict[str, str]] = None

API_BASE = "https://api.telegram.org/bot{token}/{method}"
MAX_MESSAGE_LENGTH = 4096
MAX_CALLBACK_DATA_BYTES = 64


def get_credentials() -> dict[str, str]:
    """Devuelve {"bot_token": ..., "webhook_secret": ...} desde un parámetro
    SecureString de Parameter Store, cacheado durante la vida del contenedor
    Lambda. CloudFormation no puede crear parámetros SecureString, así que el
    parámetro se crea manualmente (ver README) — CDK solo concede permisos IAM
    sobre su nombre."""
    global _ssm, _credentials_cache
    if _credentials_cache is not None:
        return _credentials_cache

    if _ssm is None:
        _ssm = boto3.client("ssm")

    resp = _ssm.get_parameter(Name=config.TELEGRAM_PARAM_NAME, WithDecryption=True)
    _credentials_cache = json.loads(resp["Parameter"]["Value"])
    return _credentials_cache


class TelegramApiError(RuntimeError):
    def __init__(self, description: str, error_code: int):
        super().__init__(f"Telegram API error {error_code}: {description}")
        self.description = description
        self.error_code = error_code


MAX_RETRIES_ON_429 = 3
MAX_RETRY_AFTER_SECONDS = 5

# Updates que el webhook necesita recibir. message_reaction NO llega por
# defecto: hay que pedirlo explícitamente en setWebhook.
ALLOWED_UPDATES = ["message", "callback_query", "message_reaction"]


def _call(method: str, payload: dict[str, Any], bot_token: Optional[str] = None) -> dict[str, Any]:
    token = bot_token or get_credentials()["bot_token"]
    url = API_BASE.format(token=token, method=method)
    for attempt in range(MAX_RETRIES_ON_429 + 1):
        resp = requests.post(url, json=payload, timeout=10)
        data = resp.json()
        if data.get("ok", False):
            return data
        # Enviar ~10-20 mensajes seguidos al mismo chat puede disparar el
        # rate limit de Telegram, que indica cuánto esperar.
        retry_after = (data.get("parameters") or {}).get("retry_after")
        if data.get("error_code") == 429 and retry_after and attempt < MAX_RETRIES_ON_429:
            time.sleep(min(float(retry_after), MAX_RETRY_AFTER_SECONDS))
            continue
        break
    raise TelegramApiError(data.get("description", resp.text), data.get("error_code", resp.status_code))


def feedback_row(
    compact_date: str,
    item_short_id: str,
    index: Optional[int] = None,
    vote: Optional[str] = None,
    has_reason: bool = False,
) -> list[dict]:
    """Fila de botones 👍/👎/💬 para un item del digest.

    `index` es el número del item dentro del mensaje (el digest agrupa varios
    items en un único mensaje, así que cada fila lleva su número). `vote` y
    `has_reason` reflejan el feedback ya dado, para que al editar el teclado
    el usuario vea qué pulsó si vuelve al mensaje más tarde."""
    prefix = f"{index} " if index is not None else ""
    up_label = f"{prefix}✅👍" if vote == "up" else f"{prefix}👍"
    down_label = f"{prefix}✅👎" if vote == "down" else f"{prefix}👎"
    why_label = f"{prefix}💬✓" if has_reason else f"{prefix}💬"
    buttons = [
        (up_label, make_callback_data("up", compact_date, item_short_id)),
        (down_label, make_callback_data("down", compact_date, item_short_id)),
        (why_label, make_callback_data("why", compact_date, item_short_id)),
    ]
    for _, data in buttons:
        if len(data.encode("utf-8")) > MAX_CALLBACK_DATA_BYTES:
            raise ValueError(f"callback_data supera {MAX_CALLBACK_DATA_BYTES} bytes: {data!r}")
    return [{"text": text, "callback_data": data} for text, data in buttons]


def build_keyboard(rows: list[list[dict]]) -> dict:
    return {"inline_keyboard": rows}


def send_message(
    chat_id: str,
    text: str,
    reply_markup: Optional[dict] = None,
    bot_token: Optional[str] = None,
    reply_to_message_id: Optional[int] = None,
    disable_notification: bool = False,
) -> dict:
    payload: dict[str, Any] = {
        "disable_notification": disable_notification,
        "chat_id": chat_id,
        "text": text[:MAX_MESSAGE_LENGTH],
        "parse_mode": "HTML",
        # Con varios enlaces por mensaje, la preview de Telegram solo
        # mostraría el primero y ocuparía media pantalla.
        "link_preview_options": {"is_disabled": True},
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    if reply_to_message_id is not None:
        payload["reply_to_message_id"] = reply_to_message_id
    return _call("sendMessage", payload, bot_token=bot_token)


def edit_message_reply_markup(
    chat_id: str, message_id: int, reply_markup: dict, bot_token: Optional[str] = None
) -> dict:
    payload = {"chat_id": chat_id, "message_id": message_id, "reply_markup": reply_markup}
    return _call("editMessageReplyMarkup", payload, bot_token=bot_token)


def answer_callback_query(callback_query_id: str, text: Optional[str] = None, show_alert: bool = False, bot_token: Optional[str] = None) -> dict:
    payload: dict[str, Any] = {"callback_query_id": callback_query_id, "show_alert": show_alert}
    if text is not None:
        payload["text"] = text
    return _call("answerCallbackQuery", payload, bot_token=bot_token)


def set_message_reaction(chat_id: str, message_id: int, emoji: str, bot_token: Optional[str] = None) -> dict:
    """Reacciona a un mensaje (p.ej. ✍ al motivo del usuario como acuse de
    recibo, sin mandar otro mensaje). `emoji` debe ser una reacción permitida."""
    payload = {"chat_id": chat_id, "message_id": message_id, "reaction": [{"type": "emoji", "emoji": emoji}]}
    return _call("setMessageReaction", payload, bot_token=bot_token)


def ensure_webhook_allowed_updates() -> bool:
    """Si el webhook registrado no pide todos los ALLOWED_UPDATES (p.ej. se
    registró antes de usar reacciones), lo vuelve a registrar con la misma
    URL y secret. Devuelve True si tuvo que cambiarlo."""
    info = _call("getWebhookInfo", {})["result"]
    url = info.get("url")
    current = set(info.get("allowed_updates") or [])
    if not url or set(ALLOWED_UPDATES) <= current:
        return False
    _call(
        "setWebhook",
        {
            "url": url,
            "secret_token": get_credentials()["webhook_secret"],
            "allowed_updates": ALLOWED_UPDATES,
        },
    )
    return True


def make_more_callback_data(compact_date: str) -> str:
    return f"more|{compact_date}"


def parse_more_callback_data(data: str) -> Optional[str]:
    """Devuelve la fecha compacta si `data` es un botón «Ver más», si no None."""
    parts = data.split("|")
    if len(parts) == 2 and parts[0] == "more" and len(parts[1]) == 8 and parts[1].isdigit():
        return parts[1]
    return None


def make_callback_data(action: str, compact_date: str, item_short_id: str) -> str:
    """Formato: fb|<up|down|why>|<YYYYMMDD>|<shortid>. Mantenerlo corto para
    respetar el límite de 64 bytes de callback_data de Telegram."""
    return f"fb|{action}|{compact_date}|{item_short_id}"


def parse_callback_data(data: str) -> tuple[str, str, str]:
    """Inverso de make_callback_data. Devuelve (action, compact_date, item_short_id)."""
    parts = data.split("|")
    if len(parts) != 4 or parts[0] != "fb":
        raise ValueError(f"callback_data con formato inesperado: {data!r}")
    _, action, compact_date, item_short_id = parts
    return action, compact_date, item_short_id
