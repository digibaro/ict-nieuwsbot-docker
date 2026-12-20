from datetime import datetime, timezone

import httpx

from nieuwsbot.config import Settings, Source
from nieuwsbot.fetch import fetch_all, normalize_url

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def make_settings(frequency="daily"):
    return Settings(
        frequency=frequency,
        sources=[
            Source(name="A", url="https://bron-a.example/rss", weight=1.2),
            Source(name="B", url="https://bron-b.example/atom", weight=1.0),
            Source(name="Kapot", url="https://kapot.example/rss"),
            Source(name="Onzin", url="https://onzin.example/rss"),
        ],
    )


def make_client(fixtures_dir):
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "bron-a.example":
            return httpx.Response(200, content=(fixtures_dir / "rss_bron_a.xml").read_bytes())
        if host == "bron-b.example":
            return httpx.Response(200, content=(fixtures_dir / "atom_bron_b.xml").read_bytes())
        if host == "kapot.example":
            return httpx.Response(500)
        if host == "onzin.example":
            return httpx.Response(200, content=b"dit is geen feed <<<")
        raise AssertionError(f"onverwachte host {host}")

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_daily_window_and_failures(fixtures_dir, caplog):
    items = fetch_all(make_settings(), client=make_client(fixtures_dir), now=NOW)
    titles = {i.title for i in items}
    assert titles == {
        "Microsoft patcht actief misbruikte zero-day in Exchange",
        "Nvidia kondigt nieuwe datacenterchip aan",
        "Microsoft patches actively exploited Exchange zero-day",
        "EU agrees on new cloud sovereignty rules",
    }
    # Falende feeds gelogd, run ging door
    assert "Kapot" in caplog.text
    assert "Onzin" in caplog.text


def test_weekly_window(fixtures_dir):
    items = fetch_all(make_settings("weekly"), client=make_client(fixtures_dir), now=NOW)
    titles = {i.title for i in items}
    assert "Ransomware hits Dutch municipality" in titles
    # 12 dec 10:00 ligt net meer dan 168 uur vóór NOW
    assert "Oud bericht van vorige week" not in titles
    assert "Old Atom entry" not in titles
    assert "Bericht zonder datum" not in titles


def test_item_fields(fixtures_dir):
    items = fetch_all(make_settings(), client=make_client(fixtures_dir), now=NOW)
    ex = next(i for i in items if i.source == "A" and "Exchange" in i.title)
    assert ex.url == "https://bron-a.example/nieuws/exchange-zero-day"
    assert ex.summary.startswith("Microsoft heeft een noodpatch")
    assert "<" not in ex.summary
    assert ex.weight == 1.2


def test_normalize_url():
    assert (
        normalize_url("HTTPS://Example.COM/a?id=5&utm_source=x&fbclid=y#top")
        == "https://example.com/a?id=5"
    )
