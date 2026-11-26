import pytest
from digest_common.dedup import cluster_by_embedding, cosine_similarity


def test_cosine_similarity_identical_vectors():
    assert cosine_similarity([1, 0, 0], [1, 0, 0]) == pytest.approx(1.0)


def test_cosine_similarity_orthogonal_vectors():
    assert cosine_similarity([1, 0], [0, 1]) == pytest.approx(0.0)


def test_cosine_similarity_opposite_vectors():
    assert cosine_similarity([1, 0], [-1, 0]) == pytest.approx(-1.0)


def test_cosine_similarity_zero_vector_returns_zero():
    assert cosine_similarity([0, 0], [1, 1]) == 0.0


def test_cosine_similarity_rejects_mismatched_dimensions():
    with pytest.raises(ValueError):
        cosine_similarity([1, 0], [1, 0, 0])


def test_cluster_by_embedding_groups_similar_items():
    items = ["a", "b", "c"]
    embeddings = {
        "a": [1.0, 0.0],
        "b": [0.99, 0.01],  # muy similar a "a"
        "c": [0.0, 1.0],  # distinto
    }

    clusters = cluster_by_embedding(items, lambda x: embeddings[x], threshold=0.9)

    assert len(clusters) == 2
    grouped = {frozenset(c) for c in clusters}
    assert frozenset({"a", "b"}) in grouped
    assert frozenset({"c"}) in grouped


def test_cluster_by_embedding_representative_is_first_seen():
    items = ["first", "second"]
    embeddings = {"first": [1.0, 0.0], "second": [1.0, 0.0]}

    clusters = cluster_by_embedding(items, lambda x: embeddings[x], threshold=0.5)

    assert len(clusters) == 1
    assert clusters[0][0] == "first"


def test_cluster_by_embedding_all_distinct_below_threshold():
    items = list("abcd")
    # vectores ortogonales dos a dos -> nunca superan el umbral
    embeddings = {
        "a": [1, 0, 0, 0],
        "b": [0, 1, 0, 0],
        "c": [0, 0, 1, 0],
        "d": [0, 0, 0, 1],
    }

    clusters = cluster_by_embedding(items, lambda x: embeddings[x], threshold=0.5)

    assert len(clusters) == 4
