"""Samenvatten en vertalen met de Claude API."""

from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path

import anthropic
from pydantic import ValidationError

from .config import Settings
from .models import Cluster, Samenvatting

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
PERIODE = {"daily": "dagelijks", "weekly": "wekelijks"}


class SummarizeError(Exception):
    """Claude gaf geen bruikbaar antwoord."""


class InvalidResponse(Exception):
    """Antwoord is geen geldige JSON of voldoet niet aan het schema."""


def build_system_prompt(template: str, settings: Settings) -> str:
    terms = ", ".join(settings.keep_english_terms) or "(geen)"
    return (
        template.replace("{{KEEP_ENGLISH_TERMS}}", terms)
        .replace("{{PERIODE}}", PERIODE[settings.frequency])
    )


def build_user_message(clusters: list[Cluster], settings: Settings, today: date) -> str:
    payload = []
    for n, c in enumerate(clusters, 1):
        payload.append(
            {
                "onderwerp": n,
                "items": [
                    {
                        "bron": i.source,
                        "titel": i.title,
                        "url": i.url,
                        "beschrijving": i.summary,
                        "gepubliceerd": i.published.isoformat(timespec="minutes"),
                    }
                    for i in c.items
                ],
            }
        )
    return (
        f"Datum: {today.isoformat()}\n"
        f"Soort overzicht: {PERIODE[settings.frequency]}\n"
        f"Aantal onderwerpen: {len(clusters)}\n\n"
        "Nieuwsitems (JSON):\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )


def _response_text(response) -> str:
    if response.stop_reason == "refusal":
        details = getattr(response, "stop_details", None)
        category = getattr(details, "category", None) if details else None
        raise SummarizeError(f"Claude weigerde het verzoek (categorie: {category})")
    if response.stop_reason == "max_tokens":
        raise InvalidResponse("antwoord afgekapt (max_tokens bereikt)")
    text = "".join(b.text for b in response.content if getattr(b, "type", None) == "text")
    if not text.strip():
        raise InvalidResponse("leeg antwoord")
    return text


def parse_and_check(text: str, allowed_urls: set[str]) -> Samenvatting:
    """Valideer JSON tegen het schema en verwijder verzonnen bronlinks."""
    try:
        result = Samenvatting.model_validate_json(text)
    except ValidationError as exc:
        raise InvalidResponse(f"ongeldige JSON: {exc.error_count()} fout(en): {exc}") from exc

    kept = []
    for onderwerp in result.onderwerpen:
        valid = [b for b in onderwerp.bronlinks if b.url in allowed_urls]
        dropped = len(onderwerp.bronlinks) - len(valid)
        if dropped:
            log.warning("%d onbekende bronlink(s) verwijderd bij '%s'", dropped, onderwerp.kop)
        if not valid:
            log.warning("Onderwerp '%s' zonder geldige bron weggelaten", onderwerp.kop)
            continue
        onderwerp.bronlinks = valid
        kept.append(onderwerp)
    if not kept:
        raise InvalidResponse("geen onderwerpen met geldige bronlinks")
    result.onderwerpen = kept
    return result


def summarize(
    clusters: list[Cluster],
    settings: Settings,
    client: anthropic.Anthropic,
    today: date | None = None,
) -> Samenvatting:
    if not clusters:
        raise SummarizeError("geen onderwerpen om samen te vatten")

    template = Path(settings.paths.prompt).read_text(encoding="utf-8")
    system = build_system_prompt(template, settings)
    user = build_user_message(clusters, settings, today or date.today())
    allowed_urls = {u for c in clusters for u in c.urls}

    params: dict = {
        "model": settings.claude.model,
        "max_tokens": settings.claude.max_tokens,
        "system": system,
        "output_config": {
            "effort": settings.claude.effort,
            "format": {
                "type": "json_schema",
                "schema": anthropic.transform_schema(Samenvatting),
            },
        },
    }
    if settings.claude.fallbacks:
        params["betas"] = [FALLBACK_BETA]
        params["fallbacks"] = "default"

    last_error: Exception | None = None
    for attempt in (1, 2):
        content = user
        if last_error is not None:
            content += (
                f"\n\nLet op: je vorige antwoord was ongeldig ({last_error}). "
                "Geef uitsluitend geldige JSON volgens het schema."
            )
        log.info("Claude-aanroep (poging %d, model %s)", attempt, settings.claude.model)
        response = client.beta.messages.create(
            messages=[{"role": "user", "content": content}], **params
        )
        usage = getattr(response, "usage", None)
        if usage is not None:
            log.info(
                "Tokens: %s in, %s uit",
                getattr(usage, "input_tokens", "?"), getattr(usage, "output_tokens", "?"),
            )
        try:
            result = parse_and_check(_response_text(response), allowed_urls)
            log.info("Samenvatting ontvangen: %d onderwerpen", len(result.onderwerpen))
            return result
        except InvalidResponse as exc:
            log.warning("Ongeldig antwoord van Claude (poging %d): %s", attempt, exc)
            last_error = exc
    raise SummarizeError(f"Geen geldig antwoord na 2 pogingen: {last_error}")


def make_client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key)
