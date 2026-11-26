from digest_common.formatting import FEEDBACK_HINT, format_header, format_item, more_button_label


def _item(**overrides):
    item = {
        "title": "Lambda adds SnapStart",
        "link": "https://example.com/a",
        "source": "aws-compute",
        "source_name": "AWS Compute Blog",
        "impact_level": "relevante",
        "summary_es": "Resumen.",
    }
    item.update(overrides)
    return item


def test_format_item_escapes_html_in_title_summary_and_link():
    text = format_item(
        1,
        _item(
            title="List<String> & friends",
            summary_es="usa <T> & más",
            link='https://example.com/?a=1&b="x"',
        ),
    )
    assert "List&lt;String&gt; &amp; friends" in text
    assert "usa &lt;T&gt; &amp; más" in text
    assert 'href="https://example.com/?a=1&amp;b=&quot;x&quot;"' in text
    assert "<T>" not in text


def test_format_item_truncates_long_summary():
    text = format_item(1, _item(summary_es="x" * 5000))
    assert len(text) < 1000
    assert text.endswith("…")


def test_format_item_numbering_and_emoji():
    assert format_item(4, _item(impact_level="rompe_compatibilidad")).startswith("🔴 <b>4. ")


def test_header_shows_discarded_count_when_over_limit():
    header = format_header("2026-11-26", shown=8, relevant_total=14, analyzed_total=60, cost_usd=0.01, cost_threshold_usd=1.0)
    assert "8 de 14 relevantes" in header
    assert "⚠️" not in header


def test_header_without_discards_and_with_cost_warning():
    header = format_header("2026-11-26", shown=3, relevant_total=3, analyzed_total=20, cost_usd=2.0, cost_threshold_usd=1.0)
    assert "3 relevantes" in header
    assert " de " not in header.split("\n")[-1]
    assert header.startswith("⚠️")


def test_header_includes_feedback_hint():
    header = format_header("2026-11-26", shown=8, relevant_total=19, analyzed_total=60, cost_usd=0.0, cost_threshold_usd=1.0)
    assert FEEDBACK_HINT in header


def test_format_item_shows_score_and_extra_sources():
    text = format_item(1, _item(score=8, source_count=3))
    assert "AWS Compute Blog · +2 fuentes · 8/10" in text


def test_more_button_label():
    assert more_button_label(11) == "Ver 11 más"
