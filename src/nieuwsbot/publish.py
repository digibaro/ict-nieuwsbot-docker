"""Publiceren via de WordPress REST API (applicatiewachtwoord, basic auth)."""

from __future__ import annotations

import html
import logging
import mimetypes
from datetime import date
from pathlib import Path
from dataclasses import dataclass, field

import httpx

from .config import Secrets, Settings
from .models import Samenvatting

log = logging.getLogger(__name__)


class PublishError(Exception):
    """WordPress weigerde of was onbereikbaar."""


@dataclass
class PreparedTerms:
    """Vooraf opgezochte/aangemaakte categorie en vaste tags uit de config."""

    category_ids: list[int] = field(default_factory=list)
    tag_ids: dict[str, int] = field(default_factory=dict)  # casefold(naam) -> id


class WordPressClient:
    def __init__(self, base_url: str, user: str, app_password: str,
                 timeout: float = 30, transport: httpx.BaseTransport | None = None):
        self.http = httpx.Client(
            base_url=base_url.rstrip("/") + "/wp-json/wp/v2",
            auth=(user, app_password),
            timeout=timeout,
            transport=transport,
            headers={"Accept": "application/json"},
        )

    def close(self) -> None:
        self.http.close()

    def __enter__(self) -> "WordPressClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _request(self, method: str, path: str, *, auth_errors: bool = True,
                 **kw) -> httpx.Response:
        try:
            resp = self.http.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise PublishError(f"WordPress onbereikbaar ({method} {path}): {exc}") from exc
        if auth_errors and resp.status_code == 403 and not _json(resp).get("code"):
            raise PublishError(
                f"Verzoek geblokkeerd door de firewall van de webserver (403 zonder "
                f"WordPress-foutcode) bij {method} {path}. Dit is geen inlogprobleem: "
                "een beveiligingsregel (bijv. ModSecurity) keurt de inhoud af."
            )
        if auth_errors and resp.status_code in (401, 403):
            raise PublishError(
                f"WordPress weigert toegang ({resp.status_code}{_wp_error(resp)}) bij "
                f"{method} {path}: controleer WP_USER en WP_APP_PASSWORD (een "
                "applicatiewachtwoord heeft 24 tekens) en de rechten van de gebruiker."
            )
        return resp

    def check_access(self, status: str) -> str:
        """Controleer inlog en rechten; geeft de gebruikersnaam terug."""
        resp = self._request("GET", "/users/me", params={"context": "edit"})
        if resp.status_code != 200:
            raise PublishError(
                f"Inlogcontrole mislukt: {resp.status_code}{_wp_error(resp)}"
            )
        me = _json(resp)
        caps = me.get("capabilities") or {}
        needed = "publish_posts" if status == "publish" else "edit_posts"
        if not caps.get(needed):
            raise PublishError(
                f"WordPress-gebruiker '{me.get('slug', '?')}' mist het recht '{needed}' "
                f"dat nodig is voor status '{status}'."
            )
        return str(me.get("slug") or me.get("name") or "?")

    def _find_or_create_term(self, taxonomy: str, name: str) -> int:
        resp = self._request("GET", f"/{taxonomy}", params={"search": name, "per_page": 100})
        if resp.status_code != 200:
            raise PublishError(f"Zoeken in {taxonomy} mislukt: {resp.status_code} {resp.text[:200]}")
        for term in resp.json():
            if html.unescape(term.get("name", "")).casefold() == name.casefold():
                return int(term["id"])

        resp = self._request("POST", f"/{taxonomy}", json={"name": name}, auth_errors=False)
        if resp.status_code == 403:
            label = "categorie" if taxonomy == "categories" else "tag"
            raise PublishError(
                f"WordPress-gebruiker mag {label} '{name}' niet aanmaken"
                f"{_wp_error(resp)}. Maak '{name}' handmatig aan in WordPress, of geef "
                "de gebruiker de rol Redacteur."
            )
        if resp.status_code == 401:
            raise PublishError(f"WordPress weigert toegang (401{_wp_error(resp)})")
        if resp.status_code in (200, 201):
            log.info("%s '%s' aangemaakt", taxonomy, name)
            return int(resp.json()["id"])
        # Bestaat al (bijv. andere schrijfwijze/slug): WordPress geeft het id mee.
        body = _json(resp)
        if body.get("code") == "term_exists":
            return int(body["data"]["term_id"])
        raise PublishError(
            f"Aanmaken van {taxonomy} '{name}' mislukt: {resp.status_code} {resp.text[:200]}"
        )

    def category_id(self, name: str) -> int:
        return self._find_or_create_term("categories", name)

    def tag_id(self, name: str) -> int:
        return self._find_or_create_term("tags", name)

    def upload_media(self, path: Path) -> dict:
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        resp = self._request(
            "POST", "/media", content=path.read_bytes(),
            headers={"Content-Type": mime,
                     "Content-Disposition": f'attachment; filename="{path.name}"'},
        )
        if resp.status_code not in (200, 201):
            raise PublishError(f"Uploaden mislukt: {resp.status_code}{_wp_error(resp)}")
        return resp.json()

    def create_post(self, title: str, content: str, status: str,
                    categories: list[int], tags: list[int],
                    extra: dict | None = None) -> dict:
        payload = {"title": title, "content": content, "status": status, **(extra or {})}
        if categories:
            payload["categories"] = categories
        if tags:
            payload["tags"] = tags
        resp = self._request("POST", "/posts", json=payload)
        if resp.status_code not in (200, 201):
            raise PublishError(f"Bericht plaatsen mislukt: {resp.status_code} {resp.text[:300]}")
        return resp.json()


