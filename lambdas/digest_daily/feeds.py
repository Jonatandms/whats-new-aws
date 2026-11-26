"""Fetch y parseo de feeds RSS/Atom para digest-daily."""
import calendar
import datetime as dt
import html
import re
from dataclasses import dataclass
from typing import Optional

import feedparser
import requests

FETCH_TIMEOUT_SECONDS = 15
USER_AGENT = "aws-news-digest/1.0 (+feedparser)"
# Las releases de GitHub (p.ej. aws-cdk) traen changelogs de decenas de miles
# de caracteres; el LLM solo necesita el principio para decidir relevancia.
MAX_SUMMARY_CHARS = 3000

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


@dataclass
class FeedEntry:
    guid: str
    title: str
    link: str
    summary: str
    published: Optional[dt.datetime] = None


def clean_summary(raw: str, max_chars: int = MAX_SUMMARY_CHARS) -> str:
    """Quita etiquetas HTML, decodifica entidades, colapsa espacios y trunca."""
    text = html.unescape(_TAG_RE.sub(" ", raw or ""))
    return _WS_RE.sub(" ", text).strip()[:max_chars]


def _entry_datetime(e) -> Optional[dt.datetime]:
    struct = getattr(e, "published_parsed", None) or getattr(e, "updated_parsed", None)
    if not struct:
        return None
    # feedparser normaliza *_parsed a UTC
    return dt.datetime.fromtimestamp(calendar.timegm(struct), tz=dt.timezone.utc)


def is_recent(published: Optional[dt.datetime], max_age_days: int, now: dt.datetime) -> bool:
    """Las entradas sin fecha se aceptan (el dedup por hash las cubre)."""
    if published is None:
        return True
    return now - published <= dt.timedelta(days=max_age_days)


def fetch_entries(url: str, max_age_days: Optional[int] = None) -> list[FeedEntry]:
    # Descarga con requests en vez de feedparser.parse(url): feedparser no
    # tiene timeout y un feed colgado bloquearía la Lambda entera.
    resp = requests.get(url, timeout=FETCH_TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT})
    resp.raise_for_status()
    parsed = feedparser.parse(resp.content)
    if parsed.bozo and not parsed.entries:
        raise RuntimeError(f"Feed inválido: {parsed.get('bozo_exception')}")

    now = dt.datetime.now(dt.timezone.utc)
    entries = []
    for e in parsed.entries:
        guid = getattr(e, "id", None) or getattr(e, "link", None)
        if not guid:
            continue
        published = _entry_datetime(e)
        if max_age_days is not None and not is_recent(published, max_age_days, now):
            continue
        title = getattr(e, "title", "").strip()
        link = getattr(e, "link", "").strip()
        summary = clean_summary(getattr(e, "summary", "") or getattr(e, "description", "") or "")
        entries.append(FeedEntry(guid=guid, title=title, link=link, summary=summary, published=published))
    return entries
