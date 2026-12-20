import base64
import html
import json

import httpx
import pytest

from nieuwsbot.config import ConfigError, Secrets, Settings
from nieuwsbot.models import Samenvatting
from nieuwsbot.publish import PublishError, PreparedTerms, merge_tags, publish, verify_access

def wp_settings() -> Settings:
    s = Settings()
    s.wordpress.category = "ICT-nieuws"
    s.wordpress.tags = ["ICT", "nieuws"]
    return s


SECRETS = Secrets(
    wp_url="https://wp.example.nl", wp_user="bot", wp_app_password="abcd efgh ijkl"
)


class FakeWordPress:
    """Minimale nabootsing van /wp-json/wp/v2 voor categorieën, tags en posts."""

    def __init__(self):
        self.terms = {
            "categories": [{"id": 5, "name": "ICT-nieuws"}],
            "tags": [{"id": 11, "name": "ICT"}, {"id": 12, "name": "Security &amp; Privacy"}],
        }
        self.caps = {"edit_posts": True, "publish_posts": True}
        self.can_create_terms = True
        self.uploads = []
        self.next_id = 100
        self.posts = []
        self.requests = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        expected = "Basic " + base64.b64encode(b"bot:abcd efgh ijkl").decode()
        if request.headers.get("authorization") != expected:
            return httpx.Response(401, json={
                "code": "incorrect_password",
                "message": "The provided password is an invalid application password.",
            })
        path = request.url.path.removeprefix("/wp-json/wp/v2/")
        if path == "users/me":
            return httpx.Response(200, json={"slug": "bot", "capabilities": self.caps})
        if path in self.terms and request.method == "GET":
            q = request.url.params.get("search", "").lower()
            return httpx.Response(
                200, json=[t for t in self.terms[path] if q in html.unescape(t["name"]).lower()]
            )
        if path in self.terms and request.method == "POST":
            if not self.can_create_terms:
                return httpx.Response(403, json={
                    "code": "rest_cannot_create",
                    "message": "Sorry, you are not allowed to create terms in this taxonomy.",
                })
            name = json.loads(request.content)["name"]
            self.next_id += 1
            self.terms[path].append({"id": self.next_id, "name": name})
            return httpx.Response(201, json={"id": self.next_id, "name": name})
        if path == "media" and request.method == "POST":
            self.uploads.append(request)
            return httpx.Response(201, json={"id": 555, "source_url": "https://wp/img.jpg"})
        if path == "posts" and request.method == "POST":
            body = json.loads(request.content)
            self.posts.append(body)
            return httpx.Response(201, json={"id": 999, "status": body["status"],
                                             "link": "https://wp.example.nl/?p=999"})
        return httpx.Response(404)


def summary(tags=("security", "Security & Privacy", "ict")):
    return Samenvatting(
        titel="ICT-nieuws", inleiding="Inleiding",
        onderwerpen=[{"kop": "K", "samenvatting": "S",
                      "bronlinks": [{"naam": "A", "url": "https://a/1"}]}],
        tags=list(tags),
    )


def test_publish_finds_and_creates_terms():
    wp = FakeWordPress()
    result = publish(summary(), "<p>x</p>", wp_settings(), SECRETS,
                     transport=httpx.MockTransport(wp.handler))
    assert result == {"id": 999, "status": "draft", "link": "https://wp.example.nl/?p=999"}
    post = wp.posts[0]
    assert post["status"] == "draft"
    assert post["title"] == "ICT-nieuws"
    assert post["content"] == "<p>x</p>"
    assert post["categories"] == [5]                       # bestaande categorie
    tag_names = {t["id"]: t["name"] for t in wp.terms["tags"]}
    assert [tag_names[i] for i in post["tags"]] == [
        "ICT", "nieuws", "security", "Security &amp; Privacy"
    ]
    # 'ICT' bestond al (11), 'Security & Privacy' ook (12, HTML-escaped naam)
    assert 11 in post["tags"] and 12 in post["tags"]
    assert all(r.url.path.startswith("/wp-json/wp/v2/") for r in wp.requests)


