from digest_common.bedrock import BatchEntry, build_batch_prompt, parse_analyses
from ranking import final_score, rank


def test_final_score_is_llm_score_without_signals():
    assert final_score(7, "relevante", {"aws-compute"}) == 7.0


def test_breaking_change_bonus():
    assert final_score(7, "rompe_compatibilidad", {"aws-compute"}) == 8.5


def test_extra_sources_bonus_is_capped():
    assert final_score(7, "relevante", {"a", "b"}) == 7.5
    assert final_score(7, "relevante", {"a", "b", "c", "d", "e"}) == 8.0


def test_hn_bonus():
    assert final_score(7, "relevante", {"hackernews"}) == 7.5


def test_bonuses_do_not_turn_a_mediocre_item_into_a_top_one():
    assert final_score(5, "relevante", {"hackernews", "a", "b", "c"}) < final_score(8, "menor", {"a"})


def test_rank_orders_by_final_then_llm_score():
    items = [
        {"title": "a", "final_score": 7.0, "score": 7},
        {"title": "b", "final_score": 8.5, "score": 7},
        {"title": "c", "final_score": 7.0, "score": 6},
    ]
    assert [it["title"] for it in rank(items)] == ["b", "a", "c"]


def test_parse_analyses_drops_unknown_duplicate_and_malformed():
    tool_input = {
        "analyses": [
            {"id": "e0", "score": 8, "impact_level": "relevante", "reason": "r", "summary_es": "s0"},
            {"id": "e0", "score": 2, "impact_level": "menor", "reason": "r", "summary_es": "dup"},
            {"id": "e9", "score": 8, "impact_level": "relevante", "reason": "r", "summary_es": "desconocido"},
            {"id": "e1", "score": 15, "impact_level": "relevante", "reason": "r", "summary_es": "s1"},
            {"id": "e2", "score": 7, "impact_level": "inventado", "reason": "r", "summary_es": "s2"},
            {"id": "e3", "score": "x", "impact_level": "menor", "reason": "r", "summary_es": "s3"},
        ]
    }
    result = parse_analyses(tool_input, {"e0", "e1", "e2", "e3"})
    assert set(result) == {"e0", "e1"}
    assert result["e0"].summary_es == "s0"
    assert result["e1"].score == 10  # se acota a 1-10


def test_batch_prompt_includes_every_entry_with_its_id_and_truncates():
    entries = [BatchEntry(f"e{i}", f"T{i}", "x" * 5000, f"https://x/{i}", "Src") for i in range(3)]
    prompt = build_batch_prompt(entries)
    assert all(f'id="e{i}"' in prompt and f"T{i}" in prompt for i in range(3))
    assert len(prompt) < 3 * 1700
