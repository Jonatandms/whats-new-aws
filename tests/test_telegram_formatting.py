import pytest
from digest_common.telegram import (
    MAX_CALLBACK_DATA_BYTES,
    build_keyboard,
    feedback_row,
    make_callback_data,
    parse_callback_data,
)


def test_make_callback_data_roundtrip():
    data = make_callback_data("up", "20260720", "a1b2c3d4e5")
    assert parse_callback_data(data) == ("up", "20260720", "a1b2c3d4e5")


def test_make_callback_data_fits_telegram_limit():
    data = make_callback_data("why", "20260720", "a1b2c3d4e5")
    assert len(data.encode("utf-8")) <= MAX_CALLBACK_DATA_BYTES


def test_parse_callback_data_rejects_bad_format():
    with pytest.raises(ValueError):
        parse_callback_data("not-a-valid-payload")


def test_parse_callback_data_rejects_wrong_prefix():
    with pytest.raises(ValueError):
        parse_callback_data("xx|up|20260720|a1b2c3d4e5")


def test_feedback_row_without_index():
    row = feedback_row("20260720", "a1b2c3d4e5")
    assert [b["text"] for b in row] == ["👍", "👎", "💬"]
    assert [parse_callback_data(b["callback_data"])[0] for b in row] == ["up", "down", "why"]


def test_feedback_row_with_index_and_state():
    row = feedback_row("20260720", "a1b2c3d4e5", index=3, vote="down", has_reason=True)
    assert [b["text"] for b in row] == ["3 👍", "3 ✅👎", "3 💬✓"]


def test_feedback_row_rejects_oversized_callback_data():
    with pytest.raises(ValueError):
        feedback_row("20260720", "a" * 60)


def test_build_keyboard_one_row_per_item():
    keyboard = build_keyboard([feedback_row("20260720", f"id{i}", index=i) for i in (1, 2)])
    assert len(keyboard["inline_keyboard"]) == 2
    assert keyboard["inline_keyboard"][1][0]["text"] == "2 👍"


# --- cliente: rate limit y webhook ------------------------------------------

from digest_common import telegram as tg  # noqa: E402


class _Resp:
    def __init__(self, data):
        self._data = data
        self.text = str(data)
        self.status_code = 200

    def json(self):
        return self._data


def test_call_retries_after_429(monkeypatch):
    responses = iter([
        {"ok": False, "error_code": 429, "description": "Too Many Requests", "parameters": {"retry_after": 1}},
        {"ok": True, "result": {"message_id": 1}},
    ])
    sleeps = []
    monkeypatch.setattr(tg.requests, "post", lambda *a, **kw: _Resp(next(responses)))
    monkeypatch.setattr(tg.time, "sleep", sleeps.append)

    assert tg._call("sendMessage", {}, bot_token="t")["result"]["message_id"] == 1
    assert sleeps == [1.0]


def test_call_raises_other_errors_without_retry(monkeypatch):
    monkeypatch.setattr(tg.requests, "post", lambda *a, **kw: _Resp({"ok": False, "error_code": 400, "description": "bad"}))
    with pytest.raises(tg.TelegramApiError):
        tg._call("sendMessage", {}, bot_token="t")


def test_ensure_webhook_reregisters_when_reactions_missing(monkeypatch):
    calls = []

    def fake_call(method, payload, bot_token=None):
        calls.append((method, payload))
        if method == "getWebhookInfo":
            return {"result": {"url": "https://x/hook", "allowed_updates": ["message", "callback_query"]}}
        return {"result": True}

    monkeypatch.setattr(tg, "_call", fake_call)
    monkeypatch.setattr(tg, "get_credentials", lambda: {"webhook_secret": "s"})

    assert tg.ensure_webhook_allowed_updates() is True
    assert calls[1] == (
        "setWebhook",
        {"url": "https://x/hook", "secret_token": "s", "allowed_updates": tg.ALLOWED_UPDATES},
    )


def test_ensure_webhook_noop_when_already_configured(monkeypatch):
    monkeypatch.setattr(
        tg, "_call", lambda m, p, bot_token=None: {"result": {"url": "https://x", "allowed_updates": tg.ALLOWED_UPDATES}}
    )
    assert tg.ensure_webhook_allowed_updates() is False


def test_more_callback_data_roundtrip():
    assert tg.parse_more_callback_data(tg.make_more_callback_data("20261126")) == "20261126"
    assert tg.parse_more_callback_data("fb|up|20261126|abc") is None
