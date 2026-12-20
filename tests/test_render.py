from nieuwsbot.models import Samenvatting
from nieuwsbot.render import render_document, render_html


def load(fixtures_dir):
    return Samenvatting.model_validate_json(
        (fixtures_dir / "claude_antwoord.json").read_text(encoding="utf-8")
    )


def test_structure(fixtures_dir):
    html = render_html(load(fixtures_dir))
    assert html.count("<h2 id=") == 2
    assert html.startswith("<p>Microsoft dicht")
    # bronlinks direct onder het eigen onderwerp
    h2_nvidia = html.index("Nvidia toont")
    assert html.index('href="https://a/1"') < h2_nvidia < html.index('href="https://a/2"')
    assert 'rel="noopener noreferrer"' in html


def test_escaping():
    s = Samenvatting(
        titel="T",
        inleiding="<script>alert(1)</script>",
        onderwerpen=[{
            "kop": "A & B",
            "samenvatting": "x < y",
            "bronlinks": [{"naam": "Bron \"1\"", "url": "https://e/?a=1&b=2"},
                          {"naam": "Fout", "url": "javascript:alert(1)"}],
        }],
        tags=[],
    )
    html = render_html(s)
    assert "<script>" not in html
    assert "A &amp; B" in html
    assert 'href="https://e/?a=1&amp;b=2"' in html
    assert "javascript:" not in html


def test_document(fixtures_dir):
    doc = render_document(load(fixtures_dir))
    assert doc.startswith("<!DOCTYPE html>")
    assert "<h1>ICT-nieuws van 20 december 2026</h1>" in doc
    assert "Tags: security, Microsoft, Nvidia" in doc


def make(n, weekly=False, **layout):
    from nieuwsbot.config import Settings
    s = Settings(frequency="weekly" if weekly else "daily")
    for k, v in layout.items():
        setattr(s.layout, k, v)
    summary = Samenvatting(
        titel="T", inleiding="Inleiding", tags=[],
        onderwerpen=[{"kop": f"Kop {i}", "samenvatting": f"Tekst {i}.",
                      "bronlinks": [{"naam": "A", "url": f"https://a/{i}"}]}
                     for i in range(1, n + 1)],
    )
    return render_html(summary, s)


def test_toc_daily():
    html = make(5)
    assert '<div class="inhoudsopgave">' in html
    assert html.index("Inleiding") < html.index("inhoudsopgave") < html.index('<h2 id="onderwerp-1">')
    for i in range(1, 6):
        assert f'<a href="#onderwerp-{i}">Kop {i}</a>' in html
        assert f'<h2 id="onderwerp-{i}">Kop {i}</h2>' in html


def test_no_toc_for_few_topics_or_disabled():
    assert "inhoudsopgave" not in make(3)
    assert "inhoudsopgave" not in make(6, toc=False)


def test_weekly_highlights_and_rest():
    html = make(8, weekly=True, weekly_highlights=5)
    assert html.count("<h2 id=\"onderwerp-") == 5
    assert '<h2 id="verder-in-het-nieuws">Verder in het nieuws</h2>' in html
    assert html.count("<li><strong>") == 3
    assert '<li><strong>Kop 6</strong>: Tekst 6. <span class="bronnen">— <a href="https://a/6"' in html
    assert '<a href="#verder-in-het-nieuws">Verder in het nieuws</a>' in html
    assert '<a href="#onderwerp-6">' not in html


def test_weekly_with_few_topics_has_no_rest_section():
    html = make(4, weekly=True, weekly_highlights=5)
    assert "Verder in het nieuws" not in html


def test_make_title():
    from datetime import date
    from nieuwsbot.config import Settings
    from nieuwsbot.render import make_title
    d = date(2026, 12, 20)
    daily, weekly = Settings(), Settings(frequency="weekly")
    assert make_title("Lek in Cisco-firewalls", daily, d) == "Dagoverzicht 20/12: Lek in Cisco-firewalls"
    assert make_title("Lek in Cisco-firewalls", weekly, d) == "Weekoverzicht 20/12: Lek in Cisco-firewalls"
    # voorvoegsel dat Claude toch zelf toevoegt, wordt vervangen
    assert make_title("ICT-nieuws 20 december 2026: Bankhack", daily, d) == "Dagoverzicht 20/12: Bankhack"
    assert make_title("Weekoverzicht 20/12: Bankhack", weekly, d) == "Weekoverzicht 20/12: Bankhack"
    # een dubbele punt in de tekst zelf blijft staan
    assert make_title("Cisco: kritiek lek misbruikt", daily, d) == "Dagoverzicht 20/12: Cisco: kritiek lek misbruikt"
    daily.layout.title_date_format = "%d-%m-%Y"
    assert make_title("X", daily, d) == "Dagoverzicht 20-12-2026: X"


def test_no_newlines_and_no_paren_links_for_waf():
    """Regeleinden en '(<a' in een span laten de webserver-firewall blokkeren."""
    from nieuwsbot.config import Settings
    s = Samenvatting(titel="T", inleiding="Regel een\nregel twee", tags=[], onderwerpen=[
        {"kop": f"Bpost legt\nverzending stil {i}", "samenvatting": "post stil\n\nnog iets",
         "bronlinks": [{"naam": "A", "url": f"https://a/{i}"}]} for i in range(8)])
    html = render_html(s, Settings(frequency="weekly"))
    assert "\n" not in html
    assert "(<a" not in html
    assert "Regel een regel twee" in html and "post stil nog iets" in html
