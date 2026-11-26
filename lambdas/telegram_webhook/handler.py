"""telegram-webhook: recibe el feedback del usuario vía API Gateway HTTP API
(payload v2):

- message_reaction: 👍/👎 (y afines) sobre el mensaje de una noticia → voto.
  Quitar la reacción borra el voto.
- Respuesta (reply) a una noticia: si es solo 👍/👎 → voto; si no → motivo.
  Se confirma reaccionando al mensaje del usuario, sin mandar otro mensaje.
- callback_query «Ver N más» de la cabecera → envía los relevantes que no
  cupieron en el digest.
- callback_query de botones 👍/👎/💬 y flujo de motivo por CHATSTATE: solo
  para digests enviados con el formato anterior (legacy).
"""
import datetime as dt
import html
import json
import logging

from digest_common import config, delivery, dynamo, telegram

logger = logging.getLogger()
logger.setLevel(logging.INFO)

CHATSTATE_TTL_SECONDS = 3600

VOTE_ACK_TEXT = {"up": "¡Gracias! 👍", "down": "Gracias, tomo nota 👎"}

# Reacciones que cuentan como voto. El resto (🤔, 👀...) se ignoran.
POSITIVE_REACTIONS = {"👍", "❤", "❤️", "🔥", "👏", "🎉", "🤩", "💯", "⚡", "🏆", "😍", "🙏", "👌", "❤‍🔥"}
NEGATIVE_REACTIONS = {"👎", "💩", "🤮", "😴", "🥱", "💔", "🤡", "😐"}
REASON_ACK_REACTION = "✍"
VOTE_ACK_REACTION = "👌"


def _ok(body: dict | None = None) -> dict:
    return {"statusCode": 200, "body": json.dumps(body or {"ok": True})}


def _expand_date(compact_date: str) -> str:
    return f"{compact_date[0:4]}-{compact_date[4:6]}-{compact_date[6:8]}"


def _compact_date(date: str) -> str:
    return date.replace("-", "")


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _is_allowed(user_id) -> bool:
    return not config.TELEGRAM_ALLOWED_USER_ID or str(user_id) == config.TELEGRAM_ALLOWED_USER_ID


_UNSET = object()


def _save_feedback(date: str, short_id: str, vote=_UNSET, reason=_UNSET) -> None:
    """Actualiza voto y/o motivo conservando el otro campo. Si ambos quedan
    vacíos (p.ej. se quita la reacción y no había motivo) se borra la fila,
    para no mandar señales vacías al perfil semanal."""
    pk, sk = f"FEEDBACK#{date}", f"ENTRY#{short_id}"
    existing = dynamo.get_item(pk, sk) or {}
    new_vote = existing.get("vote") if vote is _UNSET else vote
    new_reason = existing.get("reason") if reason is _UNSET else reason
    if new_vote is None and not new_reason:
        if existing:
            dynamo.delete_item(pk, sk)
        return
    dynamo.put_item(pk, sk, {"vote": new_vote, "reason": new_reason, "ts": _now_iso()})


def _vote_from_emoji(emoji: str) -> str | None:
    if emoji in POSITIVE_REACTIONS:
        return "up"
    if emoji in NEGATIVE_REACTIONS:
        return "down"
    return None


def _ack(chat_id, message_id, emoji: str) -> None:
    try:
        telegram.set_message_reaction(chat_id, message_id, emoji)
    except Exception:
        logger.exception("No se pudo reaccionar al mensaje %s", message_id)


# ---------------------------------------------------------------------------
# Reacciones
# ---------------------------------------------------------------------------


def _handle_reaction(update: dict) -> None:
    if not _is_allowed(update.get("user", {}).get("id", "")):
        return
    chat_id = update["chat"]["id"]
    ref = delivery.lookup_message(chat_id, update["message_id"])
    if ref is None:
        return  # reacción a un mensaje que no es una noticia

    new_emojis = [r.get("emoji") for r in update.get("new_reaction", []) if r.get("type") == "emoji"]
    if not new_emojis:
        _save_feedback(ref["date"], ref["short_id"], vote=None)
        return
    votes = [v for v in (_vote_from_emoji(e) for e in new_emojis) if v]
    if votes:
        _save_feedback(ref["date"], ref["short_id"], vote=votes[-1])


