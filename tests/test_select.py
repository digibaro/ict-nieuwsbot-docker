from datetime import datetime, timedelta, timezone

from nieuwsbot.config import Settings
from nieuwsbot.models import FeedItem
from nieuwsbot.select import cluster_items, score_cluster, select_items

T0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def item(source, title, url, weight=1.0, hours_ago=1):
    return FeedItem(
        source=source, weight=weight, title=title, url=url,
        published=T0 - timedelta(hours=hours_ago),
    )


ITEMS = [
    item("A", "Microsoft patcht zero-day in Exchange Server", "https://a/1", 1.2, 1),
    item("B", "Microsoft patcht zero-day in Exchange", "https://b/1", 1.0, 2),
    item("C", "Zero-day in Exchange Server door Microsoft gepatcht", "https://c/1", 1.0, 3),
    item("A", "Nvidia kondigt nieuwe datacenterchip aan", "https://a/2", 1.2, 4),
    item("B", "EU bereikt akkoord over cloudregels", "https://b/2", 1.0, 5),
    item("C", "Gemeente getroffen door ransomware", "https://c/2", 1.0, 6),
]


def test_cluster_merges_similar_titles():
    clusters = cluster_items(ITEMS, threshold=80)
    exchange = next(c for c in clusters if "Exchange" in c.title)
    assert exchange.sources == {"A", "B", "C"}
    assert len(clusters) == 4


def test_cluster_keeps_distinct_titles_apart():
    clusters = cluster_items(ITEMS[3:], threshold=80)
    assert len(clusters) == 3


def test_score_weights_and_bonus():
    clusters = cluster_items(ITEMS, threshold=80)
    exchange = next(c for c in clusters if "Exchange" in c.title)
    # 1.2 + 1.0 + 1.0 + 2 * 0.5
    assert score_cluster(exchange, 0.5) == 4.2
    nvidia = next(c for c in clusters if "Nvidia" in c.title)
    assert score_cluster(nvidia, 0.5) == 1.2


def test_same_source_counts_once():
    clusters = cluster_items(
        [item("A", "Zelfde titel hier", "https://a/x", 1.0),
         item("A", "Zelfde titel hier!", "https://a/y", 1.0)],
        threshold=80,
    )
    assert len(clusters) == 1
    assert score_cluster(clusters[0], 0.5) == 1.0


def test_select_skips_known_and_limits():
    settings = Settings(max_items={"daily": 2, "weekly": 12})
    chosen = select_items(ITEMS, known_urls={"https://a/2"}, settings=settings)
    assert len(chosen) == 2
    assert "Exchange" in chosen[0].title          # meeste bronnen
    assert all("https://a/2" not in c.urls for c in chosen)
    # bij gelijke score wint het nieuwste item
    assert "cloudregels" in chosen[1].title


def test_select_empty():
    assert select_items([], set(), Settings()) == []
