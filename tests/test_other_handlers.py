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
