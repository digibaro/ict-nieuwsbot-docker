from nieuwsbot.models import Samenvatting
from nieuwsbot.render import render_document, render_html


def load(fixtures_dir):
    return Samenvatting.model_validate_json(
        (fixtures_dir / "claude_antwoord.json").read_text(encoding="utf-8")
    )


def test_structure(fixtures_dir):
    html = render_html(load(fixtures_dir))
    assert html.count("<h2>") == 2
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