def _json(resp: httpx.Response) -> dict:
    try:
        data = resp.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _wp_error(resp: httpx.Response) -> str:
    """WordPress-foutcode en -melding, bijv. ', incorrect_password: ...'."""
    body = _json(resp)
    code, message = body.get("code"), body.get("message")
    if not code:
        return ""
    return f", {code}: {html.unescape(str(message or ''))[:200]}".rstrip(": ")


def _client(settings: Settings, secrets: Secrets,
            transport: httpx.BaseTransport | None) -> WordPressClient:
    secrets.require("wp_url", "wp_user", "wp_app_password")
    return WordPressClient(
        str(secrets.wp_url), secrets.wp_user,
        secrets.wp_app_password.get_secret_value(),
        timeout=settings.wordpress.timeout_seconds, transport=transport,
    )


def verify_access(
    settings: Settings, secrets: Secrets, transport: httpx.BaseTransport | None = None
) -> PreparedTerms:
    """Controleer vooraf inlog en rechten, en regel de categorie en vaste tags.

    Gebeurt vóór de Claude-call, zodat een rechtenprobleem geen tokens kost.
    """
    wp = settings.wordpress
    with _client(settings, secrets, transport) as client:
        user = client.check_access(wp.status)
        log.info("WordPress-inlog in orde (gebruiker %s)", user)
        prepared = PreparedTerms()
        if wp.category:
            prepared.category_ids.append(client.category_id(wp.category))
        for tag in merge_tags(wp.tags, []):
            prepared.tag_ids[tag.casefold()] = client.tag_id(tag)
    log.info("Categorie en %d vaste tag(s) gereed", len(prepared.tag_ids))
    return prepared


FREQ_SLUG = {"daily": "dagelijks", "weekly": "weekoverzicht"}


def make_slug(settings: Settings, day: date) -> str:
    return f"{settings.wordpress.slug_prefix}-{FREQ_SLUG[settings.frequency]}-{day.isoformat()}"


def post_extras(summary: Samenvatting, settings: Settings, day: date) -> dict:
    """Extra velden voor de post: slug, uittreksel en uitgelichte afbeelding."""
    wp = settings.wordpress
    extra: dict = {"slug": make_slug(settings, day)}
    if wp.excerpt:
        extra["excerpt"] = summary.inleiding
    if wp.featured_media:
        extra["featured_media"] = wp.featured_media
    return extra


def upload_media(path: Path, settings: Settings, secrets: Secrets,
                 transport: httpx.BaseTransport | None = None) -> dict:
    if not path.is_file():
        raise PublishError(f"Bestand niet gevonden: {path}")
    with _client(settings, secrets, transport) as client:
        media = client.upload_media(path)
    return {"id": media.get("id"), "url": media.get("source_url")}


def merge_tags(config_tags: list[str], claude_tags: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for t in [*config_tags, *claude_tags]:
        t = t.strip()
        if t and t.casefold() not in seen:
            seen.add(t.casefold())
            out.append(t)
    return out


def publish(
    summary: Samenvatting,
    content_html: str,
    settings: Settings,
    secrets: Secrets,
    transport: httpx.BaseTransport | None = None,
    prepared: PreparedTerms | None = None,
    day: date | None = None,
) -> dict:
    """Plaats het bericht; geeft {'id', 'link', 'status'} terug.

    Met `prepared` (uit verify_access) worden categorie en vaste tags niet
    opnieuw opgezocht; alleen de tags van Claude.
    """
    wp = settings.wordpress
    with _client(settings, secrets, transport) as client:
        if prepared is None:
            categories = [client.category_id(wp.category)] if wp.category else []
            known: dict[str, int] = {}
        else:
            categories = list(prepared.category_ids)
            known = prepared.tag_ids
        tags = [
            known[t.casefold()] if t.casefold() in known else client.tag_id(t)
            for t in merge_tags(wp.tags, summary.tags)
        ]
        extra = post_extras(summary, settings, day or date.today())
        post = client.create_post(summary.titel, content_html, wp.status, categories, tags, extra)
    result = {"id": post.get("id"), "link": post.get("link"), "status": post.get("status")}
    log.info("Bericht geplaatst: id=%s status=%s %s", result["id"], result["status"], result["link"])
    return result
