"""telegram-webhook: recibe callback_query (👍/👎/💬) y respuestas de texto
libre del usuario, vía API Gateway HTTP API (payload v2)."""
import datetime as dt
import html
import json
import logging

from digest_common import config, dynamo, telegram

logger = logging.getLogger()
logger.setLevel(logging.INFO)

CHATSTATE_TTL_SECONDS = 3600

VOTE_ACK_TEXT = {"up": "¡Gracias! 👍", "down": "Gracias, tomo nota 👎"}


def _ok(body: dict | None = None) -> dict:
    return {"statusCode": 200, "body": json.dumps(body or {"ok": True})}


def _expand_date(compact_date: str) -> str:
    return f"{compact_date[0:4]}-{compact_date[4:6]}-{compact_date[6:8]}"


def _compact_date(date: str) -> str:
    return date.replace("-", "")


def _digest_items(date: str) -> list[dict]:
    meta = dynamo.get_item(f"DIGEST#{date}", "META")
    return meta.get("items", []) if meta else []


def _find_digest_item(date: str, short_id: str) -> dict | None:
    for item in _digest_items(date):
        if item["hash"][:10] == short_id:
            return item
    return None


def _item_label(item: dict | None, fallback: str) -> str:
    if item is None:
        return fallback
    title = html.escape(item["title"])
    return f"#{int(item['index'])} {title}" if "index" in item else title


def _rebuild_and_edit_keyboard(chat_id: int, message_id: int, date: str, short_id: str) -> None:
    """Reconstruye el teclado completo del mensaje (todos sus items) con el
    feedback actual. Llamar después de guardar el feedback nuevo."""
    compact_date = _compact_date(date)
    feedback = {fb["sk"].split("#", 1)[1]: fb for fb in dynamo.query_by_pk(f"FEEDBACK#{date}")}

    message_items = [it for it in _digest_items(date) if it.get("message_id") == message_id]
    if message_items:
        rows = []
        for it in sorted(message_items, key=lambda it: int(it["index"])):
            item_short_id = it["hash"][:10]
            fb = feedback.get(item_short_id, {})
            rows.append(
                telegram.feedback_row(
                    compact_date,
                    item_short_id,
                    index=int(it["index"]),
                    vote=fb.get("vote"),
                    has_reason=bool(fb.get("reason")),
                )
            )
    else:
        # Mensajes anteriores al digest agrupado: un item por mensaje.
        fb = feedback.get(short_id, {})
        rows = [telegram.feedback_row(compact_date, short_id, vote=fb.get("vote"), has_reason=bool(fb.get("reason")))]

    keyboard = telegram.build_keyboard(rows)
    try:
        telegram.edit_message_reply_markup(chat_id, message_id, keyboard)
    except telegram.TelegramApiError as e:
        if "message is not modified" not in e.description:
            logger.exception("No se pudo actualizar el teclado del mensaje %s", message_id)
    except Exception:
        logger.exception("No se pudo actualizar el teclado del mensaje %s", message_id)


def _handle_callback_query(callback: dict) -> None:
    callback_id = callback["id"]
    data = callback.get("data", "")
    from_user_id = str(callback.get("from", {}).get("id", ""))
    message = callback.get("message", {})
    chat_id = message.get("chat", {}).get("id")
    message_id = message.get("message_id")

    if config.TELEGRAM_ALLOWED_USER_ID and from_user_id != config.TELEGRAM_ALLOWED_USER_ID:
        telegram.answer_callback_query(callback_id, text="No autorizado", show_alert=True)
        return

    try:
        action, compact_date, short_id = telegram.parse_callback_data(data)
    except ValueError:
        logger.warning("callback_data inesperado: %s", data)
        telegram.answer_callback_query(callback_id)
        return

    date = _expand_date(compact_date)
    pk, sk = f"FEEDBACK#{date}", f"ENTRY#{short_id}"
    existing = dynamo.get_item(pk, sk) or {}

    if action in ("up", "down"):
        dynamo.put_item(pk, sk, {"vote": action, "reason": existing.get("reason"), "ts": _now_iso()})
        telegram.answer_callback_query(callback_id, text=VOTE_ACK_TEXT[action])
        if chat_id is not None and message_id is not None:
            _rebuild_and_edit_keyboard(chat_id, message_id, date, short_id)
        return

    if action == "why":
        title = _item_label(_find_digest_item(date, short_id), "este item")
        if chat_id is not None:
            dynamo.put_item(
                f"CHATSTATE#{chat_id}",
                "AWAITING_REASON",
                {"date": date, "short_id": short_id, "item_message_id": message_id},
                ttl_seconds=CHATSTATE_TTL_SECONDS,
            )
            telegram.send_message(
                chat_id,
                f"✍️ Motivo para: <b>{title}</b>\nResponde a este mensaje contándome por qué.",
                reply_to_message_id=message_id,
            )
        telegram.answer_callback_query(callback_id, text="Te escribo por chat 👇")
        return

    telegram.answer_callback_query(callback_id)


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _maybe_capture_chat_id(chat_id: int) -> None:
    if dynamo.get_item("CONFIG#telegram", "chat") is None:
        dynamo.put_item("CONFIG#telegram", "chat", {"chat_id": chat_id})


def _handle_text_message(message: dict) -> None:
    from_user_id = str(message.get("from", {}).get("id", ""))
    chat_id = message["chat"]["id"]
    text = message.get("text", "")

    if config.TELEGRAM_ALLOWED_USER_ID and from_user_id != config.TELEGRAM_ALLOWED_USER_ID:
        return

    _maybe_capture_chat_id(chat_id)

    state = dynamo.get_item(f"CHATSTATE#{chat_id}", "AWAITING_REASON")
    if state is None:
        return

    date, short_id = state["date"], state["short_id"]
    pk, sk = f"FEEDBACK#{date}", f"ENTRY#{short_id}"
    existing = dynamo.get_item(pk, sk) or {}
    dynamo.put_item(pk, sk, {"vote": existing.get("vote"), "reason": text, "ts": _now_iso()})
    dynamo.delete_item(f"CHATSTATE#{chat_id}", "AWAITING_REASON")

    title = _item_label(_find_digest_item(date, short_id), "el item")
    telegram.send_message(chat_id, f"📝 Motivo guardado para: <b>{title}</b>")

    item_message_id = state.get("item_message_id")
    if item_message_id is not None:
        _rebuild_and_edit_keyboard(chat_id, int(item_message_id), date, short_id)


def lambda_handler(event, context):
    headers = event.get("headers") or {}
    secret_token = headers.get("x-telegram-bot-api-secret-token")
    expected = telegram.get_credentials().get("webhook_secret")
    if not expected or secret_token != expected:
        logger.warning("Secret token de Telegram inválido o ausente")
        return {"statusCode": 401, "body": json.dumps({"ok": False})}

    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return _ok()

    # Cualquier respuesta != 2xx hace que Telegram reintente el mismo update
    # y retenga los siguientes hasta que se acepte. Un update que falla (p.ej.
    # "query is too old" al responder un callback antiguo) bloquearía el bot,
    # así que se registra el error y se confirma igualmente.
    try:
        if "callback_query" in body:
            _handle_callback_query(body["callback_query"])
        elif "message" in body and "text" in body["message"]:
            _handle_text_message(body["message"])
    except Exception:
        logger.exception("Error procesando el update %s; se confirma para no bloquear la cola", body.get("update_id"))

    return _ok()
