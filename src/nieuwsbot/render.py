"""Samenvatting omzetten naar WordPress-HTML."""

from __future__ import annotations

import re
from datetime import date
from html import escape
from urllib.parse import urlsplit

from .config import Settings
from .models import Onderwerp, Samenvatting


_TITLE_PREFIX_RE = re.compile(
    r"^\s*(dag|week)?overzicht\b[^:]*:\s*|^\s*ict-nieuws\b[^:]*:\s*", re.IGNORECASE
)


def title_prefix(settings: Settings, day: date) -> str:
    label = settings.layout.title_labels[settings.frequency]
    return f"{label} {day.strftime(settings.layout.title_date_format)}"


def make_title(text: str, settings: Settings, day: date) -> str:
    """'Dagoverzicht 20/12: <tekst>'. Een voorvoegsel dat Claude toch zelf
    toevoegde (bijv. 'ICT-nieuws 20 december:') wordt eerst verwijderd."""
    text = _TITLE_PREFIX_RE.sub("", text).strip() or "ICT-nieuws"
    return f"{title_prefix(settings, day)}: {text}"


_WS_RE = re.compile(r"\s+")


def _t(text: str) -> str:
    """Tekst escapen en alle witruimte (ook regeleinden) tot één spatie maken.

    Geen regeleinden in de HTML: de webserver-firewall (ModSecurity) ziet
    bijv. "Bpost stil⏎" aan voor een verborgen HTTP-verzoek ("POST ...") en
    blokkeert dan het hele bericht met een 403.
    """
    return escape(_WS_RE.sub(" ", text or "").strip())


def _safe_url(url: str) -> str | None:
    return url if urlsplit(url).scheme in ("http", "https") else None


def _links(o: Onderwerp) -> str:
    links = []
    for b in o.bronlinks:
        url = _safe_url(b.url)
        if url is None:
            continue
        links.append(
            f'<a href="{escape(url, quote=True)}" target="_blank" '
            f'rel="noopener noreferrer">{_t(b.naam)}</a>'
        )
    return " · ".join(links)


def _toc(entries: list[tuple[str, str]]) -> str:
    items = "".join(f'<li><a href="#{a}">{_t(t)}</a></li>' for a, t in entries)
    return (f'<div class="inhoudsopgave"><p><strong>In dit bericht</strong></p>'
            f"<ul>{items}</ul></div>")


def render_html(s: Samenvatting, settings: Settings | None = None) -> str:
    """Body-HTML voor een WordPress-bericht (titel gaat apart naar de API).

    daily: elk onderwerp een <h2> met tekst en bronnen.
    weekly: de eerste `weekly_highlights` onderwerpen zo, de rest kort in een
    lijst onder "Verder in het nieuws".
    """
    settings = settings or Settings()
    layout = settings.layout
    weekly = settings.frequency == "weekly"
    highlights = s.onderwerpen[: layout.weekly_highlights] if weekly else s.onderwerpen
    rest = s.onderwerpen[layout.weekly_highlights:] if weekly else []

    body: list[str] = []
    toc: list[tuple[str, str]] = []
    for n, o in enumerate(highlights, 1):
        anchor = f"onderwerp-{n}"
        toc.append((anchor, o.kop))
        body.append(f'<h2 id="{anchor}">{_t(o.kop)}</h2>')
        body.append(f"<p>{_t(o.samenvatting)}</p>")
        links = _links(o)
        if links:
            body.append(f'<p class="bronnen"><em>Bronnen:</em> {links}</p>')
    if rest:
        toc.append(("verder-in-het-nieuws", "Verder in het nieuws"))
        body.append('<h2 id="verder-in-het-nieuws">Verder in het nieuws</h2>')
        body.append('<ul class="verder-in-het-nieuws">')
        for o in rest:
            links = _links(o)
            # Geen haakjes rond de links: '<span ...>(<a href' blokkeert de firewall.
            bron = f' <span class="bronnen">— {links}</span>' if links else ""
            body.append(f"<li><strong>{_t(o.kop)}</strong>: {_t(o.samenvatting)}{bron}</li>")
        body.append("</ul>")

    parts = [f"<p>{_t(s.inleiding)}</p>"]
    if layout.toc and len(s.onderwerpen) >= layout.toc_min_topics:
        parts.append(_toc(toc))
    return "".join(parts + body)


def render_document(s: Samenvatting, settings: Settings | None = None) -> str:
    """Volledig HTML-document voor --dry-run-uitvoer."""
    return (
        "<!DOCTYPE html>\n<html lang=\"nl\">\n<head>\n<meta charset=\"utf-8\">\n"
        f"<title>{escape(s.titel)}</title>\n</head>\n<body>\n"
        f"<h1>{escape(s.titel)}</h1>\n"
        + render_html(s, settings)
        + f"\n<p><small>Tags: {escape(', '.join(s.tags))}</small></p>\n"
        "</body>\n</html>\n"
    )