def test_creates_missing_category():
    wp = FakeWordPress()
    s = wp_settings()
    s.wordpress.category = "Nieuwe categorie"
    publish(summary(), "<p>x</p>", s, SECRETS, transport=httpx.MockTransport(wp.handler))
    assert wp.terms["categories"][-1]["name"] == "Nieuwe categorie"
    assert wp.posts[0]["categories"] == [wp.terms["categories"][-1]["id"]]


def test_status_from_config():
    wp = FakeWordPress()
    s = Settings()
    s.wordpress.status = "publish"
    publish(summary(), "<p>x</p>", s, SECRETS, transport=httpx.MockTransport(wp.handler))
    assert wp.posts[0]["status"] == "publish"


def test_term_exists_response():
    def handler(request):
        path = request.url.path
        if path.endswith("/tags") and request.method == "GET":
            return httpx.Response(200, json=[])
        if path.endswith("/tags") and request.method == "POST":
            return httpx.Response(400, json={"code": "term_exists", "data": {"term_id": 77}})
        if path.endswith("/posts"):
            return httpx.Response(201, json={"id": 1, "status": "draft", "link": "x"})
        return httpx.Response(200, json=[{"id": 5, "name": "ICT-nieuws"}])

    s = Settings()
    s.wordpress.tags = ["dubbel"]
    publish(summary(tags=()), "<p/>", s, SECRETS, transport=httpx.MockTransport(handler))


def test_auth_error_is_clear():
    bad = Secrets(wp_url="https://wp.example.nl", wp_user="bot", wp_app_password="fout")
    wp = FakeWordPress()
    with pytest.raises(PublishError, match="401, incorrect_password: The provided") as exc:
        publish(summary(), "<p/>", Settings(), bad, transport=httpx.MockTransport(wp.handler))
    assert "fout" not in str(exc.value).replace("WP_APP_PASSWORD", "")


def test_post_failure():
    def handler(request):
        if request.url.path.endswith("/posts"):
            return httpx.Response(500, text="kapot")
        if request.method == "GET":
            return httpx.Response(200, json=[{"id": 1, "name": "ICT-nieuws"},
                                             {"id": 2, "name": "ICT"},
                                             {"id": 3, "name": "nieuws"}])
        return httpx.Response(201, json={"id": 9})

    with pytest.raises(PublishError, match="500"):
        publish(summary(tags=()), "<p/>", Settings(), SECRETS,
                transport=httpx.MockTransport(handler))


def test_missing_secrets():
    with pytest.raises(ConfigError, match="WP_URL"):
        publish(summary(), "<p/>", Settings(), Secrets())


def test_merge_tags():
    assert merge_tags(["ICT", "nieuws"], ["ict", "Cloud", " ", "cloud"]) == ["ICT", "nieuws", "Cloud"]


def test_verify_access_ok():
    wp = FakeWordPress()
    verify_access(wp_settings(), SECRETS, transport=httpx.MockTransport(wp.handler))
    assert wp.requests[0].url.path == "/wp-json/wp/v2/users/me"
    assert wp.requests[0].url.params["context"] == "edit"


def test_verify_access_bad_password():
    bad = Secrets(wp_url="https://wp.example.nl", wp_user="bot", wp_app_password="fout")
    with pytest.raises(PublishError, match="incorrect_password"):
        verify_access(wp_settings(), bad,
                      transport=httpx.MockTransport(FakeWordPress().handler))


def test_verify_access_missing_capability():
    wp = FakeWordPress()
    wp.caps = {"edit_posts": True, "publish_posts": False}
    s = wp_settings()
    verify_access(s, SECRETS, transport=httpx.MockTransport(wp.handler))  # draft mag
    s.wordpress.status = "publish"
    with pytest.raises(PublishError, match="publish_posts"):
        verify_access(s, SECRETS, transport=httpx.MockTransport(wp.handler))


