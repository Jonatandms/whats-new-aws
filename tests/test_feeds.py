import datetime as dt

from feeds import clean_summary, is_recent

NOW = dt.datetime(2026, 11, 26, 9, 0, tzinfo=dt.timezone.utc)


def test_clean_summary_strips_tags_and_entities():
    assert clean_summary("<p>Hola&nbsp;<b>mundo</b> &amp; más</p>\n\n<ul><li>x</li></ul>") == "Hola mundo & más x"


def test_clean_summary_truncates():
    assert len(clean_summary("a" * 10000, max_chars=3000)) == 3000


def test_is_recent_accepts_entries_within_window():
    assert is_recent(NOW - dt.timedelta(days=6), max_age_days=7, now=NOW)


def test_is_recent_rejects_entries_older_than_window():
    # p.ej. una entrada de hace 52 días en el feed del DevOps Blog
    assert not is_recent(NOW - dt.timedelta(days=52), max_age_days=7, now=NOW)


def test_is_recent_accepts_entries_without_date():
    assert is_recent(None, max_age_days=7, now=NOW)
