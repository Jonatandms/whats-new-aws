"""profile-weekly y telegram-webhook. Se cargan por ruta porque los tres
handlers se llaman handler.py y chocarían en sys.modules."""
import datetime as dt
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


profile_weekly = _load("profile_weekly_handler", "lambdas/profile_weekly/handler.py")
webhook = _load("telegram_webhook_handler", "lambdas/telegram_webhook/handler.py")


def test_last_n_dates_excludes_today():
    monday = dt.date(2026, 11, 23)
    dates = profile_weekly._last_n_dates(7, today=monday)
    assert dates[0] == "2026-11-22"
    assert dates[-1] == "2026-11-16"  # el lunes anterior sí entra
    assert "2026-11-23" not in dates


def test_consecutive_weekly_runs_cover_every_date_exactly_once():
    monday = dt.date(2026, 11, 23)
    week1 = profile_weekly._last_n_dates(7, today=monday)
    week2 = profile_weekly._last_n_dates(7, today=monday + dt.timedelta(days=7))
    assert set(week1).isdisjoint(week2)
    assert "2026-11-23" in week2  # el digest del lunes se procesa la semana siguiente


@pytest.fixture
def webhook_env(monkeypatch):
    monkeypatch.setattr(webhook.telegram, "get_credentials", lambda: {"webhook_secret": "s3cr3t"})
    return {"headers": {"x-telegram-bot-api-secret-token": "s3cr3t"}}


def test_webhook_rejects_bad_secret(webhook_env):
    event = {"headers": {"x-telegram-bot-api-secret-token": "nope"}, "body": "{}"}
    assert webhook.lambda_handler(event, None)["statusCode"] == 401


def test_webhook_returns_200_when_processing_fails(webhook_env, monkeypatch):
    def boom(_):
        raise RuntimeError("query is too old")

    monkeypatch.setattr(webhook, "_handle_callback_query", boom)
    event = {**webhook_env, "body": '{"update_id": 1, "callback_query": {"id": "q"}}'}

    assert webhook.lambda_handler(event, None)["statusCode"] == 200


class FakeWeeklyDynamo:
    def __init__(self, items):
        self.items = items
        self.puts = []

    def get_item(self, pk, sk):
        return self.items.get((pk, sk))

    def put_item(self, pk, sk, attrs=None, **kw):
        self.puts.append((pk, sk, attrs))

    def query_by_pk(self, pk, sk_prefix=None):
        return [v for (p, _), v in self.items.items() if p == pk]


@pytest.fixture
def weekly_env(monkeypatch):
    sent = []
    monkeypatch.setattr(profile_weekly, "_today", lambda: dt.date(2026, 11, 23))
    monkeypatch.setattr(profile_weekly.telegram, "send_message", lambda chat_id, text, **kw: sent.append(text))
    monkeypatch.setattr(profile_weekly, "_cost_section", lambda: "💸 coste")
    return sent


def test_weekly_sends_cost_and_updated_profile(weekly_env, monkeypatch):
    fake = FakeWeeklyDynamo({
        ("CONFIG#telegram", "chat"): {"chat_id": 1},
        ("FEEDBACK#2026-11-20", "ENTRY#abc"): {"sk": "ENTRY#abc", "vote": "down", "reason": "<demasiado básico>"},
    })
    monkeypatch.setattr(profile_weekly, "dynamo", fake)
    monkeypatch.setattr(profile_weekly.bedrock, "rewrite_profile", lambda **kw: ("Prefiere <avanzado>", 1, 1))

    result = profile_weekly.lambda_handler({}, None)

    assert result == {"status": "updated", "feedback_count": 1, "summary_sent": True}
    assert fake.puts[0][2]["text"] == "Prefiere <avanzado>"
    assert "💸 coste" in weekly_env[0]
    assert "Prefiere &lt;avanzado&gt;" in weekly_env[0]


def test_weekly_without_feedback_still_sends_costs(weekly_env, monkeypatch):
    monkeypatch.setattr(profile_weekly, "dynamo", FakeWeeklyDynamo({("CONFIG#telegram", "chat"): {"chat_id": 1}}))

    result = profile_weekly.lambda_handler({}, None)

    assert result["status"] == "no_feedback"
    assert "el perfil no cambia" in weekly_env[0]


def test_weekly_sends_nothing_without_feedback_nor_costs(weekly_env, monkeypatch):
    monkeypatch.setattr(profile_weekly, "dynamo", FakeWeeklyDynamo({("CONFIG#telegram", "chat"): {"chat_id": 1}}))
    monkeypatch.setattr(profile_weekly, "_cost_section", lambda: None)

    assert profile_weekly.lambda_handler({}, None)["summary_sent"] is False
    assert weekly_env == []
