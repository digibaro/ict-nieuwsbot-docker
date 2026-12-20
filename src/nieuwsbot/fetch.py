"""Feeds ophalen en filteren op lookback-venster."""

from __future__ import annotations

import calendar
import html
import logging
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import httpx

from .config import Settings, Source
from .models import FeedItem

log = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_TRACKING_PREFIXES = ("utm_", "mc_", "fbclid", "gclid", "ocid")
MAX_SUMMARY_CHARS = 600


def normalize_url(url: str) -> str:
    """Verwijder tracking-parameters en fragment; lowercase host."""
    parts = urlsplit(url.strip())
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith(_TRACKING_PREFIXES)
    ]
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path, urlencode(query), "")
    )


def clean_text(text: str) -> str:
    text = html.unescape(_TAG_RE.sub(" ", text or ""))
    text = _WS_RE.sub(" ", text).strip()
    if len(text) > MAX_SUMMARY_CHARS:
        text = text[:MAX_SUMMARY_CHARS].rsplit(" ", 1)[0] + "…"
    return text


def _entry_datetime(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        st = entry.get(key)
        if st:
            return datetime.fromtimestamp(calendar.timegm(st), tz=timezone.utc)
    return None


def parse_feed(content: bytes, source: Source, since: datetime) -> list[FeedItem]:
    parsed = feedparser.parse(content)
    if parsed.bozo and not parsed.entries:
        raise ValueError(f"onleesbare feed: {parsed.get('bozo_exception')}")
    items: list[FeedItem] = []
    for entry in parsed.entries:
        title = clean_text(entry.get("title", ""))
        link = entry.get("link")
        published = _entry_datetime(entry)
        if not title or not link:
            continue
        if published is None:
            log.debug("%s: item zonder datum overgeslagen: %s", source.name, title)
            continue
        if published < since:
            continue
        items.append(
            FeedItem(
                source=source.name,
                weight=source.weight,
                title=title,
                url=normalize_url(link),
                summary=clean_text(entry.get("summary", "")),
                published=published,
            )
        )
    return items


def fetch_all(
    settings: Settings,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> list[FeedItem]:
    """Haal alle feeds op. Fouten per feed worden gelogd; de run gaat door."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(hours=settings.current_lookback_hours)
    own_client = client is None
    if own_client:
        client = httpx.Client(
            timeout=settings.fetch.timeout_seconds,
            headers={"User-Agent": settings.fetch.user_agent},
            follow_redirects=True,
        )
    items: list[FeedItem] = []
    failed = 0
    try:
        for source in settings.sources:
            try:
                resp = client.get(source.url)
                resp.raise_for_status()
                found = parse_feed(resp.content, source, since)
                log.info("%s: %d items binnen venster", source.name, len(found))
                items.extend(found)
            except Exception as exc:  # noqa: BLE001 - een feed mag de run niet stoppen
                failed += 1
                log.warning("Feed %s mislukt (%s): %s", source.name, source.url, exc)
    finally:
        if own_client:
            client.close()

    # Dubbele URL's binnen deze run (zelfde artikel in meerdere feeds) samenvoegen.
    unique: dict[str, FeedItem] = {}
    for item in items:
        unique.setdefault(item.url, item)
    log.info(
        "Ophalen klaar: %d items uit %d bronnen (%d mislukt)",
        len(unique), len(settings.sources) - failed, failed,
    )
    return list(unique.values())
