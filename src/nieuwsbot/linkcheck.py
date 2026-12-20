"""Bronlinks controleren vóór publicatie: dode links (404/410) eruit."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

import httpx

from .config import Settings
from .models import Samenvatting

log = logging.getLogger(__name__)

DEAD = {404, 410}


def link_status(client: httpx.Client, url: str) -> int | None:
    """HTTP-status van de link (HEAD, zo nodig GET), of None bij een netwerkfout."""
    try:
        resp = client.head(url)
        if resp.status_code in (403, 405, 501):  # HEAD niet toegestaan of geblokkeerd
            resp = client.get(url)
        return resp.status_code
    except Exception as exc:  # noqa: BLE001 - nooit de run laten stoppen op een linkcontrole
        log.debug("Linkcontrole %s: %s", url, exc)
        return None


def check_links(
    result: Samenvatting, settings: Settings, client: httpx.Client | None = None
) -> Samenvatting:
    """Verwijder dode bronlinks; onderwerpen zonder bronlink vallen weg.

    Alleen 404/410 telt als dood. Netwerkfouten en andere statussen (bijv. 403
    van een site die bots weert) laten de link staan.
    """
    cfg = settings.linkcheck
    if not cfg.enabled:
        return result
    urls = sorted({b.url for o in result.onderwerpen for b in o.bronlinks})
    own = client is None
    if own:
        client = httpx.Client(
            timeout=cfg.timeout_seconds, follow_redirects=True,
            headers={"User-Agent": settings.fetch.user_agent},
        )
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            statuses = dict(zip(urls, pool.map(lambda u: link_status(client, u), urls)))
    finally:
        if own:
            client.close()

    dead = {u for u, st in statuses.items() if st in DEAD}
    unreachable = sum(1 for st in statuses.values() if st is None)
    kept = []
    for o in result.onderwerpen:
        links = [b for b in o.bronlinks if b.url not in dead]
        for b in o.bronlinks:
            if b.url in dead:
                log.warning("Dode bronlink verwijderd (%s): %s", statuses[b.url], b.url)
        if not links:
            log.warning("Onderwerp '%s' weggelaten: geen werkende bronlink", o.kop)
            continue
        o.bronlinks = links
        kept.append(o)
    if not kept:
        raise ValueError("alle bronlinks zijn dood (404/410); niets te publiceren")
    result.onderwerpen = kept
    log.info("Linkcontrole: %d links, %d dood, %d onbereikbaar (behouden)",
             len(urls), len(dead), unreachable)
    return result
