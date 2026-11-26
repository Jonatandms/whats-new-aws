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
