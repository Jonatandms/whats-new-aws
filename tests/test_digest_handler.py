"""Flujo de digest-daily con DynamoDB, Bedrock, feeds y Telegram falsos."""
import pytest

import handler
from digest_common import config
from digest_common.bedrock import Analysis, BatchResult
from feeds import FeedEntry


class FakeDynamo:
    def __init__(self):
        self.items = {}

    def get_item(self, pk, sk):
        return self.items.get((pk, sk))

    def put_item(self, pk, sk, attrs=None, ttl_days=None, ttl_seconds=None):
        self.items[(pk, sk)] = {"pk": pk, "sk": sk, **(attrs or {})}

    def query_by_pk(self, pk, sk_prefix=None):
        return [v for (p, _), v in self.items.items() if p == pk]


@pytest.fixture
def env(monkeypatch):
    n_entries = 10
    fake_dynamo = FakeDynamo()
    fake_dynamo.put_item("CONFIG#telegram", "chat", {"chat_id": 42})
    entries = [FeedEntry(guid=f"g{i}", title=f"Item {i}", link=f"https://x/{i}", summary="s") for i in range(n_entries)]
    sent = []

    def fake_send(chat_id, text, reply_markup=None, disable_notification=False, **kwargs):
        sent.append({"text": text, "keyboard": reply_markup, "silent": disable_notification})
        return {"result": {"message_id": 1000 + len(sent)}}

    def one_hot(text):
        i = int(text.split("\n")[0].split()[-1])
        return [1.0 if j == i else 0.0 for j in range(n_entries)]

    monkeypatch.setattr(handler, "dynamo", fake_dynamo)
    monkeypatch.setattr(handler.delivery, "dynamo", fake_dynamo)
    monkeypatch.setattr(handler, "fetch_entries", lambda url, max_age_days=None: entries)
    monkeypatch.setattr(handler, "_publish_metrics", lambda *a: None)
    monkeypatch.setattr(handler.telegram, "send_message", fake_send)
    monkeypatch.setattr(handler.telegram, "ensure_webhook_allowed_updates", lambda: False)
    monkeypatch.setattr(handler.bedrock, "get_embedding", one_hot)
    batch_calls = []

    def fake_analyze_batch(entries, profile_text, prompt):
        batch_calls.append(len(entries))
        return BatchResult(
            {e.id: Analysis(scores.get(e.title, 8), "relevante", "r", f"resumen de {e.title}") for e in entries},
            100,
            20,
        )

    scores = {}
    monkeypatch.setattr(handler.bedrock, "analyze_batch", fake_analyze_batch)
    monkeypatch.setattr(config, "SOURCES", [config.Source("src", "https://x/feed", "Fuente")])
    monkeypatch.setattr(config, "DAILY_ITEM_LIMIT", 8)
    monkeypatch.setattr(handler, "_today", lambda: "2026-11-26")
    return fake_dynamo, sent, scores, batch_calls


def _seen(fake_dynamo):
    return [k for k in fake_dynamo.items if k[0] == "SOURCE#src"]


def test_sends_single_message_with_counter_and_marks_all_seen(env):
    fake_dynamo, sent, _, _ = env

    result = handler.lambda_handler({}, None)

    assert result == {"status": "sent", "item_count": 8, "relevant_count": 10}
    # cabecera con notificación + 8 noticias silenciosas sin botones
    assert len(sent) == 9
    header = sent[0]
    assert "8 de 10 relevantes" in header["text"]
    assert header["silent"] is False
    assert header["keyboard"]["inline_keyboard"][0][0]["text"] == "Ver 2 más"
    assert header["keyboard"]["inline_keyboard"][0][0]["callback_data"] == "more|20261126"
    assert all(m["silent"] and m["keyboard"] is None for m in sent[1:])

    meta = fake_dynamo.get_item("DIGEST#2026-11-26", "META")
    assert [it["index"] for it in meta["items"]] == list(range(1, 9))
    assert [it["message_id"] for it in meta["items"]] == list(range(1002, 1010))
    # los que no caben quedan guardados para «Ver más», numerados a continuación
    assert [it["index"] for it in meta["extra_items"]] == [9, 10]
    # cada noticia queda mapeada a su mensaje para las reacciones
    assert fake_dynamo.get_item("MSG#42", "1002")["short_id"] == meta["items"][0]["hash"][:10]
    assert len(_seen(fake_dynamo)) == 10


def test_send_failure_marks_nothing_seen_but_keeps_digest_meta(env, monkeypatch):
    fake_dynamo, _, _, _ = env

    def boom(*a, **kw):
        raise RuntimeError("Telegram caído")

    monkeypatch.setattr(handler.telegram, "send_message", boom)

    with pytest.raises(RuntimeError):
        handler.lambda_handler({}, None)

    assert _seen(fake_dynamo) == []
    assert len(fake_dynamo.get_item("DIGEST#2026-11-26", "META")["items"]) == 8


def test_second_run_same_day_appends_to_digest(env):
    fake_dynamo, _, _, _ = env
    handler.lambda_handler({}, None)
    for key in _seen(fake_dynamo):
        del fake_dynamo.items[key]

    handler.lambda_handler({}, None)

    assert len(fake_dynamo.get_item("DIGEST#2026-11-26", "META")["items"]) == 16


def test_no_new_entries_does_not_touch_digest(env):
    fake_dynamo, _, _, _ = env
    handler.lambda_handler({}, None)
    before = fake_dynamo.get_item("DIGEST#2026-11-26", "META")

    assert handler.lambda_handler({}, None) == {"status": "no_new_entries"}
    assert fake_dynamo.get_item("DIGEST#2026-11-26", "META") is before


def test_analyzes_in_batches(env, monkeypatch):
    _, _, _, batch_calls = env
    monkeypatch.setattr(config, "ANALYSIS_BATCH_SIZE", 4)

    handler.lambda_handler({}, None)

    assert batch_calls == [4, 4, 2]


def test_low_scores_are_filtered_and_items_ranked_by_score(env):
    fake_dynamo, sent, scores, _ = env
    scores.update({f"Item {i}": 3 for i in range(10)})  # por debajo del umbral (6)
    scores.update({"Item 7": 9, "Item 2": 6, "Item 5": 8})

    result = handler.lambda_handler({}, None)

    assert result["item_count"] == 3
    titles = [it["title"] for it in fake_dynamo.get_item("DIGEST#2026-11-26", "META")["items"]]
    assert titles == ["Item 7", "Item 5", "Item 2"]
    assert "3 relevantes" in sent[0]["text"]
    assert sent[0]["keyboard"] is None  # sin sobrantes no hay botón «Ver más»
    # los descartados por score también se marcan como vistos
    assert len(_seen(fake_dynamo)) == 10


def test_entries_missing_from_model_output_are_retried(env, monkeypatch):
    fake_dynamo, _, _, _ = env

    def partial(entries, profile_text, prompt):
        return BatchResult({entries[0].id: Analysis(8, "relevante", "r", "ok")}, 10, 5)

    monkeypatch.setattr(handler.bedrock, "analyze_batch", partial)
    monkeypatch.setattr(config, "ANALYSIS_BATCH_SIZE", 10)

    handler.lambda_handler({}, None)

    assert len(_seen(fake_dynamo)) == 1
