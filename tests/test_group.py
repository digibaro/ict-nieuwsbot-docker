import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import anthropic

from nieuwsbot.config import Paths, Settings
from nieuwsbot.group import build_user_message, group_with_claude, merge_clusters, parse_groups
from nieuwsbot.models import Cluster, FeedItem

ROOT = Path(__file__).parent.parent
T = datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc)


def cl(source, title, url):
    return Cluster(items=[FeedItem(source=source, title=title, url=url, published=T)])


CLUSTERS = [
    cl("Tweakers", "Statelijke actor steelt onderzoeksgegevens van TU Delft", "https://t/1"),
    cl("Ars", "OpenAI delays smart speaker", "https://ars/1"),
    cl("Security.NL", "Servers TU Delft gehackt", "https://s/1"),
    cl("Tweakers", "OpenAI stelt speaker uit tot maart", "https://t/2"),
    cl("Verge", "Holiday gift guide", "https://v/1"),
]


def settings():
    return Settings(paths=Paths(group_prompt=ROOT / "prompts" / "groeperen.md"))


class Fake:
    def __init__(self, text=None, exc=None, stop_reason="end_turn"):
        self.text, self.exc, self.stop_reason, self.calls = text, exc, stop_reason, []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return SimpleNamespace(stop_reason=self.stop_reason,
                               content=[SimpleNamespace(type="text", text=self.text)],
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1))


def test_user_message_lists_titles():
    msg = build_user_message(CLUSTERS)
    assert "1 | Tweakers | Statelijke actor" in msg
    assert "4 | Tweakers | OpenAI stelt speaker uit" in msg


def test_parse_groups_cleans_up():
    text = json.dumps({"groepen": [[1, 3], [2, 4, 2], [5], [9, 1], [4, 5]]})
    # [2,4,2] -> [2,4]; [5] te klein; [9,1]: 9 ongeldig, 1 al gebruikt; [4,5]: 4 al gebruikt
    assert parse_groups(text, 5) == [[1, 3], [2, 4]]


def test_merge_clusters():
    merged = merge_clusters(CLUSTERS, [[1, 3], [2, 4]])
    assert [sorted(c.sources) for c in merged] == [
        ["Security.NL", "Tweakers"], ["Ars", "Tweakers"], ["Verge"]]
    assert len(CLUSTERS[0].items) == 1          # origineel niet aangepast


def test_group_with_claude_success():
    fake = Fake(json.dumps({"groepen": [[1, 3], [2, 4]]}))
    result = group_with_claude(CLUSTERS, settings(), fake)
    assert len(result) == 3
    call = fake.calls[0]
    assert call["output_config"]["effort"] == "low"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert "hetzelfde nieuwsfeit" in call["system"]


def test_group_with_claude_falls_back_on_bad_json():
    assert group_with_claude(CLUSTERS, settings(), Fake("{kapot")) is CLUSTERS


def test_group_with_claude_falls_back_on_api_error():
    exc = anthropic.APIConnectionError(request=SimpleNamespace(method="POST", url="x"))
    assert group_with_claude(CLUSTERS, settings(), Fake(exc=exc)) is CLUSTERS


def test_group_with_claude_falls_back_after_two_refusals():
    fake = Fake("", stop_reason="refusal")
    assert group_with_claude(CLUSTERS, settings(), fake) is CLUSTERS
    assert len(fake.calls) == 2


def test_group_with_claude_retries_once_on_refusal():
    good = json.dumps({"groepen": [[1, 3]]})
    responses = [("", "refusal"), (good, "end_turn")]
    fake = Fake()

    def create(**kw):
        fake.calls.append(kw)
        text, stop = responses.pop(0)
        return SimpleNamespace(stop_reason=stop, stop_details=None,
                               content=[SimpleNamespace(type="text", text=text)],
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1))

    fake.beta.messages.create = create
    result = group_with_claude(CLUSTERS, settings(), fake)
    assert len(fake.calls) == 2 and len(result) == 4


def test_group_with_claude_missing_prompt(tmp_path):
    s = Settings(paths=Paths(group_prompt=tmp_path / "bestaat-niet.md"))
    fake = Fake("{}")
    assert group_with_claude(CLUSTERS, s, fake) is CLUSTERS
    assert fake.calls == []


def test_group_with_claude_skipped_when_disabled_or_tiny():
    s = settings()
    s.grouping.enabled = False
    fake = Fake("{}")
    assert group_with_claude(CLUSTERS, s, fake) is CLUSTERS
    assert group_with_claude(CLUSTERS[:1], settings(), fake) == CLUSTERS[:1]
    assert fake.calls == []


def test_model_override():
    s = settings()
    s.grouping.model = "claude-haiku-5-5"
    fake = Fake(json.dumps({"groepen": []}))
    group_with_claude(CLUSTERS, s, fake)
    assert fake.calls[0]["model"] == "claude-haiku-5-5"
