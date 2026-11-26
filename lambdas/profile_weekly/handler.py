"""profile-weekly: reescribe PROFILE#current a partir del feedback de la
última semana, cruzando FEEDBACK#<fecha> con DIGEST#<fecha>/META para dar
contexto (título/resumen) al LLM."""
import datetime as dt
import logging

from digest_common import bedrock, config, dynamo

logger = logging.getLogger()
logger.setLevel(logging.INFO)

DAYS_BACK = 7
VOTE_LABEL = {"up": "👍", "down": "👎"}


def _last_n_dates(n: int, today: dt.date | None = None) -> list[str]:
    """Los n días *anteriores* a hoy, sin incluir hoy. El job corre a la
    misma hora que el digest diario: el digest de hoy aún no tiene votos, y
    si se incluyera hoy, la semana siguiente ya quedaría fuera del rango y
    su feedback no se usaría nunca. Así cada fecha entra exactamente una vez."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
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


def lambda_handler(event, context):
    feedback_lines = _collect_feedback_lines()
    if not feedback_lines:
        logger.info("Sin feedback en los últimos %d días, no se toca el perfil", DAYS_BACK)
        return {"status": "no_feedback"}

    current_profile = _load_profile()
    new_profile, input_tokens, output_tokens = bedrock.rewrite_profile(
        current_profile=current_profile,
        feedback_text="\n".join(feedback_lines),
        system_prompt_template=config.PROFILE_UPDATE_SYSTEM_PROMPT,
    )

    dynamo.put_item(
        "PROFILE",
        "current",
        {"text": new_profile, "updated_at": dt.datetime.now(dt.timezone.utc).isoformat()},
    )

    logger.info("Perfil reescrito a partir de %d señales de feedback", len(feedback_lines))
    return {"status": "updated", "feedback_count": len(feedback_lines)}
