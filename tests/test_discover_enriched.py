from __future__ import annotations

import httpx
import pytest
import respx
from fakes import CtxBase, JellyfinBase, TmdbBase
from fastapi.testclient import TestClient

from torsearch.config import Config, MetadataConfig
from torsearch.library.movies import MovieLibrary
from torsearch.library.series import SeriesLibrary
from torsearch.metadata.tmdb import TmdbClient
from torsearch.models import MediaResult
from torsearch.web.routes import create_app

API = "https://api.themoviedb.org/3"


def _tmdb():
    return TmdbClient(MetadataConfig(tmdb_api_key="k"))


def _video(key, kind="Trailer", lang="en", site="YouTube", official=True):
    return {"key": key, "type": kind, "iso_639_1": lang, "site": site, "official": official}


def _details(**extra):
    return {"id": 5, "title": "Dune", "release_date": "2021-09-15", "vote_average": 7.84, "vote_count": 900,
            "runtime": 155, **extra}


@respx.mock
async def test_details_carry_what_helps_choosing():
    route = respx.get(f"{API}/movie/5").mock(return_value=httpx.Response(200, json=_details(
        videos={"results": [_video("teaserFR001", "Teaser", "fr"), _video("trailerEN01"),
                            _video("trailerFR01", lang="fr"), _video("vimeoFR0001", lang="fr", site="Vimeo")]},
        **{"watch/providers": {"results": {"FR": {
            "flatrate": [{"provider_name": "Netflix Standard with Ads", "display_priority": 9},
                         {"provider_name": "Netflix", "display_priority": 1}],
            "ads": [{"provider_name": "AB1 Amazon Channel", "display_priority": 2}],
            "free": [{"provider_name": "Arte", "display_priority": 5}],
            "rent": [{"provider_name": "Apple TV", "display_priority": 0}],
        }, "US": {"flatrate": [{"provider_name": "Hulu", "display_priority": 0}]}}}})))
    m = await _tmdb().get_details("movie", 5)
    assert (m.rating_label, m.runtime_label) == ("7,8", "2 h 35")
    assert m.trailer_url == "https://www.youtube.com/watch?v=trailerFR01"
    assert m.platforms == ["Netflix", "Arte"]
    assert route.call_count == 1
    assert route.calls[0].request.url.params["append_to_response"] == "videos,watch/providers"
    assert "fr" in route.calls[0].request.url.params["include_video_language"].split(",")


@respx.mock
async def test_details_without_the_extras():
    respx.get(f"{API}/movie/5").mock(return_value=httpx.Response(200, json=_details(
        vote_count=3, runtime=0, videos={"results": [_video('x"><script>'), _video("")]},
        **{"watch/providers": {"results": {}}})))
    m = await _tmdb().get_details("movie", 5)
    assert (m.rating_label, m.runtime_label, m.trailer_url, m.platforms) == (None, None, None, [])
    respx.get(f"{API}/movie/6").mock(return_value=httpx.Response(200, json=_details()))
    assert (await _tmdb().get_details("movie", 6)).platforms is None  # unknown is not "nowhere"


@respx.mock
async def test_series_runtime_is_the_one_of_an_episode():
    respx.get(f"{API}/tv/7").mock(return_value=httpx.Response(200, json={
        "id": 7, "name": "Silo", "episode_run_time": [], "last_episode_to_air": {"runtime": 50}}))
    respx.get(f"{API}/tv/8").mock(return_value=httpx.Response(200, json={
        "id": 8, "name": "Lost", "episode_run_time": [44], "last_episode_to_air": None}))
    assert (await _tmdb().get_details("tv", 7)).runtime_label == "50 min par episode"
    assert (await _tmdb().get_details("tv", 8)).runtime_label == "44 min par episode"


@respx.mock
async def test_lists_ask_for_the_page_and_carry_the_rating():
    item = {"id": 1, "title": "Dune", "vote_average": 8.0, "vote_count": 50}
    routes = [respx.get(f"{API}{p}").mock(return_value=httpx.Response(200, json={"results": [item]}))
              for p in ("/trending/movie/week", "/search/movie", "/discover/movie", "/movie/upcoming")]
    t = _tmdb()
    lists = [await t.trending("movie", page=3), await t.search_type("movie", "dune", page=3),
             await t.discover("movie", page=3), await t.upcoming(page=3)]
    assert [items[0].rating_label for items in lists] == ["8,0"] * 4
    assert [r.calls[0].request.url.params["page"] for r in routes] == ["3"] * 4


class Tmdb(TmdbBase):
    enabled = True

    def __init__(self, size=20):
        self.size, self.calls = size, []

    def _page(self, kind, page):
        return [MediaResult(tmdb_id=page * 1000 + i, media_type=kind, title=f"{kind} p{page} n{i}", rating=7.5,
                            votes=5000 if kind == "tv" else 100) for i in range(self.size)]

    async def trending(self, media_type="all", page=1):
        self.calls.append(("trending", media_type, page))
        return self._page(media_type, page)

    async def search_type(self, media_type, query, page=1):
        self.calls.append(("search", media_type, query, page))
        return self._page(media_type, page)

    async def discover(self, media_type, genre_id=None, year=None, page=1):
        self.calls.append(("discover", media_type, genre_id, year, page))
        return self._page(media_type, page)

    async def upcoming(self, page=1):
        self.calls.append(("upcoming", page))
        return self._page("movie", page)

    async def genres(self, kind):
        return [(28, "Action")]

    async def seasons(self, tv_id):
        return []

    async def get_details(self, media_type, tmdb_id):
        return MediaResult(tmdb_id=tmdb_id, media_type=media_type, title="Dune", rating=7.84, votes=900, runtime=155,
                           trailer_url="https://www.youtube.com/watch?v=abc", platforms=["Netflix"])


