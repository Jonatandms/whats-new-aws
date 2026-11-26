"""Envío de las noticias del digest (un mensaje silencioso por noticia) y
mapa message_id → noticia, que el webhook usa para saber a qué noticia
corresponde una reacción 👍/👎 o una respuesta con el motivo."""
from typing import Optional

from . import dynamo, telegram
from .formatting import format_item

# El perfil semanal solo usa el feedback de los últimos 7 días; pasado eso
# reaccionar a una noticia ya no tiene efecto.
MESSAGE_MAP_TTL_DAYS = 14


def register_message(chat_id, message_id: int, date: str, short_id: str) -> None:
    dynamo.put_item(
        f"MSG#{chat_id}",
        str(message_id),
        {"date": date, "short_id": short_id},
        ttl_days=MESSAGE_MAP_TTL_DAYS,
    )


def lookup_message(chat_id, message_id: int) -> Optional[dict]:
    """{"date", "short_id"} de la noticia enviada en ese mensaje, o None."""
    return dynamo.get_item(f"MSG#{chat_id}", str(message_id))


def send_items(chat_id, date: str, items: list[dict]) -> None:
    """Envía cada item en su propio mensaje sin notificación (solo la
    cabecera notifica) y anota su `message_id` en el item."""
    for item in items:
        resp = telegram.send_message(chat_id, format_item(int(item["index"]), item), disable_notification=True)
        message_id = resp["result"]["message_id"]
        item["message_id"] = message_id
        register_message(chat_id, message_id, date, item["hash"][:10])
