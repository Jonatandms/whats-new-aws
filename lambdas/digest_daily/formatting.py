"""Formateo del digest para Telegram (parse_mode=HTML). Sin dependencias de
AWS para poder testearlo en local."""
import html

IMPACT_EMOJI = {"rompe_compatibilidad": "🔴", "relevante": "🟢", "menor": "⚪"}

# Telegram admite 4096 caracteres por mensaje (contados sin las etiquetas
# HTML); medimos con etiquetas incluidas, así que este margen es conservador.
MAX_MESSAGE_CHARS = 4096
MAX_SUMMARY_CHARS = 600
ITEM_SEPARATOR = "\n\n"


def format_header(
    today: str,
    shown: int,
    relevant_total: int,
    analyzed_total: int,
    cost_usd: float,
    cost_threshold_usd: float,
) -> str:
    title = f"📰 <b>AWS News Digest — {today}</b>"
    if relevant_total > shown:
        counts = f"{shown} de {relevant_total} relevantes · {analyzed_total} nuevas analizadas"
    else:
        counts = f"{shown} relevantes · {analyzed_total} nuevas analizadas"
    header = f"{title}\n<i>{counts}</i>"
    if cost_usd > cost_threshold_usd:
        header = f"⚠️ Coste LLM de hoy: ${cost_usd:.2f} (umbral ${cost_threshold_usd:.2f})\n\n{header}"
    return header


def format_item(index: int, item: dict) -> str:
    emoji = IMPACT_EMOJI.get(item["impact_level"], "⚪")
    title = html.escape(item["title"] or "(sin título)")
    meta = [html.escape(item.get("source_name") or item["source"])]
    extra_sources = int(item.get("source_count", 1)) - 1
    if extra_sources > 0:
        meta.append(f"+{extra_sources} fuente{'s' if extra_sources > 1 else ''}")
    if "score" in item:
        meta.append(f"{int(item['score'])}/10")
    source = " · ".join(meta)
    summary = item["summary_es"]
    if len(summary) > MAX_SUMMARY_CHARS:
        summary = summary[: MAX_SUMMARY_CHARS - 1].rstrip() + "…"
    summary = html.escape(summary)
    link = item.get("link")
    if link:
        heading = f'<b>{index}. <a href="{html.escape(link, quote=True)}">{title}</a></b>'
    else:
        heading = f"<b>{index}. {title}</b>"
    return f"{emoji} {heading}\n<i>{source}</i>\n{summary}"


def pack_messages(header: str, blocks: list[str], limit: int = MAX_MESSAGE_CHARS) -> list[list[int]]:
    """Reparte los bloques (en orden) en mensajes de como mucho `limit`
    caracteres. La cabecera va en el primero. Devuelve, por mensaje, los
    índices de los bloques que contiene."""
    messages: list[list[int]] = []
    current: list[int] = []
    length = len(header)
    for i, block in enumerate(blocks):
        added = len(ITEM_SEPARATOR) + len(block)
        if current and length + added > limit:
            messages.append(current)
            current, length = [], -len(ITEM_SEPARATOR)
        current.append(i)
        length += added
    if current:
        messages.append(current)
    return messages


def build_message_text(header: str | None, blocks: list[str]) -> str:
    parts = ([header] if header else []) + blocks
    return ITEM_SEPARATOR.join(parts)
