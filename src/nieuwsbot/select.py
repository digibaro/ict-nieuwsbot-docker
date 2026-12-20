"""Nieuwe items selecteren, samenvoegen per onderwerp en scoren."""

from __future__ import annotations

import logging
from collections import Counter, deque

from rapidfuzz import fuzz, utils

from typing import Callable

from .config import Settings
from .models import Cluster, FeedItem

log = logging.getLogger(__name__)


def cluster_items(items: list[FeedItem], threshold: int) -> list[Cluster]:
    """Groepeer items waarvan de titels sterk op elkaar lijken.

    Greedy: elk item gaat naar het eerste cluster waarin een titel
    minstens `threshold` scoort (token_set_ratio), anders een nieuw cluster.
    Items worden eerst op datum gesorteerd (nieuwste eerst) zodat het
    representatieve item van een cluster het nieuwste is.
    """
    clusters: list[Cluster] = []
    processed: list[list[str]] = []
    for item in sorted(items, key=lambda i: i.published, reverse=True):
        title = utils.default_process(item.title)
        for cluster, titles in zip(clusters, processed):
            if any(fuzz.token_set_ratio(title, t) >= threshold for t in titles):
                cluster.items.append(item)
                titles.append(title)
                break
        else:
            clusters.append(Cluster(items=[item]))
            processed.append([title])
    return clusters


def score_cluster(cluster: Cluster, extra_source_bonus: float) -> float:
    """Som van de (hoogste) weging per unieke bron, plus bonus per extra bron."""
    per_source: dict[str, float] = {}
    for item in cluster.items:
        per_source[item.source] = max(per_source.get(item.source, 0.0), item.weight)
    return sum(per_source.values()) + extra_source_bonus * (len(per_source) - 1)


Grouper = Callable[[list[Cluster]], list[Cluster]]


def select_items(
    items: list[FeedItem],
    known_urls: set[str],
    settings: Settings,
    grouper: Grouper | None = None,
) -> list[Cluster]:
    """Nieuwe items -> fuzzy clusters -> (optioneel) grouper -> score -> kandidaten."""
    fresh = [i for i in items if i.url not in known_urls]
    log.info("%d nieuwe items (%d al eerder verwerkt)", len(fresh), len(items) - len(fresh))

    clusters = cluster_items(fresh, settings.selection.similarity_threshold)
    if grouper is not None and len(clusters) > 1:
        clusters = grouper(clusters)
    for c in clusters:
        c.score = score_cluster(c, settings.selection.extra_source_bonus)

    clusters.sort(key=lambda c: (c.score, c.items[0].published), reverse=True)
    chosen = spread_over_sources(clusters, settings.current_candidates)
    log.info(
        "%d onderwerpen gevonden, %d kandidaten naar Claude (max %d in bericht); "
        "per bron: %s",
        len(clusters), len(chosen), settings.current_max_items,
        dict(Counter(src for c in chosen for src in sorted(c.sources))),
    )
    return chosen


def spread_over_sources(clusters: list[Cluster], limit: int) -> list[Cluster]:
    """Kies `limit` kandidaten, verdeeld over de bronnen.

    `clusters` is al gesorteerd op score. Onderwerpen die door meerdere bronnen
    worden gemeld gaan altijd voor. De overige plekken worden om de beurt per
    bron gevuld (bron met het beste item eerst), zodat één bron met een hoge
    weging niet alle plekken inneemt en Claude artikelen uit verschillende
    bronnen (en talen) naast elkaar ziet om samen te voegen.
    """
    multi = [c for c in clusters if len(c.sources) > 1]
    chosen = multi[:limit]

    queues: dict[str, deque[Cluster]] = {}
    for c in clusters:
        if len(c.sources) == 1:
            queues.setdefault(next(iter(c.sources)), deque()).append(c)

    while len(chosen) < limit and queues:
        for source in list(queues):
            if len(chosen) >= limit:
                break
            chosen.append(queues[source].popleft())
            if not queues[source]:
                del queues[source]
    return chosen
