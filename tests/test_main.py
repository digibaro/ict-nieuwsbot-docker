"""End-to-end tests van de pijplijn met gemockte feeds, Claude en WordPress."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from nieuwsbot import main as main_mod
from nieuwsbot import summarize as summarize_mod
from nieuwsbot.config import Paths, Secrets, Settings, Source
from nieuwsbot.main import EXIT_CONFIG, EXIT_FAIL, EXIT_OK, main, run, used_items
from nieuwsbot.store import Store

ROOT = Path(__file__).parent.parent
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
API_KEY = "sk-ant-test-geheim-0001"
SECRETS = Secrets(
    anthropic_api_key=API_KEY, wp_url="https://wp.example.nl",
    wp_user="bot", wp_app_password="wp-geheim-pass",
)


class SmartFakeClaude:
    """Bouwt een geldig antwoord op basis van de onderwerpen in de prompt."""

    def __init__(self, groups=None):
        self.calls = []
        self.group_calls = []
        self.summary_calls = []
        self.groups = groups or []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        content = kwargs["messages"][0]["content"]
        if content.startswith("Artikelen (nummer"):          # groeperings-call
            self.group_calls.append(kwargs)
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[SimpleNamespace(type="text", text=json.dumps({"groepen": self.groups}))],
                usage=SimpleNamespace(input_tokens=1, output_tokens=1),
            )
        self.summary_calls.append(kwargs)
        payload = json.loads(content[content.index("["):])
        data = {
            "titel": "ICT-nieuws testoverzicht",
            "inleiding": "Inleiding.",
            "onderwerpen": [
                {
                    "kop": o["items"][0]["titel"],
                    "samenvatting": "Samenvatting.",
                    "bronlinks": [{"naam": i["bron"], "url": i["url"]} for i in o["items"]],
                }
                for o in payload
            ],
            "tags": ["test"],
        }
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps(data))],
            usage=SimpleNamespace(input_tokens=1, output_tokens=1),
        )


def feed_client(fixtures_dir):
    def handler(request):
        name = {"bron-a.example": "rss_bron_a.xml", "bron-b.example": "atom_bron_b.xml"}
        if request.url.host in name:
            return httpx.Response(200, content=(fixtures_dir / name[request.url.host]).read_bytes())
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


class FakeWP:
    def __init__(self, fail_posts=False, bad_auth=False, forbid_terms=False):
        self.posts = []
        self.fail_posts = fail_posts
        self.bad_auth = bad_auth
        self.forbid_terms = forbid_terms

    def handler(self, request):
        if self.bad_auth:
            return httpx.Response(401, json={"code": "incorrect_password", "message": "Nope"})
        if request.url.path.endswith("/users/me"):
            return httpx.Response(200, json={"slug": "bot", "capabilities": {"edit_posts": True}})
        if request.url.path.endswith("/posts"):
            if self.fail_posts:
                return httpx.Response(500, text="kapot")
            self.posts.append(json.loads(request.content))
            return httpx.Response(201, json={"id": 321, "status": "draft", "link": "https://wp/?p=321"})
        if request.method == "GET":
            return httpx.Response(200, json=[])
        if self.forbid_terms:
            return httpx.Response(403, json={"code": "rest_cannot_create", "message": "Nee"})
        return httpx.Response(201, json={"id": 7})


@pytest.fixture
def settings(tmp_path):
    s = _settings(tmp_path)
    s.linkcheck.enabled = False        # eigen tests in test_linkcheck.py
    return s


def _settings(tmp_path):
    return Settings(
        sources=[Source(name="A", url="https://bron-a.example/rss", weight=1.2),
                 Source(name="B", url="https://bron-b.example/atom")],
        keep_english_terms=["cloud"],
        paths=Paths(
            database=tmp_path / "data" / "nieuwsbot.db",
            logs=tmp_path / "logs",
            output=tmp_path / "output",
            prompt=ROOT / "prompts" / "samenvatting.md",
            group_prompt=ROOT / "prompts" / "groeperen.md",
        ),
    )


def test_dry_run(settings, fixtures_dir):
    claude, wp = SmartFakeClaude(), FakeWP()
    result = run(settings, SECRETS, dry_run=True, anthropic_client=claude,
                 feed_client=feed_client(fixtures_dir),
                 wp_transport=httpx.MockTransport(wp.handler), now=NOW)
    assert result["status"] == "dry_run"
    out = Path(result["output"])
    assert out.name == "2026-12-20-daily.html"
    html = out.read_text(encoding="utf-8")
    assert "<h2 id=" in html and 'href="https://bron-a.example/nieuws/nvidia-chip"' in html
    assert wp.posts == []
    with Store(settings.paths.database) as s:
        assert s.known_urls(["https://bron-a.example/nieuws/nvidia-chip"], "daily") == set()
        assert s.get_run(result["run_id"])["status"] == "dry_run"


def test_full_run_then_nothing_new(settings, fixtures_dir):
    claude, wp = SmartFakeClaude(), FakeWP()
    kw = dict(anthropic_client=claude, wp_transport=httpx.MockTransport(wp.handler), now=NOW)
    first = run(settings, SECRETS, feed_client=feed_client(fixtures_dir), **kw)
    assert first["status"] == "success"
    assert first["post"]["id"] == 321
    assert len(wp.posts) == 1 and wp.posts[0]["status"] == "draft"
    assert len(claude.summary_calls) == 1 and len(claude.group_calls) == 1
    # Twee Exchange-berichten (NL + EN) hebben verschillende titels; beide bronlinks
    # moeten in het bericht staan.
    assert "bron-b.example/2026/12/20/exchange-zero-day" in wp.posts[0]["content"]

    blocked = run(settings, SECRETS, feed_client=feed_client(fixtures_dir), **kw)
    assert blocked["status"] == "already_posted"          # zelfde dag: niet nog eens

    second = run(settings, SECRETS, feed_client=feed_client(fixtures_dir), force=True, **kw)
    assert second["status"] == "no_items"
    assert len(claude.calls) == 2          # Claude niet opnieuw aangeroepen
    assert len(wp.posts) == 1


def test_publish_failure_does_not_mark_processed(settings, fixtures_dir):
    wp = FakeWP(fail_posts=True)
    with pytest.raises(Exception, match="500"):
        run(settings, SECRETS, anthropic_client=SmartFakeClaude(),
            feed_client=feed_client(fixtures_dir),
            wp_transport=httpx.MockTransport(wp.handler), now=NOW)
    with Store(settings.paths.database) as s:
        assert s.known_urls(["https://bron-a.example/nieuws/nvidia-chip"], "daily") == set()
        run_row = s.conn.execute("SELECT status, error FROM runs").fetchone()
    assert run_row[0] == "failed" and "500" in run_row[1]


def test_bad_wp_login_stops_before_claude(settings, fixtures_dir):
    claude, wp = SmartFakeClaude(), FakeWP(bad_auth=True)
    fetched = []

    def feed_handler(request):
        fetched.append(request)
        return httpx.Response(404)

    with pytest.raises(Exception, match="incorrect_password"):
        run(settings, SECRETS, anthropic_client=claude,
            feed_client=httpx.Client(transport=httpx.MockTransport(feed_handler)),
            wp_transport=httpx.MockTransport(wp.handler), now=NOW)
    assert claude.calls == []      # geen tokens verbruikt
    assert fetched == []           # feeds niet eens opgehaald
    with Store(settings.paths.database) as s:
        assert s.get_run(1)["status"] == "failed"


def test_missing_term_rights_stop_before_claude(settings, fixtures_dir):
    settings.wordpress.category = "ICT-nieuws"
    claude, wp = SmartFakeClaude(), FakeWP(forbid_terms=True)
    with pytest.raises(Exception, match="niet aanmaken"):
        run(settings, SECRETS, anthropic_client=claude,
            feed_client=feed_client(fixtures_dir),
            wp_transport=httpx.MockTransport(wp.handler), now=NOW)
    assert claude.calls == []


def test_publish_failure_saves_html(settings, fixtures_dir):
    with pytest.raises(Exception):
        run(settings, SECRETS, anthropic_client=SmartFakeClaude(),
            feed_client=feed_client(fixtures_dir),
            wp_transport=httpx.MockTransport(FakeWP(fail_posts=True).handler), now=NOW)
    out = settings.paths.output / "2026-12-20-daily-niet-gepubliceerd.html"
    assert out.exists()
    assert "<h2 id=" in out.read_text(encoding="utf-8")


# --- CLI -----------------------------------------------------------------


def make_project(tmp_path, env_text=None):
    cfg = tmp_path / "config"
    cfg.mkdir()
    text = (ROOT / "config" / "config.yaml").read_text(encoding="utf-8")
    (cfg / "config.yaml").write_text(text, encoding="utf-8")
    (cfg / "sources.yaml").write_text(
        "sources:\n  - name: A\n    url: https://bron-a.example/rss\n"
        "  - name: B\n    url: https://bron-b.example/atom\n", encoding="utf-8")
    (tmp_path / "prompts").mkdir()
    for name in ("samenvatting.md", "groeperen.md"):
        (tmp_path / "prompts" / name).write_text(
            (ROOT / "prompts" / name).read_text(encoding="utf-8"), encoding="utf-8")
    env = tmp_path / ".env"
    if env_text is not None:
        env.write_text(env_text, encoding="utf-8")
    return cfg, env


def test_cli_missing_key(tmp_path, capsys):
    cfg, env = make_project(tmp_path, env_text="")
    code = main(["run", "--dry-run", "--config-dir", str(cfg), "--env-file", str(env)])
    assert code == EXIT_CONFIG
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_cli_real_run_requires_wp_keys(tmp_path, capsys):
    cfg, env = make_project(tmp_path, env_text=f"ANTHROPIC_API_KEY={API_KEY}\n")
    code = main(["run", "--config-dir", str(cfg), "--env-file", str(env)])
    assert code == EXIT_CONFIG
    err = capsys.readouterr().err
    assert "WP_URL" in err and "WP_APP_PASSWORD" in err
    assert API_KEY not in err


def test_cli_dry_run_weekly(tmp_path, fixtures_dir, monkeypatch):
    cfg, env = make_project(tmp_path, env_text=f"ANTHROPIC_API_KEY={API_KEY}\n")
    claude = SmartFakeClaude()
    monkeypatch.setattr(summarize_mod, "make_client", lambda key: claude)
    real_client = httpx.Client
    transport = feed_client(fixtures_dir)._transport   # vóór het patchen aanmaken
    monkeypatch.setattr(
        main_mod.fetch.httpx, "Client", lambda **kw: real_client(transport=transport)
    )
    code = main(["run", "--dry-run", "--frequency", "weekly",
                 "--config-dir", str(cfg), "--env-file", str(env)])
    assert code == EXIT_OK
    outputs = list((tmp_path / "output").glob("*-weekly.html"))
    assert len(outputs) == 1
    assert "Ransomware" in claude.summary_calls[0]["messages"][0]["content"]   # weekly-venster
    log_text = (tmp_path / "logs" / "nieuwsbot.log").read_text(encoding="utf-8")
    assert "Dry-run" in log_text
    assert API_KEY not in log_text


def test_cli_failure_exit_code(tmp_path, monkeypatch):
    cfg, env = make_project(tmp_path, env_text=f"ANTHROPIC_API_KEY={API_KEY}\n")

    def boom(*a, **kw):
        raise RuntimeError(f"stuk met sleutel {API_KEY}")

    monkeypatch.setattr(main_mod.fetch, "fetch_all", boom)
    code = main(["run", "--dry-run", "--config-dir", str(cfg), "--env-file", str(env)])
    assert code == EXIT_FAIL
    log_text = (tmp_path / "logs" / "nieuwsbot.log").read_text(encoding="utf-8")
    assert "Run mislukt" in log_text
    assert API_KEY not in log_text and "***" in log_text
    assert re.search(r"status.*failed", str(Store(tmp_path / "data" / "nieuwsbot.db").get_run(1)))


def test_only_used_candidates_marked_processed(settings, fixtures_dir):
    """Kandidaten die Claude niet koos, blijven beschikbaar voor een volgende run."""

    class PicksFirstOnly(SmartFakeClaude):
        def _create(self, **kwargs):
            resp = super()._create(**kwargs)
            data = json.loads(resp.content[0].text)
            if "onderwerpen" not in data:      # groeperings-call ongemoeid laten
                return resp
            data["onderwerpen"] = data["onderwerpen"][:1]
            resp.content[0].text = json.dumps(data)
            return resp

    wp = FakeWP()
    run(settings, SECRETS, anthropic_client=PicksFirstOnly(),
        feed_client=feed_client(fixtures_dir),
        wp_transport=httpx.MockTransport(wp.handler), now=NOW)
    with Store(settings.paths.database) as s:
        marked = s.conn.execute("SELECT COUNT(*) FROM processed_urls").fetchone()[0]
    assert marked == 1       # 4 items in venster, maar alleen het gekozen onderwerp


def test_used_items_includes_whole_cluster():
    from nieuwsbot.models import Cluster, FeedItem, Samenvatting
    t = NOW
    c1 = Cluster(items=[FeedItem(source="A", title="x", url="https://a/1", published=t),
                        FeedItem(source="B", title="x2", url="https://b/1", published=t)])
    c2 = Cluster(items=[FeedItem(source="C", title="y", url="https://c/1", published=t)])
    result = Samenvatting(titel="T", inleiding="I", tags=[], onderwerpen=[
        {"kop": "k", "samenvatting": "s", "bronlinks": [{"naam": "A", "url": "https://a/1"}]}])
    assert used_items([c1, c2], result) == [("https://a/1", "x"), ("https://b/1", "x2")]


def test_claude_grouping_merges_cross_language(settings, fixtures_dir):
    """NL- en EN-titel over dezelfde Exchange-patch: Claude groepeert, één onderwerp."""
    claude = SmartFakeClaude()

    def groups_for(content):
        lines = [l for l in content.splitlines() if " | " in l and l[0].isdigit()]
        exch = sorted({int(l.split(" | ")[0]) for l in lines if "Exchange" in l})
        return [exch] if len(exch) > 1 else []

    original = claude._create

    def create(**kwargs):
        content = kwargs["messages"][0]["content"]
        if content.startswith("Artikelen (nummer"):
            claude.groups = groups_for(content)
        return original(**kwargs)

    claude.beta.messages.create = create
    result = run(settings, SECRETS, dry_run=True, anthropic_client=claude,
                 feed_client=feed_client(fixtures_dir), now=NOW)
    assert result["status"] == "dry_run"
    payload = claude.summary_calls[0]["messages"][0]["content"]
    data = json.loads(payload[payload.index("["):])
    exchange = [o for o in data if any("Exchange" in i["titel"] for i in o["items"])]
    assert len(exchange) == 1 and len(exchange[0]["items"]) == 2
    assert data[0] == exchange[0]                     # meeste bronnen voorop


def test_grouping_disabled(settings, fixtures_dir):
    settings.grouping.enabled = False
    claude = SmartFakeClaude()
    run(settings, SECRETS, dry_run=True, anthropic_client=claude,
        feed_client=feed_client(fixtures_dir), now=NOW)
    assert claude.group_calls == []


def test_weekly_not_blocked_by_daily(settings, fixtures_dir):
    """Wat in een daily bericht stond, mag nog in het weekoverzicht."""
    wp = FakeWP()
    kw = dict(wp_transport=httpx.MockTransport(wp.handler), now=NOW)
    run(settings, SECRETS, anthropic_client=SmartFakeClaude(),
        feed_client=feed_client(fixtures_dir), **kw)
    weekly = settings.model_copy(update={"frequency": "weekly"})
    claude = SmartFakeClaude()
    result = run(weekly, SECRETS, anthropic_client=claude,
                 feed_client=feed_client(fixtures_dir), **kw)
    assert result["status"] == "success"
    assert "nvidia-chip" in claude.summary_calls[0]["messages"][0]["content"]


def test_dry_run_not_blocked_by_earlier_post(settings, fixtures_dir):
    kw = dict(wp_transport=httpx.MockTransport(FakeWP().handler), now=NOW)
    run(settings, SECRETS, anthropic_client=SmartFakeClaude(),
        feed_client=feed_client(fixtures_dir), **kw)
    res = run(settings, SECRETS, dry_run=True, anthropic_client=SmartFakeClaude(),
              feed_client=feed_client(fixtures_dir), now=NOW)
    assert res["status"] in ("dry_run", "no_items")


def test_cli_status_override(tmp_path, fixtures_dir, monkeypatch):
    cfg, env = make_project(tmp_path, env_text=(
        f"ANTHROPIC_API_KEY={API_KEY}\nWP_URL=https://wp.example.nl\nWP_USER=bot\n"
        "WP_APP_PASSWORD=wp-geheim-pass\n"))
    seen = {}

    def fake_run(settings, secrets, dry_run=False, force=False, **kw):
        seen["status"], seen["force"] = settings.wordpress.status, force
        return {"status": "success"}

    monkeypatch.setattr(main_mod, "run", fake_run)
    assert main(["run", "--status", "draft", "--force",
                 "--config-dir", str(cfg), "--env-file", str(env)]) == EXIT_OK
    assert seen == {"status": "draft", "force": True}


def test_cli_reset(tmp_path, capsys, monkeypatch):
    cfg, env = make_project(tmp_path, env_text="")
    db = tmp_path / "data" / "nieuwsbot.db"
    with Store(db) as s:
        d, w = s.start_run("daily"), s.start_run("weekly")
        s.mark_processed([("https://a/1", "x"), ("https://a/2", "y")], d)
        s.mark_processed([("https://a/1", "x")], w)

    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    assert main(["reset", "--frequency", "daily", "--config-dir", str(cfg)]) == EXIT_OK
    assert "Afgebroken" in capsys.readouterr().out

    assert main(["reset", "--frequency", "daily", "--yes", "--config-dir", str(cfg)]) == EXIT_OK
    assert "2 verwerkte artikelen gewist (daily)" in capsys.readouterr().out
    with Store(db) as s:
        assert s.known_urls(["https://a/1"], "weekly") == {"https://a/1"}

    monkeypatch.setattr("builtins.input", lambda prompt: "ja")
    assert main(["reset", "--frequency", "all", "--config-dir", str(cfg)]) == EXIT_OK
    assert "1 verwerkte artikelen gewist" in capsys.readouterr().out


def test_linkcheck_in_pipeline(settings, fixtures_dir):
    settings.linkcheck.enabled = True
    dead = "https://bron-a.example/nieuws/nvidia-chip"

    def handler(request):
        return httpx.Response(404 if str(request.url) == dead else 200)

    res = run(settings, SECRETS, dry_run=True, anthropic_client=SmartFakeClaude(),
              feed_client=feed_client(fixtures_dir), now=NOW,
              link_client=httpx.Client(transport=httpx.MockTransport(handler)))
    html = Path(res["output"]).read_text(encoding="utf-8")
    assert dead not in html
    assert "bron-b.example" in html


def test_post_title_has_prefix(settings, fixtures_dir):
    wp = FakeWP()
    run(settings, SECRETS, anthropic_client=SmartFakeClaude(),
        feed_client=feed_client(fixtures_dir),
        wp_transport=httpx.MockTransport(wp.handler), now=NOW)
    assert wp.posts[0]["title"] == "Dagoverzicht 20/12: ICT-nieuws testoverzicht"
