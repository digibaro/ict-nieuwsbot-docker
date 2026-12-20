"""Dubbel nieuws herkennen met Claude op basis van titels (ook over talen heen).

Optionele stap tussen de fuzzy match en het scoren. Mislukt hij, dan gaat de
run verder met alleen de fuzzy-groepen.
"""

from __future__ import annotations

import logging
from pathlib import Path

import anthropic
from pydantic import BaseModel, ConfigDict, ValidationError

from .config import Settings
from .models import Cluster
from .summarize import FALLBACK_BETA

log = logging.getLogger(__name__)


class TitelGroepen(BaseModel):
    model_config = ConfigDict(extra="forbid")

    groepen: list[list[int]]


def build_user_message(clusters: list[Cluster]) -> str:
    lines = []
    for n, c in enumerate(clusters, 1):
        for item in c.items:
            lines.append(f"{n} | {item.source} | {item.title}")
    return "Artikelen (nummer | bron | titel):\n" + "\n".join(lines)


def parse_groups(text: str, count: int) -> list[list[int]]:
    """Valideer en schoon op: geldige nummers, elk hooguit één keer, groepen ≥ 2."""
    data = TitelGroepen.model_validate_json(text)
    seen: set[int] = set()
    groups: list[list[int]] = []
    for group in data.groepen:
        valid = []
        for n in group:
            if 1 <= n <= count and n not in seen:
                valid.append(n)
                seen.add(n)
        if len(valid) >= 2:
            groups.append(valid)
    return groups


def merge_clusters(clusters: list[Cluster], groups: list[list[int]]) -> list[Cluster]:
    """Voeg clusters per groep samen; volgorde: eerste voorkomen blijft staan."""
    leader = {}
    for group in groups:
        for n in group:
            leader[n] = group[0]
    merged: dict[int, Cluster] = {}
    out: list[Cluster] = []
    for n, c in enumerate(clusters, 1):
        lead = leader.get(n, n)
        if lead in merged:
            merged[lead].items.extend(c.items)
            continue
        new = Cluster(items=list(c.items))
        merged[lead] = new
        out.append(new)
    return out


def group_with_claude(
    clusters: list[Cluster], settings: Settings, client: anthropic.Anthropic
) -> list[Cluster]:
    cfg = settings.grouping
    if not cfg.enabled or len(clusters) < 2:
        return clusters

    try:
        template = Path(settings.paths.group_prompt).read_text(encoding="utf-8")
    except OSError as exc:
        log.warning("Groeperingsprompt niet leesbaar, verder met fuzzy-groepen: %s", exc)
        return clusters
    params: dict = {
        "model": cfg.model or settings.claude.model,
        "max_tokens": cfg.max_tokens,
        "system": template,
        "messages": [{"role": "user", "content": build_user_message(clusters)}],
        "output_config": {
            "effort": cfg.effort,
            "format": {
                "type": "json_schema",
                "schema": anthropic.transform_schema(TitelGroepen),
            },
        },
    }
    if settings.claude.fallbacks:
        params["betas"] = [FALLBACK_BETA]
        params["fallbacks"] = "default"

    log.info("Claude-groepering van %d onderwerpen (model %s)", len(clusters), params["model"])
    try:
        # Een lange lijst titels over hacks en lekken wordt soms ten onrechte
        # geweigerd; dat is meestal incidenteel, dus bij een weigering één keer
        # opnieuw proberen.
        for attempt in (1, 2):
            response = client.beta.messages.create(**params)
            if response.stop_reason != "refusal":
                break
            details = getattr(response, "stop_details", None)
            log.warning(
                "Claude weigerde de groepering (poging %d, categorie %s)",
                attempt, getattr(details, "category", None) if details else None,
            )
        if response.stop_reason in ("refusal", "max_tokens"):
            raise ValueError(f"stop_reason={response.stop_reason}")
        text = "".join(b.text for b in response.content if getattr(b, "type", None) == "text")
        groups = parse_groups(text, len(clusters))
    except (anthropic.APIError, ValidationError, ValueError) as exc:
        log.warning("Claude-groepering mislukt, verder met fuzzy-groepen: %s", exc)
        return clusters

    usage = getattr(response, "usage", None)
    if usage is not None:
        log.info(
            "Groepering tokens: %s in, %s uit",
            getattr(usage, "input_tokens", "?"), getattr(usage, "output_tokens", "?"),
        )
    result = merge_clusters(clusters, groups)
    for g in groups:
        log.info("Samengevoegd: %s", " + ".join(
            f"{i.source}: {i.title[:50]}" for n in g for i in clusters[n - 1].items
        ))
    log.info("Groepering: %d groepen, %d -> %d onderwerpen", len(groups), len(clusters), len(result))
    return result
