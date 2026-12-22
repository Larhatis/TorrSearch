from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx

from torsearch.config import AuthMode, IndexerConfig
from torsearch.indexers.torznab import TorznabIndexer
from torsearch.models import Category
from torsearch.search.outages import TrackerOutages
from torsearch.search.service import SearchService

FIXTURE = (Path(__file__).parent / "fixtures" / "torznab_sample.xml").read_bytes()


def _cfg(**overrides):
    base = dict(name="tracker1", url="https://tracker1.example/api", api_key="KEY")
    base.update(overrides)
    return IndexerConfig(**base)


def test_build_params_query_auth_includes_apikey():
    ix = TorznabIndexer(_cfg(auth=AuthMode.QUERY))
    params = ix._build_params("dune", Category.MOVIES)
    assert params["t"] == "search"
    assert params["q"] == "dune"
    assert params["limit"] == "100"
    assert params["apikey"] == "KEY"
    assert params["cat"] == "2000"
    assert ix._build_headers() == {}


def test_build_params_bearer_auth_uses_header_not_query():
    ix = TorznabIndexer(_cfg(auth=AuthMode.BEARER))
    params = ix._build_params("dune", Category.ALL)
    assert "apikey" not in params
    assert "cat" not in params  # Category.ALL -> no cat filter
    assert ix._build_headers() == {"Authorization": "Bearer KEY"}


def test_category_override_from_config():
    ix = TorznabIndexer(_cfg(categories={"movies": [2010, 2040]}))
    params = ix._build_params("dune", Category.MOVIES)
    assert params["cat"] == "2010,2040"


async def test_search_success_returns_parsed_results():
    ix = TorznabIndexer(_cfg())
    with respx.mock:
        respx.get("https://tracker1.example/api").mock(
            return_value=httpx.Response(200, content=FIXTURE)
        )
        results = await ix.search("cool", Category.ALL)
    assert len(results) == 2
    assert results[0].source == "tracker1"


def _refuse(request):
    raise httpx.ConnectError("Name or service not known")


@pytest.mark.parametrize("answer, message", [
    ({"side_effect": _refuse}, "Name or service not known"),
    ({"side_effect": httpx.ReadTimeout("")}, "timeout"),
    ({"return_value": httpx.Response(500)}, "HTTP 500"),
    ({"return_value": httpx.Response(401)}, "clé API refusée"),
    ({"return_value": httpx.Response(200, content=b"<not-xml")}, "XML illisible"),
    ({"return_value": httpx.Response(200, content=b"<html><body><br></body></html>")}, "HTML"),
    ({"return_value": httpx.Response(200, content=b"<html><body/></html>")}, "HTML"),
    ({"return_value": httpx.Response(200, content=b'<error code="100" description="Invalid API Key"/>')},
     "Invalid API Key"),
])
async def test_a_tracker_that_does_not_answer_is_down_without_breaking_the_search(answer, message):
    # The real client with the real service: a swallowed error read as "0 result, tracker fine".
    outages = TrackerOutages()
    service = SearchService([TorznabIndexer(_cfg())], outages=outages)
    with respx.mock:
        respx.get("https://tracker1.example/api").mock(**answer)
        assert await service.search("cool") == []
    assert service.all_down()
    [(_name, _since, error)] = outages.down(["tracker1"], datetime.now(UTC), after=timedelta(0))
    assert message in error
    assert "KEY" not in error


@pytest.mark.parametrize("code", ["201", "300", "500"])
async def test_a_refused_request_is_not_an_outage(code):
    service = SearchService([TorznabIndexer(_cfg())], outages=TrackerOutages())
    with respx.mock:
        respx.get("https://tracker1.example/api").mock(
            return_value=httpx.Response(200, content=f'<error code="{code}" description="no"/>'.encode()))
        assert await service.search("cool") == []
    assert not service.all_down()
