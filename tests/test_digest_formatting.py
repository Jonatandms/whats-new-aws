from formatting import build_message_text, format_header, format_item, pack_messages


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


def test_pack_messages_single_message_when_it_fits():
    assert pack_messages("header", ["a" * 100] * 8) == [[0, 1, 2, 3, 4, 5, 6, 7]]


def test_pack_messages_splits_and_respects_limit():
    header = "h" * 50
    blocks = ["b" * 900] * 8
    groups = pack_messages(header, blocks, limit=4096)
    assert [i for g in groups for i in g] == list(range(8))
    assert len(groups) > 1
    for n, group in enumerate(groups):
        text = build_message_text(header if n == 0 else None, [blocks[i] for i in group])
        assert len(text) <= 4096