class Jelly(JellyfinBase):
    enabled = False
    base_url = "http://jf"

    async def owned(self):
        return {}


class Ctx(CtxBase):
    def __init__(self, tmdb):
        self.tmdb, self.jellyfin, self.config = tmdb, Jelly(), Config()


def _client(tmp_path, tmdb):
    return TestClient(create_app(Ctx(tmdb), library=MovieLibrary(tmp_path / "m.json"),
                                 series_library=SeriesLibrary(tmp_path / "s.json")))


def _more(html):
    """Address of the first « Voir plus » button."""
    import re
    from html import unescape

    found = re.search(r'hx-get="(/discover/more[^"]*)"', html)
    return unescape(found.group(1)) if found else None


@pytest.mark.parametrize(("url", "call"), [
    ("/discover/trending?tab=movie", ("trending", "movie", 2)),
    ("/discover/search?q=l%27été %26 co&tab=tv", ("search", "tv", "l'été & co", 2)),
    ("/discover/browse?type=movie&genre=28&year=2024", ("discover", "movie", 28, 2024, 2)),
    ("/discover/upcoming", ("upcoming", 2)),
])
def test_see_more_adds_the_next_page(tmp_path, url, call):
    tmdb = Tmdb()
    client = _client(tmp_path, tmdb)
    html = client.get(url).text
    assert "7,5" in html
    page2 = client.get(_more(html)).text
    assert tmdb.calls[-1] == call
    assert " p2 n19" in page2 and "aspect-[2/3]" in page2
    assert "page=3" in _more(page2)
    assert "<h2" not in page2  # cards only, added to the grid


def test_no_button_on_a_short_page(tmp_path):
    client = _client(tmp_path, Tmdb(size=7))
    assert _more(client.get("/discover/trending").text) is None
    empty = _client(tmp_path, Tmdb(size=0)).get("/discover/more?source=trending&type=movie&page=2")
    assert "Rien de plus" in empty.text
    assert client.get("/discover/more?source=x&type=movie&page=2").status_code == 422
    assert client.get("/discover/more?source=trending&type=movie&page=501").status_code == 422


def test_search_puts_the_best_known_kind_first(tmp_path):
    html = _client(tmp_path, Tmdb()).get("/discover/search?q=breaking bad").text
    assert html.index("tv p1 n0") < html.index("movie p1 n0")


@pytest.mark.parametrize("url", ["/discover/movie/5/modal", "/movies/5", "/series/5"])
def test_every_detail_view_shows_the_facts(tmp_path, url):
    html = _client(tmp_path, Tmdb()).get(url).text
    assert "7,8" in html and "2 h 35" in html
    assert 'href="https://www.youtube.com/watch?v=abc"' in html and 'rel="noopener noreferrer"' in html
    assert "Netflix" in html and "JustWatch" in html


def test_paid_channel_alone_is_still_shown():
    from torsearch.metadata.tmdb import pick_platforms

    offer = {"provider_name": "AB1 Amazon Channel ", "display_priority": 2}
    assert pick_platforms({"results": {"FR": {"flatrate": [offer]}}}) == ["AB1 Amazon Channel"]
    assert pick_platforms({"results": {}}) == []


def test_cards_can_be_told_apart_across_pages(tmp_path):
    # TMDB repeats titles between pages: app.js drops the second card.
    client = _client(tmp_path, Tmdb())
    assert 'data-card-grid' in client.get("/discover/trending").text
    assert 'data-card="movie-2000"' in client.get("/discover/more?source=trending&type=movie&page=2").text
    assert "data-card-grid" in client.get("/static/app.js").text


def test_silent_page_can_be_asked_again(tmp_path):
    # A TMDB failure looks like an empty page: it must not pass for the end of the list.
    html = _client(tmp_path, Tmdb(size=0)).get("/discover/more?source=search&type=tv&page=2&q=a%26b").text
    assert "Reessayer" in html and _more(html) == "/discover/more?source=search&type=tv&page=2&q=a%26b"


def test_platform_names():
    from torsearch.metadata.tmdb import pick_platforms

    def names(*offers):
        return pick_platforms({"results": {"FR": {"flatrate": [
            {"provider_name": n, "display_priority": p} for n, p in offers], "free": None}}})

    assert names(("Netflix Standard with Ads", 1), ("Netflix", 2)) == ["Netflix"]
    assert names(("Canal+", 1), ("Canal+ Séries", None)) == ["Canal+", "Canal+ Séries"]


@respx.mock
async def test_null_extras_do_not_lose_the_title():
    respx.get(f"{API}/movie/5").mock(return_value=httpx.Response(200, json=_details(
        videos={"results": None}, **{"watch/providers": {"results": None}})))
    m = await _tmdb().get_details("movie", 5)
    assert (m.title, m.trailer_url, m.platforms) == ("Dune", None, [])
