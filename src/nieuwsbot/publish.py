"""Publiceren via de WordPress REST API (applicatiewachtwoord, basic auth)."""

from __future__ import annotations

import html
import logging

import httpx

from .config import Secrets, Settings
from .models import Samenvatting

log = logging.getLogger(__name__)


class PublishError(Exception):
    """WordPress weigerde of was onbereikbaar."""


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

    def _request(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            resp = self.http.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise PublishError(f"WordPress onbereikbaar ({method} {path}): {exc}") from exc
        if resp.status_code in (401, 403):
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

        resp = self._request("POST", f"/{taxonomy}", json={"name": name})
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

    def create_post(self, title: str, content: str, status: str,
                    categories: list[int], tags: list[int]) -> dict:
        payload = {"title": title, "content": content, "status": status}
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
) -> None:
    """Controleer vooraf of de bot kan inloggen en mag plaatsen."""
    with _client(settings, secrets, transport) as client:
        user = client.check_access(settings.wordpress.status)
    log.info("WordPress-inlog in orde (gebruiker %s)", user)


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
) -> dict:
    """Plaats het bericht; geeft {'id', 'link', 'status'} terug."""
    wp = settings.wordpress
    with _client(settings, secrets, transport) as client:
        categories = [client.category_id(wp.category)] if wp.category else []
        tags = [client.tag_id(t) for t in merge_tags(wp.tags, summary.tags)]
        post = client.create_post(summary.titel, content_html, wp.status, categories, tags)
    result = {"id": post.get("id"), "link": post.get("link"), "status": post.get("status")}
    log.info("Bericht geplaatst: id=%s status=%s %s", result["id"], result["status"], result["link"])
    return result
