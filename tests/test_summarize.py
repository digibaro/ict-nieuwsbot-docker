import json
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from nieuwsbot.config import Paths, Settings
from nieuwsbot.models import Cluster, FeedItem
from nieuwsbot.summarize import (
    FALLBACK_BETA,
    SummarizeError,
    build_schema,
    build_system_prompt,
    filter_tags,
    summarize,
)

ROOT = Path(__file__).parent.parent
T = datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc)


def fi(source, title, url):
    return FeedItem(source=source, title=title, url=url, published=T, summary="tekst")


CLUSTERS = [
    Cluster(items=[fi("A", "Exchange zero-day", "https://a/1"),
                   fi("B", "Exchange zero-day patched", "https://b/1")]),
    Cluster(items=[fi("A", "Nvidia chip", "https://a/2")]),
]


def settings(**kw):
    return Settings(
        keep_english_terms=["cloud", "zero-day"],
        paths=Paths(prompt=ROOT / "prompts" / "samenvatting.md"),
        **kw,
    )


def text_response(text, stop_reason="end_turn"):
    return SimpleNamespace(
        stop_reason=stop_reason,
        content=[SimpleNamespace(type="thinking", thinking=""),
                 SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=100, output_tokens=50),
    )


class FakeClient:
    """Neemt de rol van anthropic.Anthropic over; geeft vooraf ingestelde antwoorden."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


@pytest.fixture
def good_json(fixtures_dir):
    return (fixtures_dir / "claude_antwoord.json").read_text(encoding="utf-8")


def test_success_single_call(good_json):
    client = FakeClient([text_response(good_json)])
    result = summarize(CLUSTERS, settings(), client, today=date(2026, 12, 20))
    assert len(client.calls) == 1
    assert result.titel.startswith("ICT-nieuws")
    assert len(result.onderwerpen) == 2

    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_config"]["effort"] == "medium"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["betas"] == [FALLBACK_BETA]
    assert call["fallbacks"] == "default"
    user = call["messages"][0]["content"]
    assert "https://b/1" in user and "2026-12-20" in user


def test_system_prompt_contains_rules():
    prompt = build_system_prompt(
        (ROOT / "prompts" / "samenvatting.md").read_text(encoding="utf-8"), settings()
    )
    assert "cloud, zero-day" in prompt
    assert "dagelijks" in prompt
    assert "{{" not in prompt
    for eis in ("Nederlands", "zakelijke", "eigen woorden", "één zin", "bronlink"):
        assert eis in prompt


def test_retry_once_on_invalid_json(good_json):
    client = FakeClient([text_response("{kapot"), text_response(good_json)])
    result = summarize(CLUSTERS, settings(), client)
    assert len(client.calls) == 2
    assert "vorige antwoord was ongeldig" in client.calls[1]["messages"][0]["content"]
    assert len(result.onderwerpen) == 2


def test_gives_up_after_two_invalid():
    client = FakeClient([text_response("{kapot"), text_response('{"titel": "x"}')])
    with pytest.raises(SummarizeError, match="2 pogingen"):
        summarize(CLUSTERS, settings(), client)
    assert len(client.calls) == 2


def test_refusal_is_not_retried():
    resp = text_response("", stop_reason="refusal")
    resp.stop_details = SimpleNamespace(category="cyber")
    client = FakeClient([resp])
    with pytest.raises(SummarizeError, match="weigerde"):
        summarize(CLUSTERS, settings(), client)
    assert len(client.calls) == 1


def test_max_tokens_triggers_retry(good_json):
    client = FakeClient([text_response('{"titel":', stop_reason="max_tokens"),
                         text_response(good_json)])
    summarize(CLUSTERS, settings(), client)
    assert len(client.calls) == 2


def test_invented_links_removed(good_json):
    data = json.loads(good_json)
    data["onderwerpen"][0]["bronlinks"].append({"naam": "X", "url": "https://verzonnen/1"})
    data["onderwerpen"][1]["bronlinks"] = [{"naam": "X", "url": "https://verzonnen/2"}]
    client = FakeClient([text_response(json.dumps(data))])
    result = summarize(CLUSTERS, settings(), client)
    assert len(result.onderwerpen) == 1
    assert [b.url for b in result.onderwerpen[0].bronlinks] == ["https://a/1", "https://b/1"]


def test_no_fallbacks_when_disabled(good_json):
    s = settings()
    s.claude.fallbacks = False
    client = FakeClient([text_response(good_json)])
    summarize(CLUSTERS, s, client)
    assert "fallbacks" not in client.calls[0]
    assert "betas" not in client.calls[0]


def test_empty_clusters():
    with pytest.raises(SummarizeError):
        summarize([], settings(), FakeClient([]))


def test_real_sdk_with_mocked_http(good_json):
    """Echte SDK-client, gemockte HTTP: controleert request-opbouw en parsing."""
    import anthropic
    import httpx2 as httpx  # SDK 2.x gebruikt httpx2 (afhankelijkheid van anthropic)

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["headers"] = dict(request.headers)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "id": "msg_test", "type": "message", "role": "assistant",
            "model": "claude-opus-5-5", "stop_reason": "end_turn", "stop_sequence": None,
            "content": [{"type": "text", "text": good_json}],
            "usage": {"input_tokens": 10, "output_tokens": 20},
        })

    client = anthropic.Anthropic(
        api_key="sk-test", max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = summarize(CLUSTERS, settings(), client)
    assert len(result.onderwerpen) == 2
    assert seen["path"] == "/v1/messages"
    assert FALLBACK_BETA in seen["headers"]["anthropic-beta"]
    body = seen["body"]
    assert body["fallbacks"] == "default"
    assert body["output_config"]["format"]["schema"]["additionalProperties"] is False


ALLOWED = ["security", "AI", "chips", "open source"]


def test_schema_restricts_tags_to_enum():
    schema = build_schema(ALLOWED)
    assert schema["properties"]["tags"]["items"] == {"type": "string", "enum": ALLOWED}
    free = build_schema([])
    assert "enum" not in json.dumps(free)


def test_prompt_lists_allowed_tags():
    template = (ROOT / "prompts" / "samenvatting.md").read_text(encoding="utf-8")
    prompt = build_system_prompt(template, settings(allowed_tags=ALLOWED))
    assert "uitsluitend uit deze lijst" in prompt
    assert "security, AI, chips, open source" in prompt
    assert "Geef 3 tot 6" in build_system_prompt(template, settings())


def test_filter_tags_canonicalizes_and_drops():
    assert filter_tags(["Security", "ai", "kwantum", "security"], ALLOWED) == ["security", "AI"]
    assert filter_tags(["vrij"], []) == ["vrij"]


def test_summarize_applies_allowed_tags(good_json):
    # fixture-tags: security, Microsoft, Nvidia -> alleen 'security' blijft
    client = FakeClient([text_response(good_json)])
    result = summarize(CLUSTERS, settings(allowed_tags=ALLOWED), client)
    assert result.tags == ["security"]
    sent = client.calls[0]["output_config"]["format"]["schema"]
    assert sent["properties"]["tags"]["items"]["enum"] == ALLOWED


def test_prompt_has_merge_instruction_and_max_items():
    template = (ROOT / "prompts" / "samenvatting.md").read_text(encoding="utf-8")
    s = settings(max_items={"daily": 5, "weekly": 12})
    prompt = build_system_prompt(template, s)
    assert "maximaal 5 onderwerpen" in prompt
    assert "verschillende talen" in prompt and "samen" in prompt


def test_user_message_mentions_max(good_json):
    client = FakeClient([text_response(good_json)])
    summarize(CLUSTERS, settings(max_items={"daily": 1, "weekly": 12}), client)
    user = client.calls[0]["messages"][0]["content"]
    assert "Aantal kandidaat-onderwerpen: 2" in user
    assert "Maximaal aantal onderwerpen in het overzicht: 1" in user


def test_too_many_topics_truncated(good_json):
    client = FakeClient([text_response(good_json)])      # 2 onderwerpen
    result = summarize(CLUSTERS, settings(max_items={"daily": 1, "weekly": 12}), client)
    assert len(result.onderwerpen) == 1
    assert "Exchange" in result.onderwerpen[0].kop


def test_merged_topic_keeps_links_from_two_candidates():
    """Claude voegt twee kandidaten (NL + EN) samen: bronlinks van beide blijven."""
    clusters = [
        Cluster(items=[fi("Tweakers", "OpenAI stelt speaker uit", "https://t/1")]),
        Cluster(items=[fi("Ars", "OpenAI delays smart speaker", "https://ars/1")]),
    ]
    merged = {
        "titel": "T", "inleiding": "I", "tags": [],
        "onderwerpen": [{"kop": "OpenAI stelt speaker uit", "samenvatting": "S",
                         "bronlinks": [{"naam": "Tweakers", "url": "https://t/1"},
                                       {"naam": "Ars", "url": "https://ars/1"}]}],
    }
    client = FakeClient([text_response(json.dumps(merged))])
    result = summarize(clusters, settings(), client)
    assert [b.url for b in result.onderwerpen[0].bronlinks] == ["https://t/1", "https://ars/1"]


def test_prompt_names_multiple_sources_in_text():
    prompt = (ROOT / "prompts" / "samenvatting.md").read_text(encoding="utf-8")
    assert "meerdere bronnen over een onderwerp" in prompt
    assert "in\n  de samenvatting zelf bij naam" in prompt


def _topics(*specs):
    """specs: (kop, url, security, samenvatting)"""
    return {
        "titel": "T", "inleiding": "I", "tags": [],
        "onderwerpen": [{"kop": k, "samenvatting": sv, "security": sec,
                         "bronlinks": [{"naam": "A", "url": u}]} for k, u, sec, sv in specs],
    }


def test_schema_requires_security_field():
    schema = build_schema([])
    onderwerp = schema["$defs"]["Onderwerp"]
    assert "security" in onderwerp["required"]
    assert onderwerp["properties"]["security"]["type"] == "boolean"


def test_prompt_mentions_max_security():
    template = (ROOT / "prompts" / "samenvatting.md").read_text(encoding="utf-8")
    prompt = build_system_prompt(template, settings())        # daily 8 -> 4
    assert "hoogstens 4 onderwerpen" in prompt and "security: true" in prompt


def test_security_topics_capped():
    clusters = [Cluster(items=[fi("A", f"t{n}", f"https://a/{n}")]) for n in range(5)]
    data = _topics(("S1", "https://a/0", True, "x"), ("S2", "https://a/1", True, "x"),
                   ("S3", "https://a/2", True, "x"), ("O1", "https://a/3", False, "x"),
                   ("S4", "https://a/4", True, "x"))
    s = settings(max_items={"daily": 4, "weekly": 12})        # 4 * 0.5 -> max 2 security
    result = summarize(clusters, s, FakeClient([text_response(json.dumps(data))]))
    assert [o.kop for o in result.onderwerpen] == ["S1", "S2", "O1"]


def test_copied_text_retries_then_drops():
    bron = ("Microsoft heeft een noodpatch uitgebracht voor een kwetsbaarheid in Exchange Server "
            "die al actief wordt misbruikt door aanvallers om toegang te krijgen tot mailservers")
    clusters = [Cluster(items=[FeedItem(source="A", title="Exchange", url="https://a/1",
                                        published=T, summary=bron)]),
                Cluster(items=[fi("A", "Ander nieuws", "https://a/2")])]
    kopie = _topics(("Exchange", "https://a/1", True, bron + "."),
                    ("Ander", "https://a/2", False, "Eigen woorden."))
    client = FakeClient([text_response(json.dumps(kopie)), text_response(json.dumps(kopie))])
    result = summarize(clusters, settings(), client)
    assert len(client.calls) == 2
    retry_msg = client.calls[1]["messages"][0]["content"]
    assert "letterlijk overgenomen" in retry_msg and "eigen woorden" in retry_msg
    assert [o.kop for o in result.onderwerpen] == ["Ander"]     # tweede keer: weggelaten


def test_copied_text_fixed_on_retry():
    bron = ("Microsoft heeft een noodpatch uitgebracht voor een kwetsbaarheid in Exchange Server "
            "die al actief wordt misbruikt door aanvallers om toegang te krijgen tot mailservers")
    clusters = [Cluster(items=[FeedItem(source="A", title="Exchange", url="https://a/1",
                                        published=T, summary=bron)])]
    kopie = _topics(("Exchange", "https://a/1", True, bron))
    eigen = _topics(("Exchange", "https://a/1", True, "Microsoft dicht een misbruikt Exchange-lek."))
    client = FakeClient([text_response(json.dumps(kopie)), text_response(json.dumps(eigen))])
    result = summarize(clusters, settings(), client)
    assert result.onderwerpen[0].samenvatting.startswith("Microsoft dicht")


def test_layout_instruction_weekly_vs_daily():
    template = (ROOT / "prompts" / "samenvatting.md").read_text(encoding="utf-8")
    daily = build_system_prompt(template, settings())
    weekly = build_system_prompt(template, settings(frequency="weekly"))
    assert "2 tot 4 zinnen" in daily and "Verder in het nieuws" not in daily
    assert "De eerste 5 onderwerpen zijn de hoogtepunten" in weekly
    assert "Verder in het nieuws" in weekly and "één zin" in weekly
    assert "{{" not in weekly


def test_prompt_title_instruction():
    template = (ROOT / "prompts" / "samenvatting.md").read_text(encoding="utf-8")
    assert '"Dagoverzicht 20/12:"' in build_system_prompt(template, settings())
    assert '"Weekoverzicht 20/12:"' in build_system_prompt(template, settings(frequency="weekly"))