# ---------------------------------------------------------------------------
# «Ver N más»
# ---------------------------------------------------------------------------


def _handle_more(callback_id: str, compact_date: str, chat_id, message_id) -> None:
    date = _expand_date(compact_date)
    meta = dynamo.get_item(f"DIGEST#{date}", "META") or {}
    extras = list(meta.get("extra_items", []))
    if not extras or chat_id is None:
        telegram.answer_callback_query(callback_id, text="No quedan más noticias de ese día")
        return

    telegram.answer_callback_query(callback_id, text=f"Enviando {len(extras)} más…")
    items = list(meta.get("items", []))

    def save(extra_items):
        dynamo.put_item(
            f"DIGEST#{date}",
            "META",
            {**{k: v for k, v in meta.items() if k not in ("pk", "sk")}, "items": items + extras, "extra_items": extra_items},
        )

    # Se vacían antes de enviar para que un doble toque no las duplique.
    save([])
    try:
        telegram.edit_message_reply_markup(chat_id, message_id, {"inline_keyboard": []})
    except Exception:
        logger.exception("No se pudo quitar el botón «Ver más» del mensaje %s", message_id)
    delivery.send_items(chat_id, date, extras)
    save([])  # ahora con message_id


# ---------------------------------------------------------------------------
# Legacy: botones 👍/👎/💬 de digests con el formato anterior
# ---------------------------------------------------------------------------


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


def _handle_legacy_feedback_button(callback_id: str, data: str, chat_id, message_id) -> None:
    try:
        action, compact_date, short_id = telegram.parse_callback_data(data)
    except ValueError:
        logger.warning("callback_data inesperado: %s", data)
        telegram.answer_callback_query(callback_id)
        return

    date = _expand_date(compact_date)

    if action in ("up", "down"):
        _save_feedback(date, short_id, vote=action)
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


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


def _handle_callback_query(callback: dict) -> None:
    callback_id = callback["id"]
    data = callback.get("data", "")
    message = callback.get("message", {})
    chat_id = message.get("chat", {}).get("id")
    message_id = message.get("message_id")

    if not _is_allowed(callback.get("from", {}).get("id", "")):
        telegram.answer_callback_query(callback_id, text="No autorizado", show_alert=True)
        return

    more_date = telegram.parse_more_callback_data(data)
    if more_date:
        _handle_more(callback_id, more_date, chat_id, message_id)
    else:
        _handle_legacy_feedback_button(callback_id, data, chat_id, message_id)


def _maybe_capture_chat_id(chat_id: int) -> None:
    if dynamo.get_item("CONFIG#telegram", "chat") is None:
        dynamo.put_item("CONFIG#telegram", "chat", {"chat_id": chat_id})


def _handle_text_message(message: dict) -> None:
    chat_id = message["chat"]["id"]
    text = message.get("text", "")

    if not _is_allowed(message.get("from", {}).get("id", "")):
        return

    _maybe_capture_chat_id(chat_id)

    reply_to = message.get("reply_to_message")
    if reply_to:
        ref = delivery.lookup_message(chat_id, reply_to["message_id"])
        if ref is not None:
            vote = _vote_from_emoji(text.strip())
            if vote:
                _save_feedback(ref["date"], ref["short_id"], vote=vote)
                _ack(chat_id, message["message_id"], VOTE_ACK_REACTION)
            else:
                _save_feedback(ref["date"], ref["short_id"], reason=text)
                _ack(chat_id, message["message_id"], REASON_ACK_REACTION)
            return

    # Legacy: motivo pedido con el botón 💬 del formato anterior.
    state = dynamo.get_item(f"CHATSTATE#{chat_id}", "AWAITING_REASON")
    if state is None:
        return

    date, short_id = state["date"], state["short_id"]
    _save_feedback(date, short_id, reason=text)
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
        if "message_reaction" in body:
            _handle_reaction(body["message_reaction"])
        elif "callback_query" in body:
            _handle_callback_query(body["callback_query"])
        elif "message" in body and "text" in body["message"]:
            _handle_text_message(body["message"])
    except Exception:
        logger.exception("Error procesando el update %s; se confirma para no bloquear la cola", body.get("update_id"))

    return _ok()
