"""digest-daily: ingesta de feeds -> dedup -> filtro/resumen LLM -> entrega Telegram."""
import datetime as dt
import logging
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import boto3
import ranking
from digest_common import bedrock, config, dedup, dynamo, hashing, telegram
from feeds import fetch_entries
from formatting import build_message_text, format_header, format_item, pack_messages

logger = logging.getLogger()
logger.setLevel(logging.INFO)

FEED_FETCH_CONCURRENCY = 8


def _today() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")


def _compact_date(date_str: str) -> str:
    return date_str.replace("-", "")


def _disabled_sources() -> set[str]:
    items = dynamo.query_by_pk("CONFIG#sources")
    return {item["sk"] for item in items if item.get("enabled") is False}


def _load_profile() -> str:
    item = dynamo.get_item("PROFILE", "current")
    return item["text"] if item else config.DEFAULT_PROFILE


def _already_seen(source_slug: str, entry_hash: str) -> bool:
    return dynamo.get_item(f"SOURCE#{source_slug}", f"ENTRY#{entry_hash}") is not None


def _mark_seen(source_slug: str, entry_hash: str) -> None:
    dynamo.put_item(f"SOURCE#{source_slug}", f"ENTRY#{entry_hash}", ttl_days=config.DEDUP_TTL_DAYS)


def _get_chat_id() -> str | None:
    item = dynamo.get_item("CONFIG#telegram", "chat")
    return item["chat_id"] if item else None


def _save_digest(today: str, previous_items: list[dict], new_items: list[dict]) -> None:
    """Añade los items al DIGEST del día en vez de sobrescribirlo: si la
    Lambda se ejecuta dos veces el mismo día (reintento, invocación manual),
    los botones del primer mensaje siguen resolviendo sus items."""
    dynamo.put_item(
        f"DIGEST#{today}",
        "META",
        {"items": previous_items + new_items, "sent_at": dt.datetime.now(dt.timezone.utc).isoformat()},
    )


def _load_digest_items(today: str) -> list[dict]:
    meta = dynamo.get_item(f"DIGEST#{today}", "META")
    return list(meta.get("items", [])) if meta else []


def _publish_metrics(total_tokens: int, cost_usd: float) -> None:
    boto3.client("cloudwatch").put_metric_data(
        Namespace=config.METRIC_NAMESPACE,
        MetricData=[
            {"MetricName": "TokensConsumed", "Value": float(total_tokens), "Unit": "Count"},
            {"MetricName": "EstimatedCostUsd", "Value": cost_usd, "Unit": "None"},
        ],
    )


def _fetch_source(source):
    try:
        return source, fetch_entries(source.url, max_age_days=config.MAX_ENTRY_AGE_DAYS)
    except Exception:
        logger.exception("Fuente %s falló, se omite", source.slug)
        return source, []


def _collect_candidates(disabled: set[str]) -> list[dict]:
    sources = [s for s in config.SOURCES if s.slug not in disabled]
    with ThreadPoolExecutor(FEED_FETCH_CONCURRENCY) as pool:
        fetched = list(pool.map(_fetch_source, sources))

    candidates = []
    for source, entries in fetched:
        for entry in entries:
            h = hashing.entry_hash(entry.guid)
            if not _already_seen(source.slug, h):
                candidates.append({"source": source, "entry": entry, "hash": h})
    return candidates


def _embed(candidate):
    text = f"{candidate['entry'].title}\n{candidate['entry'].summary}"[:2000]
    try:
        return bedrock.get_embedding(text)
    except Exception:
        logger.exception("Embedding falló para %r, se reintentará mañana", candidate["entry"].title)
        return None


def _cluster(candidates: list[dict]) -> list[list[dict]]:
    with ThreadPoolExecutor(config.BEDROCK_CONCURRENCY) as pool:
        embeddings = list(pool.map(_embed, candidates))
    embedded = [(c, e) for c, e in zip(candidates, embeddings) if e is not None]
    by_id = {id(c): e for c, e in embedded}
    return dedup.cluster_by_embedding(
        [c for c, _ in embedded], lambda c: by_id[id(c)], config.DEDUP_SIMILARITY_THRESHOLD
    )


def _batches(seq: list, size: int) -> list[list]:
    return [seq[i : i + size] for i in range(0, len(seq), size)]


