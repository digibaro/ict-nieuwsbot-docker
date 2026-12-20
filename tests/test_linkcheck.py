import httpx
import pytest

from nieuwsbot.config import Settings
from nieuwsbot.linkcheck import check_links
from nieuwsbot.models import Samenvatting


def summary():
    return Samenvatting(titel="T", inleiding="I", tags=[], onderwerpen=[
        {"kop": "Een", "samenvatting": "s", "bronlinks": [
            {"naam": "A", "url": "https://ok/1"}, {"naam": "B", "url": "https://dood/1"}]},
        {"kop": "Twee", "samenvatting": "s", "bronlinks": [
            {"naam": "C", "url": "https://weg/1"}]},
        {"kop": "Drie", "samenvatting": "s", "bronlinks": [
            {"naam": "D", "url": "https://blokkeert-head/1"},
            {"naam": "E", "url": "https://netwerkfout/1"},
            {"naam": "F", "url": "https://forbidden/1"}]},
    ])


def handler(request):
    host = request.url.host
    if host == "ok":
        return httpx.Response(200)
    if host == "dood":
        return httpx.Response(404)
    if host == "weg":
        return httpx.Response(410)
    if host == "blokkeert-head":
        return httpx.Response(405 if request.method == "HEAD" else 200)
    if host == "forbidden":
        return httpx.Response(403)
    raise httpx.ConnectError("geen verbinding", request=request)


def client():
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_dead_links_removed_others_kept():
    result = check_links(summary(), Settings(), client=client())
    assert [o.kop for o in result.onderwerpen] == ["Een", "Drie"]       # "Twee" geen links meer
    assert [b.url for b in result.onderwerpen[0].bronlinks] == ["https://ok/1"]
    assert len(result.onderwerpen[1].bronlinks) == 3                    # 405->GET 200, netwerkfout, 403


def test_disabled_does_nothing():
    s = Settings()
    s.linkcheck.enabled = False
    result = check_links(summary(), s, client=client())
    assert len(result.onderwerpen) == 3


def test_all_dead_raises():
    only_dead = Samenvatting(titel="T", inleiding="I", tags=[], onderwerpen=[
        {"kop": "X", "samenvatting": "s", "bronlinks": [{"naam": "B", "url": "https://dood/1"}]}])
    with pytest.raises(ValueError, match="alle bronlinks"):
        check_links(only_dead, Settings(), client=client())
