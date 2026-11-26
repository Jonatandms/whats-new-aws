"""Dedup semántico entre fuentes: similaridad coseno en Python puro
(sin numpy, para evitar dependencias binarias en el bundle de Lambda)."""
import math
from typing import Callable, Sequence, TypeVar

T = TypeVar("T")


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        raise ValueError("Los vectores deben tener la misma dimensión")
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def cluster_by_embedding(
    items: list[T],
    get_embedding: Callable[[T], Sequence[float]],
    threshold: float,
) -> list[list[T]]:
    """Agrupa items cuyo embedding es similar (>= threshold) al del
    representante (primer item) de un cluster ya existente. Clustering
    voraz O(n * clusters) — suficiente para el volumen diario de un digest.

    El primer elemento de cada cluster devuelto es el representante.
    """
    clusters: list[list[T]] = []
    cluster_embeddings: list[Sequence[float]] = []

    for item in items:
        embedding = get_embedding(item)
        best_cluster_idx = None
        best_similarity = -1.0
        for idx, rep_embedding in enumerate(cluster_embeddings):
            similarity = cosine_similarity(embedding, rep_embedding)
            if similarity > best_similarity:
                best_similarity = similarity
                best_cluster_idx = idx

        if best_cluster_idx is not None and best_similarity >= threshold:
            clusters[best_cluster_idx].append(item)
        else:
            clusters.append([item])
            cluster_embeddings.append(embedding)

    return clusters
