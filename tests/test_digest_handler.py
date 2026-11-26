"""Flujo de digest-daily con DynamoDB, Bedrock, feeds y Telegram falsos."""
import pytest

import handler
from digest_common import config
from digest_common.bedrock import AnalysisResult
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

    def fake_send(chat_id, text, reply_markup=None, **kwargs):
        sent.append({"text": text, "keyboard": reply_markup})
        return {"result": {"message_id": 1000 + len(sent)}}

    def one_hot(text):
        i = int(text.split("\n")[0].split()[-1])
        return [1.0 if j == i else 0.0 for j in range(n_entries)]

    monkeypatch.setattr(handler, "dynamo", fake_dynamo)
    monkeypatch.setattr(handler, "fetch_entries", lambda url, max_age_days=None: entries)
    monkeypatch.setattr(handler, "_publish_metrics", lambda *a: None)
    monkeypatch.setattr(handler.telegram, "send_message", fake_send)
    monkeypatch.setattr(handler.bedrock, "get_embedding", one_hot)
    monkeypatch.setattr(
        handler.bedrock,
        "analyze_entry",
        lambda **kw: AnalysisResult(True, "relevante", "r", f"resumen de {kw['title']}", 100, 20),
    )
    monkeypatch.setattr(config, "SOURCES", [config.Source("src", "https://x/feed", "Fuente")])
    monkeypatch.setattr(config, "DAILY_ITEM_LIMIT", 8)
    monkeypatch.setattr(handler, "_today", lambda: "2026-11-26")
    return fake_dynamo, sent


def _seen(fake_dynamo):
    return [k for k in fake_dynamo.items if k[0] == "SOURCE#src"]


def test_sends_single_message_with_counter_and_marks_all_seen(env):
    fake_dynamo, sent = env

    result = handler.lambda_handler({}, None)

    assert result == {"status": "sent", "item_count": 8, "relevant_count": 10}
    assert len(sent) == 1
    assert "8 de 10 relevantes" in sent[0]["text"]
    assert len(sent[0]["keyboard"]["inline_keyboard"]) == 8
    meta = fake_dynamo.get_item("DIGEST#2026-11-26", "META")
    assert [it["index"] for it in meta["items"]] == list(range(1, 9))
    assert all(it["message_id"] == 1001 for it in meta["items"])
    # los 2 que no caben también se marcan (se informan en la cabecera)
    assert len(_seen(fake_dynamo)) == 10


def test_send_failure_marks_nothing_seen_but_keeps_digest_meta(env, monkeypatch):
    fake_dynamo, _ = env

    def boom(*a, **kw):
        raise RuntimeError("Telegram caído")

    monkeypatch.setattr(handler.telegram, "send_message", boom)

    with pytest.raises(RuntimeError):
        handler.lambda_handler({}, None)

    assert _seen(fake_dynamo) == []
    assert len(fake_dynamo.get_item("DIGEST#2026-11-26", "META")["items"]) == 8


def test_second_run_same_day_appends_to_digest(env):
    fake_dynamo, _ = env
    handler.lambda_handler({}, None)
    for key in _seen(fake_dynamo):
        del fake_dynamo.items[key]

    handler.lambda_handler({}, None)

    assert len(fake_dynamo.get_item("DIGEST#2026-11-26", "META")["items"]) == 16


def test_no_new_entries_does_not_touch_digest(env):
    fake_dynamo, _ = env
    handler.lambda_handler({}, None)
    before = fake_dynamo.get_item("DIGEST#2026-11-26", "META")

    assert handler.lambda_handler({}, None) == {"status": "no_new_entries"}
    assert fake_dynamo.get_item("DIGEST#2026-11-26", "META") is before
