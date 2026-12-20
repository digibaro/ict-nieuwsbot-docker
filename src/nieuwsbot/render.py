"""Samenvatting omzetten naar WordPress-HTML."""

from __future__ import annotations

from html import escape
from urllib.parse import urlsplit

from .models import Samenvatting


def _safe_url(url: str) -> str | None:
    return url if urlsplit(url).scheme in ("http", "https") else None


def render_html(s: Samenvatting) -> str:
    """Body-HTML voor een WordPress-bericht (titel gaat apart naar de API)."""
    parts: list[str] = [f"<p>{escape(s.inleiding)}</p>"]
    for o in s.onderwerpen:
        parts.append(f"<h2>{escape(o.kop)}</h2>")
        parts.append(f"<p>{escape(o.samenvatting)}</p>")
        links = []
        for b in o.bronlinks:
            url = _safe_url(b.url)
            if url is None:
                continue
            links.append(
                f'<a href="{escape(url, quote=True)}" target="_blank" '
                f'rel="noopener noreferrer">{escape(b.naam)}</a>'
            )
        if links:
            parts.append(f'<p class="bronnen"><em>Bronnen:</em> {" · ".join(links)}</p>')
    return "\n".join(parts) + "\n"


def render_document(s: Samenvatting) -> str:
    """Volledig HTML-document voor --dry-run-uitvoer."""
    return (
        "<!DOCTYPE html>\n<html lang=\"nl\">\n<head>\n<meta charset=\"utf-8\">\n"
        f"<title>{escape(s.titel)}</title>\n</head>\n<body>\n"
        f"<h1>{escape(s.titel)}</h1>\n"
        + render_html(s)
        + f"<p><small>Tags: {escape(', '.join(s.tags))}</small></p>\n"
        "</body>\n</html>\n"
    )
