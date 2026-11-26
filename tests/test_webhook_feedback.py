"""Feedback por reacciones, respuestas y botón «Ver más» en telegram-webhook."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("webhook_feedback_handler", ROOT / "lambdas/telegram_webhook/handler.py")
webhook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(webhook)

CHAT = 42
USER = 7


class FakeDynamo:
    def __init__(self):
        self.items = {}

    def get_item(self, pk, sk):
        return self.items.get((pk, sk))

    def put_item(self, pk, sk, attrs=None, **kw):
        self.items[(pk, sk)] = {"pk": pk, "sk": sk, **(attrs or {})}

    def delete_item(self, pk, sk):
        self.items.pop((pk, sk), None)

    def query_by_pk(self, pk, sk_prefix=None):
        return [v for (p, _), v in self.items.items() if p == pk]


@pytest.fixture
def env(monkeypatch):
    fake = FakeDynamo()
    fake.put_item("CONFIG#telegram", "chat", {"chat_id": CHAT})
    fake.put_item(f"MSG#{CHAT}", "500", {"date": "2026-11-26", "short_id": "abcdef1234"})
    calls = {"sent": [], "reactions": [], "answers": [], "edits": []}
    next_id = iter(range(900, 1000))

    def fake_send(chat_id, text, disable_notification=False, **kw):
        calls["sent"].append({"text": text, "silent": disable_notification})
        return {"result": {"message_id": next(next_id)}}

    monkeypatch.setattr(webhook, "dynamo", fake)
    monkeypatch.setattr(webhook.delivery, "dynamo", fake)
    monkeypatch.setattr(webhook.config, "TELEGRAM_ALLOWED_USER_ID", str(USER))
    monkeypatch.setattr(webhook.telegram, "send_message", fake_send)
    monkeypatch.setattr(webhook.telegram, "set_message_reaction", lambda c, m, e: calls["reactions"].append((m, e)))
    monkeypatch.setattr(webhook.telegram, "answer_callback_query", lambda cid, text=None, **kw: calls["answers"].append(text))
    monkeypatch.setattr(webhook.telegram, "edit_message_reply_markup", lambda c, m, kb: calls["edits"].append((m, kb)))
    return fake, calls


def _feedback(fake):
    return fake.get_item("FEEDBACK#2026-11-26", "ENTRY#abcdef1234")


def _reaction(emojis, message_id=500, user=USER):
    return {
        "chat": {"id": CHAT},
        "message_id": message_id,
        "user": {"id": user},
        "new_reaction": [{"type": "emoji", "emoji": e} for e in emojis],
    }


def test_thumbs_up_reaction_records_vote(env):
    fake, _ = env
    webhook._handle_reaction(_reaction(["👍"]))
    assert _feedback(fake)["vote"] == "up"


def test_other_negative_reaction_counts_as_down(env):
    fake, _ = env
    webhook._handle_reaction(_reaction(["💩"]))
    assert _feedback(fake)["vote"] == "down"


def test_removing_reaction_deletes_vote_but_keeps_reason(env):
    fake, _ = env
    webhook._handle_reaction(_reaction(["👍"]))
    webhook._handle_reaction(_reaction([]))
    assert _feedback(fake) is None  # sin voto ni motivo: no queda señal vacía

    fake.put_item("FEEDBACK#2026-11-26", "ENTRY#abcdef1234", {"vote": "up", "reason": "útil"})
    webhook._handle_reaction(_reaction([]))
    assert _feedback(fake)["vote"] is None
    assert _feedback(fake)["reason"] == "útil"


def test_neutral_reaction_is_ignored(env):
    fake, _ = env
    webhook._handle_reaction(_reaction(["🤔"]))
    assert _feedback(fake) is None


def test_reaction_to_non_news_message_or_other_user_is_ignored(env):
    fake, _ = env
    webhook._handle_reaction(_reaction(["👍"], message_id=999))
    webhook._handle_reaction(_reaction(["👍"], user=666))
    assert _feedback(fake) is None


def _reply(text, reply_to=500):
    return {"message_id": 777, "chat": {"id": CHAT}, "from": {"id": USER}, "text": text, "reply_to_message": {"message_id": reply_to}}


def test_reply_with_text_saves_reason_and_acks_with_reaction(env):
    fake, calls = env
    webhook._handle_reaction(_reaction(["👎"]))
    webhook._handle_text_message(_reply("demasiado básico"))
    assert _feedback(fake) == {**_feedback(fake), "vote": "down", "reason": "demasiado básico"}
    assert calls["reactions"] == [(777, "✍")]
    assert calls["sent"] == []  # sin mensajes extra


def test_reply_with_only_emoji_is_a_vote(env):
    fake, calls = env
    webhook._handle_text_message(_reply(" 👍 "))
    assert _feedback(fake)["vote"] == "up"
    assert _feedback(fake)["reason"] is None
    assert calls["reactions"] == [(777, "👌")]


def test_more_button_sends_extras_silently_and_removes_button(env):
    fake, calls = env
    fake.put_item(
        "DIGEST#2026-11-26",
        "META",
        {
            "items": [{"hash": "a" * 64, "index": 1, "message_id": 500}],
            "extra_items": [
                {"hash": f"{i}" * 64, "index": i, "title": f"Extra {i}", "link": "", "source": "s",
                 "impact_level": "relevante", "summary_es": "r"}
                for i in (2, 3)
            ],
        },
    )
    callback = {"id": "q", "data": "more|20261126", "from": {"id": USER}, "message": {"chat": {"id": CHAT}, "message_id": 499}}

    webhook._handle_callback_query(callback)

    assert len(calls["sent"]) == 2 and all(m["silent"] for m in calls["sent"])
    assert "2. " in calls["sent"][0]["text"]
    assert calls["edits"] == [(499, {"inline_keyboard": []})]
    meta = fake.get_item("DIGEST#2026-11-26", "META")
    assert meta["extra_items"] == []
    assert [it["index"] for it in meta["items"]] == [1, 2, 3]
    assert fake.get_item(f"MSG#{CHAT}", "900")["short_id"] == "2222222222"

    calls["sent"].clear()
    webhook._handle_callback_query(callback)  # segundo toque
    assert calls["sent"] == []
    assert calls["answers"][-1] == "No quedan más noticias de ese día"
