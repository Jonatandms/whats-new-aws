"""Formateo del digest para Telegram (parse_mode=HTML). Sin dependencias de
AWS para poder testearlo en local.

Formato: una cabecera (único mensaje que notifica) y un mensaje silencioso
por noticia, sin botones; el feedback se da con reacciones nativas de
Telegram (👍/👎) y respondiendo al mensaje para el motivo."""
import html

IMPACT_EMOJI = {"rompe_compatibilidad": "🔴", "relevante": "🟢", "menor": "⚪"}

MAX_SUMMARY_CHARS = 600
FEEDBACK_HINT = "Reacciona 👍/👎 a cada noticia · respóndela para decirme por qué"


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
    header = f"{title}\n{counts}\n<i>{FEEDBACK_HINT}</i>"
    if cost_usd > cost_threshold_usd:
        header = f"⚠️ Coste LLM de hoy: ${cost_usd:.2f} (umbral ${cost_threshold_usd:.2f})\n\n{header}"
    return header


def more_button_label(count: int) -> str:
    return f"Ver {count} más"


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