def _analyze_batch(clusters: list[list[dict]], profile_text: str):
    """Devuelve ([(cluster, Analysis | None)], input_tokens, output_tokens).
    Un cluster con None no se marca como visto y se reintenta mañana."""
    entries = [
        bedrock.BatchEntry(
            id=f"e{i}",
            title=cluster[0]["entry"].title,
            summary=cluster[0]["entry"].summary,
            link=cluster[0]["entry"].link,
            source_name=cluster[0]["source"].name,
        )
        for i, cluster in enumerate(clusters)
    ]
    try:
        result = bedrock.analyze_batch(entries, profile_text, config.RELEVANCE_SYSTEM_PROMPT)
    except Exception:
        logger.exception("Análisis LLM falló para un lote de %d entradas; se reintentará", len(clusters))
        return [(c, None) for c in clusters], 0, 0

    missing = [e.title for e in entries if e.id not in result.analyses]
    if missing:
        logger.warning("El modelo no devolvió análisis para %d entradas: %s", len(missing), missing)
    pairs = [(c, result.analyses.get(e.id)) for c, e in zip(clusters, entries)]
    return pairs, result.input_tokens, result.output_tokens


def _send_digest(chat_id: str, today: str, header: str, items: list[dict]) -> None:
    """Envía el digest agrupando los items en el menor número de mensajes
    posible (normalmente uno). Anota en cada item `index` y `message_id`,
    que el webhook usa para reconstruir el teclado del mensaje."""
    compact_date = _compact_date(today)
    blocks = [format_item(item["index"], item) for item in items]

    for message_num, block_indices in enumerate(pack_messages(header, blocks)):
        message_items = [items[i] for i in block_indices]
        text = build_message_text(header if message_num == 0 else None, [blocks[i] for i in block_indices])
        keyboard = telegram.build_keyboard(
            [telegram.feedback_row(compact_date, it["hash"][:10], index=it["index"]) for it in message_items]
        )
        resp = telegram.send_message(chat_id, text, reply_markup=keyboard)
        message_id = resp["result"]["message_id"]
        for it in message_items:
            it["message_id"] = message_id


def lambda_handler(event, context):
    today = _today()
    candidates = _collect_candidates(_disabled_sources())

    if not candidates:
        _publish_metrics(0, 0.0)
        return {"status": "no_new_entries"}

    profile_text = _load_profile()
    clusters = _cluster(candidates)

    with ThreadPoolExecutor(config.BEDROCK_CONCURRENCY) as pool:
        batch_results = list(
            pool.map(lambda b: _analyze_batch(b, profile_text), _batches(clusters, config.ANALYSIS_BATCH_SIZE))
        )

    total_input_tokens = sum(r[1] for r in batch_results)
    total_output_tokens = sum(r[2] for r in batch_results)
    analyzed_items = []
    processed_clusters = []

    for pairs, _, _ in batch_results:
        for cluster, analysis in pairs:
            if analysis is None:
                continue
            processed_clusters.append(cluster)
            if analysis.score < config.MIN_RELEVANCE_SCORE:
                continue
            representative = cluster[0]
            source_slugs = {member["source"].slug for member in cluster}
            analyzed_items.append(
                {
                    "hash": representative["hash"],
                    "title": representative["entry"].title,
                    "link": representative["entry"].link,
                    "source": representative["source"].slug,
                    "source_name": representative["source"].name,
                    "source_count": len(source_slugs),
                    "impact_level": analysis.impact_level,
                    "score": analysis.score,
                    "final_score": Decimal(str(ranking.final_score(analysis.score, analysis.impact_level, source_slugs))),
                    "summary_es": analysis.summary_es,
                }
            )

    analyzed_items = ranking.rank(analyzed_items)
    top_items = analyzed_items[: config.DAILY_ITEM_LIMIT]

    cost_usd = bedrock.estimate_cost_usd(total_input_tokens, total_output_tokens)
    _publish_metrics(total_input_tokens + total_output_tokens, cost_usd)

    status = {"status": "silent_no_relevant_items"}
    if top_items:
        chat_id = _get_chat_id()
        if chat_id is None:
            logger.warning("No hay chat_id de Telegram registrado todavía; se omite el envío")
            status = {"status": "no_chat_id"}
        else:
            previous_items = _load_digest_items(today)
            for index, item in enumerate(top_items, start=1):
                item["index"] = index
            # Se guarda antes de enviar: si el envío falla a medias, los
            # botones de lo que sí llegó siguen apuntando a items existentes.
            _save_digest(today, previous_items, top_items)
            header = format_header(
                today,
                shown=len(top_items),
                relevant_total=len(analyzed_items),
                analyzed_total=len(processed_clusters),
                cost_usd=cost_usd,
                cost_threshold_usd=config.COST_ALERT_THRESHOLD_USD,
            )
            _send_digest(chat_id, today, header, top_items)
            _save_digest(today, previous_items, top_items)  # ahora con message_id
            status = {
                "status": "sent",
                "item_count": len(top_items),
                "relevant_count": len(analyzed_items),
            }

    # Solo se marca como visto lo que se analizó y (si tocaba) se envió: si
    # algo de lo anterior lanza, la próxima ejecución lo reintenta.
    for cluster in processed_clusters:
        for member in cluster:
            _mark_seen(member["source"].slug, member["hash"])

    return status
