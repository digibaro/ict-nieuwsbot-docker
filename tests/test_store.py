from nieuwsbot.store import Store


def test_creates_db_file(tmp_path):
    path = tmp_path / "data" / "nieuwsbot.db"
    with Store(path):
        pass
    assert path.exists()


def test_run_lifecycle():
    with Store(":memory:") as s:
        run_id = s.start_run("daily", dry_run=True)
        assert s.get_run(run_id)["status"] == "running"
        s.finish_run(run_id, "success", item_count=5, wp_post_id=42)
        run = s.get_run(run_id)
        assert run["status"] == "success"
        assert run["item_count"] == 5
        assert run["wp_post_id"] == 42
        assert run["dry_run"] == 1
        assert run["finished_at"]


def test_known_urls_and_mark(tmp_path):
    path = tmp_path / "db.sqlite"
    with Store(path) as s:
        run_id = s.start_run("daily")
        assert s.known_urls(["https://a/1", "https://a/2"], "daily") == set()
        s.mark_processed([("https://a/1", "Een")], run_id)
        s.mark_processed([("https://a/1", "Dubbel")], run_id)  # geen fout
    # persistent over verbindingen heen
    with Store(path) as s:
        assert s.known_urls(["https://a/1", "https://a/2"], "daily") == {"https://a/1"}


def test_known_urls_many():
    with Store(":memory:") as s:
        run_id = s.start_run("weekly")
        urls = [f"https://x/{i}" for i in range(1200)]
        s.mark_processed([(u, "t") for u in urls[:700]], run_id)
        assert len(s.known_urls(urls, "weekly")) == 700


def test_daily_and_weekly_have_separate_memory():
    with Store(":memory:") as s:
        daily = s.start_run("daily")
        s.mark_processed([("https://a/1", "Een")], daily)
        assert s.known_urls(["https://a/1"], "daily") == {"https://a/1"}
        assert s.known_urls(["https://a/1"], "weekly") == set()
        weekly = s.start_run("weekly")
        s.mark_processed([("https://a/1", "Een")], weekly)
        assert s.known_urls(["https://a/1"], "weekly") == {"https://a/1"}


def test_migrates_old_schema(tmp_path):
    import sqlite3
    path = tmp_path / "oud.db"
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL,
            finished_at TEXT, frequency TEXT NOT NULL, dry_run INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'running', item_count INTEGER, wp_post_id INTEGER,
            error TEXT);
        CREATE TABLE processed_urls (url TEXT PRIMARY KEY, title TEXT,
            run_id INTEGER REFERENCES runs(id), processed_at TEXT NOT NULL);
        INSERT INTO runs (id, started_at, frequency) VALUES (1, 'x', 'daily'), (2, 'x', 'weekly');
        INSERT INTO processed_urls VALUES ('https://d/1', 'd', 1, 'x'), ('https://w/1', 'w', 2, 'x'),
                                          ('https://z/1', 'z', NULL, 'x');
    """)
    c.commit(); c.close()
    with Store(path) as s:
        assert s.known_urls(["https://d/1", "https://w/1", "https://z/1"], "daily") == {
            "https://d/1", "https://z/1"}
        assert s.known_urls(["https://d/1", "https://w/1"], "weekly") == {"https://w/1"}
    with Store(path) as s:                      # tweede keer: geen migratie meer
        assert len(s.known_urls(["https://d/1"], "daily")) == 1


def test_mark_processed_unknown_run():
    import pytest
    with Store(":memory:") as s, pytest.raises(ValueError):
        s.mark_processed([("https://a/1", "x")], 99)


def test_prune_old_urls():
    with Store(":memory:") as s:
        r = s.start_run("daily")
        s.mark_processed([("https://new/1", "n")], r)
        s.conn.execute("INSERT INTO processed_urls VALUES ('https://old/1','daily','o',?, '2026-10-01T00:00:00+00:00')", (r,))
        assert s.prune(30) == 1
        assert s.known_urls(["https://old/1", "https://new/1"], "daily") == {"https://new/1"}


def test_has_success_on():
    from datetime import datetime
    with Store(":memory:") as s:
        today = datetime.now().astimezone().date()
        r = s.start_run("daily")
        assert s.has_success_on("daily", today) is None
        s.finish_run(r, "success")
        assert s.has_success_on("daily", today) == r
        assert s.has_success_on("weekly", today) is None
        d = s.start_run("daily", dry_run=True); s.finish_run(d, "success")
        f = s.start_run("weekly"); s.finish_run(f, "failed")
        assert s.has_success_on("weekly", today) is None