def test_verify_access_prepares_terms():
    wp = FakeWordPress()
    prepared = verify_access(wp_settings(), SECRETS, transport=httpx.MockTransport(wp.handler))
    assert prepared.category_ids == [5]                  # bestaande categorie
    assert prepared.tag_ids["ict"] == 11                 # bestaande tag
    assert "nieuws" in prepared.tag_ids                  # aangemaakt
    assert any(t["name"] == "nieuws" for t in wp.terms["tags"])


def test_verify_access_author_cannot_create_category():
    wp = FakeWordPress()
    wp.can_create_terms = False
    s = wp_settings()
    s.wordpress.category = "Bestaat niet"
    with pytest.raises(PublishError, match="categorie 'Bestaat niet' niet aanmaken.*Redacteur"):
        verify_access(s, SECRETS, transport=httpx.MockTransport(wp.handler))


def test_publish_with_prepared_skips_config_lookups():
    wp = FakeWordPress()
    prepared = PreparedTerms(category_ids=[5], tag_ids={"ict": 11, "nieuws": 50})
    publish(summary(tags=("ict",)), "<p/>", wp_settings(), SECRETS,
            transport=httpx.MockTransport(wp.handler), prepared=prepared)
    assert [r.method for r in wp.requests] == ["POST"]   # alleen de post zelf
    assert wp.posts[0]["categories"] == [5]
    assert wp.posts[0]["tags"] == [11, 50]


def test_post_has_slug_excerpt_and_featured_media():
    from datetime import date
    wp = FakeWordPress()
    s = wp_settings()
    s.wordpress.featured_media = 555
    publish(summary(), "<p/>", s, SECRETS, transport=httpx.MockTransport(wp.handler),
            day=date(2026, 12, 21))
    post = wp.posts[0]
    assert post["slug"] == "ict-nieuws-dagelijks-2026-12-21"
    assert post["excerpt"] == "Inleiding"
    assert post["featured_media"] == 555


def test_weekly_slug_and_no_extras():
    from datetime import date
    wp = FakeWordPress()
    s = wp_settings()
    s.frequency = "weekly"
    s.wordpress.excerpt = False
    publish(summary(), "<p/>", s, SECRETS, transport=httpx.MockTransport(wp.handler),
            day=date(2026, 12, 21))
    post = wp.posts[0]
    assert post["slug"] == "ict-nieuws-weekoverzicht-2026-12-21"
    assert "excerpt" not in post and "featured_media" not in post


def test_upload_media(tmp_path):
    from nieuwsbot.publish import upload_media
    img = tmp_path / "logo.png"
    img.write_bytes(b"\x89PNG fake")
    wp = FakeWordPress()
    media = upload_media(img, wp_settings(), SECRETS, transport=httpx.MockTransport(wp.handler))
    assert media == {"id": 555, "url": "https://wp/img.jpg"}
    req = wp.uploads[0]
    assert req.headers["content-type"] == "image/png"
    assert 'filename="logo.png"' in req.headers["content-disposition"]
    assert req.content == b"\x89PNG fake"


def test_upload_media_missing_file(tmp_path):
    from nieuwsbot.publish import upload_media
    with pytest.raises(PublishError, match="niet gevonden"):
        upload_media(tmp_path / "nee.png", wp_settings(), SECRETS)


def test_waf_403_has_clear_message():
    def handler(request):
        if request.url.path.endswith("/posts"):
            return httpx.Response(403, text="<html>ERROR 403 - Forbidden! Powered by ISPConfig</html>")
        if request.method == "GET":
            return httpx.Response(200, json=[{"id": 1, "name": "ICT-nieuws"},
                                             {"id": 2, "name": "ICT"}, {"id": 3, "name": "nieuws"}])
        return httpx.Response(201, json={"id": 9})

    with pytest.raises(PublishError, match="firewall van de webserver") as exc:
        publish(summary(tags=()), "<p/>", wp_settings(), SECRETS,
                transport=httpx.MockTransport(handler))
    assert "WP_APP_PASSWORD" not in str(exc.value)
