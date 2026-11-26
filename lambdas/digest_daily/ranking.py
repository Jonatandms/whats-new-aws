"""Ranking final de items: score del LLM + señales externas.

El LLM valora cada entrada aislada; estas señales aportan lo que no ve:
- Cobertura: si varias fuentes publican lo mismo (el clustering semántico
  ya lo agrupa), probablemente es importante.
- Hacker News: el feed ya filtra a >=200 puntos, así que estar ahí es una
  señal de interés de la comunidad.
- Impacto: un cambio que rompe compatibilidad debe salir arriba aunque el
  LLM le haya dado la misma nota que una novedad interesante.

Los bonus son pequeños a propósito: deciden el orden entre items de score
parecido, no convierten un 4 en un 8.
"""

BREAKING_BONUS = 1.5
EXTRA_SOURCE_BONUS = 0.5
MAX_EXTRA_SOURCES = 2
HN_BONUS = 0.5
HN_SOURCE_SLUG = "hackernews"


def final_score(score: int, impact_level: str, source_slugs: set[str]) -> float:
    total = float(score)
    if impact_level == "rompe_compatibilidad":
        total += BREAKING_BONUS
    total += EXTRA_SOURCE_BONUS * min(max(len(source_slugs) - 1, 0), MAX_EXTRA_SOURCES)
    if HN_SOURCE_SLUG in source_slugs:
        total += HN_BONUS
    return total


def rank(items: list[dict]) -> list[dict]:
    """Ordena por final_score descendente; a igualdad, mayor score del LLM.
    sort es estable, así que el empate final respeta el orden de config.SOURCES."""
    return sorted(items, key=lambda it: (-it["final_score"], -it["score"]))
