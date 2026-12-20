"""CLI: nieuwsbot run [--dry-run] [--frequency daily|weekly]."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

from . import fetch, group, publish, render, select, summarize
from .config import ConfigError, Secrets, Settings, load_secrets, load_settings
from .logging_setup import setup_logging
from .store import Store

log = logging.getLogger("nieuwsbot")

EXIT_OK, EXIT_FAIL, EXIT_CONFIG = 0, 1, 2


def run(
    settings: Settings,
    secrets: Secrets,
    dry_run: bool = False,
    *,
    anthropic_client=None,
    feed_client: httpx.Client | None = None,
    wp_transport: httpx.BaseTransport | None = None,
    now: datetime | None = None,
) -> dict:
    """Voer de pijplijn één keer uit. Geeft een samenvatting van de run terug."""
    now = now or datetime.now(timezone.utc)
    with Store(settings.paths.database) as store:
        run_id = store.start_run(settings.frequency, dry_run)
        log.info("Run %d gestart (%s%s)", run_id, settings.frequency, ", dry-run" if dry_run else "")
        try:
            prepared = None
            if not dry_run:
                # Vóór ophalen en de (betaalde) Claude-call: kan de bot wel posten,
                # en bestaan categorie en vaste tags (of mogen ze worden aangemaakt)?
                prepared = publish.verify_access(settings, secrets, transport=wp_transport)
            items = fetch.fetch_all(settings, client=feed_client, now=now)
            known = store.known_urls((i.url for i in items), settings.frequency)
            client = anthropic_client or summarize.make_client(
                secrets.anthropic_api_key.get_secret_value()
            )
            grouper = (
                (lambda cs: group.group_with_claude(cs, settings, client))
                if settings.grouping.enabled else None
            )
            clusters = select.select_items(items, known, settings, grouper=grouper)
            if not clusters:
                log.info("Geen nieuwe onderwerpen; niets te doen")
                store.finish_run(run_id, "no_items", item_count=0)
                return {"run_id": run_id, "status": "no_items"}

            result = summarize.summarize(clusters, settings, client, today=now.date())
            body = render.render_html(result)

            if dry_run:
                out = _save_html(result, settings, now)
                log.info("Dry-run: HTML geschreven naar %s (niets gepost)", out)
                store.finish_run(run_id, "dry_run", item_count=len(result.onderwerpen))
                return {"run_id": run_id, "status": "dry_run", "output": str(out)}

            try:
                post = publish.publish(result, body, settings, secrets,
                                       transport=wp_transport, prepared=prepared)
            except Exception:
                # De samenvatting is betaald: bewaren zodat hij niet verloren gaat.
                out = _save_html(result, settings, now, suffix="-niet-gepubliceerd")
                log.warning("Publiceren mislukt; HTML bewaard in %s", out)
                raise
            # Pas na geslaagde publicatie als verwerkt markeren.
            store.mark_processed(used_items(clusters, result), run_id)
            store.finish_run(
                run_id, "success", item_count=len(result.onderwerpen), wp_post_id=post["id"]
            )
            return {"run_id": run_id, "status": "success", "post": post}
        except Exception as exc:
            store.finish_run(run_id, "failed", error=f"{type(exc).__name__}: {exc}")
            raise


def used_items(clusters, result) -> list[tuple[str, str]]:
    """(url, titel) van alle items uit kandidaten die Claude heeft gebruikt.

    Kandidaten die Claude niet koos, worden niet gemarkeerd en kunnen bij een
    volgende run opnieuw meedoen (zolang ze binnen het lookback-venster vallen).
    """
    used_urls = {b.url for o in result.onderwerpen for b in o.bronlinks}
    return [
        (i.url, i.title)
        for c in clusters
        if used_urls.intersection(c.urls)
        for i in c.items
    ]


def _save_html(result, settings: Settings, now: datetime, suffix: str = "") -> Path:
    out_dir = settings.paths.output
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{now:%Y-%m-%d}-{settings.frequency}{suffix}.html"
    out.write_text(render.render_document(result), encoding="utf-8")
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nieuwsbot", description="ICT-nieuws ophalen, samenvatten en op WordPress plaatsen."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run", help="Eén run uitvoeren")
    p_run.add_argument("--dry-run", action="store_true",
                       help="Niet posten; HTML naar output/ schrijven")
    p_run.add_argument("--frequency", choices=["daily", "weekly"],
                       help="Overschrijft frequency uit config.yaml")
    p_run.add_argument("--config-dir", type=Path, default=Path("config"),
                       help="Map met config.yaml en sources.yaml (standaard: config)")
    p_run.add_argument("--env-file", type=Path, default=Path(".env"),
                       help="Pad naar .env (standaard: .env)")
    p_run.add_argument("-v", "--verbose", action="store_true", help="Debug-logging")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings(args.config_dir, frequency=args.frequency)
        secrets = load_secrets(args.env_file)
        required = ["anthropic_api_key"]
        if not args.dry_run:
            required += ["wp_url", "wp_user", "wp_app_password"]
        secrets.require(*required)
    except ConfigError as exc:
        print(f"Configuratiefout: {exc}", file=sys.stderr)
        return EXIT_CONFIG

    secret_values = [
        s.get_secret_value()
        for s in (secrets.anthropic_api_key, secrets.wp_app_password)
        if s is not None
    ]
    setup_logging(settings.paths.logs, secret_values,
                  logging.DEBUG if args.verbose else logging.INFO)
    try:
        result = run(settings, secrets, dry_run=args.dry_run)
    except Exception as exc:  # noqa: BLE001 - nette melding + exitcode voor cron
        log.error("Run mislukt: %s: %s", type(exc).__name__, exc)
        log.debug("Details", exc_info=True)
        return EXIT_FAIL
    log.info("Run klaar: %s", result["status"])
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
