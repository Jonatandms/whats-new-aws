"""profile-weekly: reescribe PROFILE#current a partir del feedback de la
última semana, cruzando FEEDBACK#<fecha> con DIGEST#<fecha>/META para dar
contexto (título/resumen) al LLM, y envía por Telegram un resumen semanal
con el coste de la cuenta AWS y el perfil actualizado."""
import datetime as dt
import html
import logging

import boto3
from cost_report import fetch_weekly_costs, format_cost_report
from digest_common import bedrock, config, dynamo, telegram

logger = logging.getLogger()
logger.setLevel(logging.INFO)

DAYS_BACK = 7
VOTE_LABEL = {"up": "👍", "down": "👎"}


def _today() -> dt.date:
    return dt.datetime.now(dt.timezone.utc).date()


def _last_n_dates(n: int, today: dt.date | None = None) -> list[str]:
    """Los n días *anteriores* a hoy, sin incluir hoy. El job corre a la
    misma hora que el digest diario: el digest de hoy aún no tiene votos, y
    si se incluyera hoy, la semana siguiente ya quedaría fuera del rango y
    su feedback no se usaría nunca. Así cada fecha entra exactamente una vez."""
    today = today or _today()
    return [(today - dt.timedelta(days=i)).isoformat() for i in range(1, n + 1)]


def _digest_items_by_short_id(date: str) -> dict[str, dict]:
    meta = dynamo.get_item(f"DIGEST#{date}", "META")
    if not meta:
        return {}
    return {item["hash"][:10]: item for item in meta.get("items", [])}


def _collect_feedback_lines() -> list[str]:
    lines = []
    for date in _last_n_dates(DAYS_BACK):
        feedback_items = dynamo.query_by_pk(f"FEEDBACK#{date}")
        if not feedback_items:
            continue

        digest_items = _digest_items_by_short_id(date)
        for fb in feedback_items:
            short_id = fb["sk"].split("#", 1)[1]
            digest_item = digest_items.get(short_id, {})
            vote_label = VOTE_LABEL.get(fb.get("vote"), "❓")
            title = digest_item.get("title", "(item sin metadata)")
            summary = digest_item.get("summary_es", "")
            reason = fb.get("reason") or "sin motivo"
            lines.append(f"{vote_label} {title} — {summary} — motivo del usuario: {reason}")
    return lines


def _load_profile() -> str:
    item = dynamo.get_item("PROFILE", "current")
    return item["text"] if item else config.DEFAULT_PROFILE


def _update_profile() -> tuple[str | None, int]:
    """Devuelve (perfil nuevo o None si no había feedback, nº de señales)."""
    feedback_lines = _collect_feedback_lines()
    if not feedback_lines:
        logger.info("Sin feedback en los últimos %d días, no se toca el perfil", DAYS_BACK)
        return None, 0

    new_profile, _, _ = bedrock.rewrite_profile(
        current_profile=_load_profile(),
        feedback_text="\n".join(feedback_lines),
        system_prompt_template=config.PROFILE_UPDATE_SYSTEM_PROMPT,
    )
    dynamo.put_item(
        "PROFILE",
        "current",
        {"text": new_profile, "updated_at": dt.datetime.now(dt.timezone.utc).isoformat()},
    )
    logger.info("Perfil reescrito a partir de %d señales de feedback", len(feedback_lines))
    return new_profile, len(feedback_lines)


def _cost_section() -> str | None:
    if not config.WEEKLY_COST_REPORT:
        return None
    try:
        # Cost Explorer solo tiene endpoint en us-east-1.
        ce = boto3.client("ce", region_name="us-east-1")
        this_week, prev_week = fetch_weekly_costs(ce, _today())
        return format_cost_report(this_week, prev_week)
    except Exception:
        logger.exception("No se pudo obtener el coste de Cost Explorer; se omite del resumen")
        return None


def _profile_section(new_profile: str | None, signal_count: int) -> str:
    if new_profile is None:
        return "🧠 Sin feedback esta semana: el perfil no cambia."
    return f"🧠 <b>Perfil actualizado</b> con {signal_count} señales:\n<i>{html.escape(new_profile)}</i>"


def _send_weekly_summary(sections: list[str]) -> bool:
    item = dynamo.get_item("CONFIG#telegram", "chat")
    if item is None:
        logger.warning("No hay chat_id de Telegram registrado; no se envía el resumen semanal")
        return False
    text = "📊 <b>Resumen semanal</b>\n\n" + "\n\n".join(sections)
    telegram.send_message(item["chat_id"], text)
    return True


def lambda_handler(event, context):
    new_profile, signal_count = _update_profile()

    cost = _cost_section()
    sent = False
    if cost is not None or new_profile is not None:
        sections = [s for s in (cost, _profile_section(new_profile, signal_count)) if s]
        sent = _send_weekly_summary(sections)

    return {
        "status": "updated" if new_profile is not None else "no_feedback",
        "feedback_count": signal_count,
        "summary_sent": sent,
    }
