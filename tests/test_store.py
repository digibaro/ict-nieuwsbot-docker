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
        assert s.known_urls(["https://a/1", "https://a/2"]) == set()
        s.mark_processed([("https://a/1", "Een")], run_id)
        s.mark_processed([("https://a/1", "Dubbel")], run_id)  # geen fout
    # persistent over verbindingen heen
    with Store(path) as s:
        assert s.known_urls(["https://a/1", "https://a/2"]) == {"https://a/1"}


def test_known_urls_many():
    with Store(":memory:") as s:
        run_id = s.start_run("weekly")
        urls = [f"https://x/{i}" for i in range(1200)]
        s.mark_processed([(u, "t") for u in urls[:700]], run_id)
        assert len(s.known_urls(urls)) == 700
