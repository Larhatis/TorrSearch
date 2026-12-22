import re

from fakes import JellyfinBase, TmdbBase, TransmissionBase
from fastapi.testclient import TestClient

from torsearch import __version__
from torsearch.config import Config, IndexerConfig
from torsearch.models import Category, MediaResult, SearchResult
from torsearch.search.service import SearchService
from torsearch.transmission.client import AddedTorrent
from torsearch.web.routes import create_app


class FakeIndexer:
    def __init__(self, name, results=None):
        self.name = name
        self.enabled = True
        self._results = results or []

    async def search(self, query, category):
        return list(self._results)


class FakeTransmission(TransmissionBase):
    def __init__(self):
        self.added = []
        self.dirs = []

    async def add(self, download_url, download_dir=None):
        self.added.append(download_url)
        self.dirs.append(download_dir)
        return AddedTorrent(id=7)


class FakeContext:
    def __init__(self, search_service, transmission, config, jellyfin=None, tmdb=None):
        self.search_service = search_service
        self.transmission = transmission
        self.config = config
        self.jellyfin = jellyfin
        self.tmdb = tmdb


def _make(results=None, jellyfin=None, tmdb=None, library=None):
    service = SearchService([FakeIndexer("t1", results or [])])
    transmission = FakeTransmission()
    config = Config(indexers=[IndexerConfig(name="t1", url="https://t1/api", api_key="k")])
    client = TestClient(
        create_app(FakeContext(service, transmission, config, jellyfin=jellyfin, tmdb=tmdb), library=library)
    )
    return client, transmission


def _movie():
    return SearchResult(
        title="Cool.Movie.2024", size=2147483648, seeders=99, leechers=3,
        source="t1", category=Category.MOVIES, download_url="magnet:?xt=urn:btih:ABC",
    )


def test_index_renders_search_form():
    client, _ = _make()
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'name="q"' in resp.text


def test_index_prefills_query_and_category_with_auto_trigger():
    client, _ = _make()
    resp = client.get("/?q=Inception+2010&cat=movies")
    assert resp.status_code == 200
    assert 'value="Inception 2010"' in resp.text
    assert 'value="movies" class="bg-slate-800" selected' in resp.text
    assert 'hx-trigger="load"' in resp.text


def test_search_renders_result_rows():
    client, _ = _make([_movie()])
    resp = client.get("/search", params={"q": "cool", "cat": "all"})
    assert resp.status_code == 200
    assert "Cool.Movie.2024" in resp.text
    assert "99" in resp.text


def test_search_empty_query_shows_placeholder():
    client, _ = _make([_movie()])
    resp = client.get("/search", params={"q": "   "})
    assert resp.status_code == 200
    assert "Aucun" in resp.text


def test_download_sends_to_transmission():
    client, transmission = _make()
    resp = client.post("/download", data={"download_url": "magnet:?xt=urn:btih:XYZ"})
    assert resp.status_code == 200
    assert transmission.added == ["magnet:?xt=urn:btih:XYZ"]
    assert "Ajoute a Transmission (#7)" in resp.text


def _result(title, size=1000, seeders=10, leechers=1):
    return SearchResult(
        title=title, size=size, seeders=seeders, leechers=leechers,
        source="t1", category=Category.MOVIES,
        download_url="magnet:?xt=urn:btih:" + title.replace(" ", "_"),
    )


def test_search_applies_min_seeders_filter():
    client, _ = _make([_result("LowSeed", seeders=2), _result("HighSeed", seeders=80)])
    resp = client.get("/search", params={"q": "x", "show_all": "1", "min_seeders": "10"})
    assert resp.status_code == 200
    assert "HighSeed" in resp.text
    assert "LowSeed" not in resp.text


def test_search_quality_filter():
    client, _ = _make([_result("Film 1080p BluRay"), _result("Film 720p WEB")])
    resp = client.get("/search", params={"q": "x", "show_all": "1", "quality": "1080p"})
    assert "1080p BluRay" in resp.text
    assert "720p WEB" not in resp.text


def test_search_exclude_word():
    client, _ = _make([_result("Film CAM"), _result("Film Clean 1080p")])
    resp = client.get("/search", params={"q": "x", "show_all": "1", "exclude": "cam"})
    assert "Film Clean 1080p" in resp.text
    assert "Film CAM" not in resp.text


def test_search_sort_size_ascending():
    client, _ = _make([_result("BigOne", size=3_000_000_000), _result("SmallOne", size=1_000_000_000)])
    resp = client.get("/search", params={"q": "x", "show_all": "1", "sort": "size", "dir": "asc"})
    assert resp.text.index("SmallOne") < resp.text.index("BigOne")


def test_search_invalid_filter_params_do_not_500():
    client, _ = _make([_result("KeepMe", seeders=5)])
    resp = client.get("/search", params={"q": "x", "show_all": "1", "min_seeders": "abc", "min_size_gb": "xyz"})
    assert resp.status_code == 200
    assert "KeepMe" in resp.text


def test_search_renders_sort_control():
    client, _ = _make([_result("Anything")])
    resp = client.get("/search", params={"q": "x", "show_all": "1"})
    assert "hx-vals" in resp.text
    assert "Pertinence" in resp.text
    assert "Seeders" in resp.text


def test_search_default_sort_is_relevance():
    client, _ = _make([
        _result("Dune.Spinoff.Extra", seeders=100),
        _result("Dune.2021.1080p", seeders=1),
    ])
    resp = client.get("/search", params={"q": "Dune"})
    assert resp.status_code == 200
    assert resp.text.index("Dune.2021.1080p") < resp.text.index("Dune.Spinoff.Extra")


def test_index_shows_onboarding_when_no_trackers():
    service = SearchService([])
    ctx = FakeContext(service, FakeTransmission(), Config())  # no indexers
    client = TestClient(create_app(ctx))
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Aucun tracker configure" in resp.text
    assert "/settings" in resp.text


def test_index_hides_onboarding_when_trackers_present():
    client, _ = _make()  # _make() seeds one indexer "t1"
    resp = client.get("/")
    assert "Aucun tracker configure" not in resp.text


def test_nav_marks_search_active():
    client, _ = _make()
    html = client.get("/").text
    assert re.search(r'href="/"[^>]*aria-current="page"', html)


def test_nav_marks_downloads_active():
    client, _ = _make()
    html = client.get("/downloads").text
    assert re.search(r'href="/downloads"[^>]*aria-current="page"', html)


def test_nav_keeps_logout_hidden_when_auth_disabled():
    client, _ = _make()
    assert "Deconnexion" not in client.get("/").text


def test_index_has_filter_panel_fields():
    client, _ = _make()
    html = client.get("/").text
    assert 'name="min_seeders"' in html
    assert 'name="quality"' in html
    assert 'name="exclude"' in html


def test_index_loads_clear_filter_helper():
    client, _ = _make()
    assert f'<script src="/static/app.js?v={__version__}" defer></script>' in client.get("/").text
    assert "function clearFilter" in client.get("/static/app.js").text


def test_search_renders_quality_badge():
    client, _ = _make([_result("Film.2024.1080p.WEB")])
    resp = client.get("/search", params={"q": "x", "show_all": "1"})
    assert 'data-quality="1080p"' in resp.text


def test_search_renders_seeder_health():
    client, _ = _make([_result("Healthy", seeders=150), _result("Weak", seeders=5)])
    resp = client.get("/search", params={"q": "x", "show_all": "1"})
    assert 'data-health="good"' in resp.text
    assert 'data-health="low"' in resp.text


def test_search_shows_result_count():
    client, _ = _make([_result("One"), _result("Two")])
    resp = client.get("/search", params={"q": "x", "show_all": "1"})
    assert "2 resultat" in resp.text.lower()


def test_search_renders_active_filter_chip():
    client, _ = _make([_result("KeepMe", seeders=80)])
    resp = client.get("/search", params={"q": "x", "show_all": "1", "min_seeders": "10"})
    assert 'data-filter="min_seeders"' in resp.text
    assert "onclick" not in resp.text


def test_download_routes_to_category_path():
    from torsearch.config import PathsConfig

    service = SearchService([FakeIndexer("t1", [])])
    transmission = FakeTransmission()
    config = Config(indexers=[IndexerConfig(name="t1", url="https://t1/api", api_key="k")],
                    paths=PathsConfig(by_category={"movies": "/data/films"}))
    client = TestClient(create_app(FakeContext(service, transmission, config)))
    resp = client.post("/download", data={"download_url": "magnet:?x", "category": "movies"})
    assert resp.status_code == 200
    assert transmission.dirs == ["/data/films"]


def test_download_routes_to_structured_tv_path():
    from torsearch.config import PathsConfig

    service = SearchService([FakeIndexer("t1", [])])
    transmission = FakeTransmission()
    config = Config(
        indexers=[IndexerConfig(name="t1", url="https://t1/api", api_key="k")],
        paths=PathsConfig(by_category={"tv": "/data/series"}),
    )
    client = TestClient(create_app(FakeContext(service, transmission, config)))
    resp = client.post(
        "/download",
        data={
            "download_url": "magnet:?x",
            "category": "tv",
            "title": "Paolo.S01E01.FRENCH.720p-NOTEAM",
        },
    )
    assert resp.status_code == 200
    assert transmission.dirs == ["/data/series/Paolo/Saison 01"]


def test_nav_labels_collapse_on_small_screens():
    client, _ = _make()
    assert "hidden lg:inline" in client.get("/").text


def test_download_toast_auto_dismisses():
    client, _ = _make()
    resp = client.post("/download", data={"download_url": "magnet:?x"})
    assert "toastfade" in resp.text


def test_cyan_accent_palette_configured():
    client, _ = _make()
    assert "#00d4e8" in client.get("/").text


def test_download_error_toast_never_shows_credentials():
    class LeakyTransmission(FakeTransmission):
        async def add(self, download_url, download_dir=None):
            raise RuntimeError("Invalid URL 'http://u:TR-SECRET@:9091/transmission/rpc'")

    service = SearchService([FakeIndexer("t1", [])])
    client = TestClient(create_app(FakeContext(service, LeakyTransmission(), Config())))
    resp = client.post("/download", data={"download_url": "magnet:?x"})
    assert "Erreur Transmission" in resp.text
    assert "TR-SECRET" not in resp.text


def test_search_displays_jellyfin_banner_when_matched():
    class FakeJellyfin(JellyfinBase):
        enabled = True
        base_url = "http://jelly:8096"

        async def find_matching(self, query):
            from torsearch.jellyfin.client import JellyfinItem
            return JellyfinItem(id="item123", name="Cool Movie", media_type="movie", year=2024)

    service = SearchService([FakeIndexer("t1", [_movie()])])
    transmission = FakeTransmission()
    config = Config(indexers=[IndexerConfig(name="t1", url="https://t1/api", api_key="k")])
    ctx = FakeContext(service, transmission, config, jellyfin=FakeJellyfin())
    client = TestClient(create_app(ctx))

    resp = client.get("/search?q=Cool+Movie")
    assert resp.status_code == 200
    assert "Deja disponible sur votre Jellyfin" in resp.text
    assert "Cool Movie (2024)" in resp.text
    assert "http://jelly:8096/web/#/details?id=item123" in resp.text


def test_search_displays_multiple_jellyfin_matches_banner():
    class FakeJellyfinMulti(JellyfinBase):
        enabled = True
        base_url = "http://jelly:8096"

        async def find_matches(self, query, limit=6):
            from torsearch.jellyfin.client import JellyfinItem
            return [
                JellyfinItem(id="b1", name="Batman", media_type="movie", year=1989),
                JellyfinItem(id="b2", name="The Batman", media_type="movie", year=2022),
                JellyfinItem(id="b3", name="Batman: The Animated Series", media_type="tv", year=1992),
            ]

    service = SearchService([FakeIndexer("t1", [_movie()])])
    transmission = FakeTransmission()
    config = Config(indexers=[IndexerConfig(name="t1", url="https://t1/api", api_key="k")])
    ctx = FakeContext(service, transmission, config, jellyfin=FakeJellyfinMulti())
    client = TestClient(create_app(ctx))

    resp = client.get("/search?q=Batman")
    assert resp.status_code == 200
    assert "Deja disponibles sur votre Jellyfin (3)" in resp.text
    assert "Batman" in resp.text
    assert "1989" in resp.text
    assert "The Batman" in resp.text
    assert "2022" in resp.text
    assert "Batman: The Animated Series" in resp.text
    assert "http://jelly:8096/web/#/details?id=b1" in resp.text
    assert "http://jelly:8096/web/#/details?id=b2" in resp.text
    assert "http://jelly:8096/web/#/details?id=b3" in resp.text


def test_base_template_has_mobile_bottom_bar():
    client, _ = _make()
    resp = client.get("/")
    assert resp.status_code == 200
    assert "viewport-fit=cover" in resp.text
    assert "md:hidden fixed bottom-0" in resp.text
    assert 'href="/discover"' in resp.text
    assert 'href="/surveillance"' in resp.text
    assert 'href="/downloads"' in resp.text
    assert "Menu" in resp.text


def test_search_results_mobile_responsive_layout():
    client, _ = _make([_movie()])
    resp = client.get("/search", params={"q": "cool", "cat": "all"})
    assert resp.status_code == 200
    assert "flex-col sm:flex-row" in resp.text
    assert "line-clamp-2" in resp.text


def test_search_no_results_suggests_surveillance_and_tmdb():
    class FakeTmdb(TmdbBase):
        def __init__(self, movies):
            self.enabled = True
            self._movies = movies

        async def search(self, query):
            return self._movies

    fake_movie = MediaResult(
        tmdb_id=12345,
        media_type="movie",
        title="Unreleased Movie",
        year="2027",
        poster_path="/poster.jpg",
    )
    client, _ = _make(results=[], tmdb=FakeTmdb([fake_movie]))
    resp = client.get("/search", params={"q": "Unreleased Movie", "cat": "movies"})
    assert resp.status_code == 200
    assert "Pas encore sorti en torrent ?" in resp.text
    assert "Surveiller cette recherche" in resp.text
    assert "Unreleased Movie" in resp.text
    assert "Surveiller la sortie" in resp.text


def test_search_no_results_suggests_tv_series_tmdb():
    class FakeTmdb(TmdbBase):
        def __init__(self, items):
            self.enabled = True
            self._items = items

        async def search(self, query):
            return self._items

    fake_series = MediaResult(
        tmdb_id=99999,
        media_type="tv",
        title="Lanterns 2026",
        year="2026",
        poster_path="/lanterns.jpg",
    )
    client, _ = _make(results=[], tmdb=FakeTmdb([fake_series]))
    resp = client.get("/search", params={"q": "Lanterns", "cat": "tv"})
    assert resp.status_code == 200
    assert "Lanterns 2026" in resp.text
    assert "Suivre la serie" in resp.text





def test_search_hides_off_topic_results():
    client, _ = _make([_result("Dune.2021.1080p"), _result("Gladiator.2000.1080p")])
    resp = client.get("/search", params={"q": "dune"})
    assert "Dune.2021.1080p" in resp.text
    assert "Gladiator.2000.1080p" not in resp.text
    assert "1 resultat hors sujet masque" in resp.text
    assert '"show_all": "1"' in resp.text


def test_search_show_all_reveals_off_topic_results():
    client, _ = _make([_result("Dune.2021.1080p"), _result("Gladiator.2000.1080p")])
    resp = client.get("/search", params={"q": "dune", "show_all": "1"})
    assert "Gladiator.2000.1080p" in resp.text
    assert "Masquer les resultats hors sujet" in resp.text


def test_search_all_off_topic_still_offers_to_show_them():
    client, _ = _make([_result("Gladiator.2000.1080p")])
    resp = client.get("/search", params={"q": "dune"})
    assert "Gladiator.2000.1080p" not in resp.text
    assert "1 resultat hors sujet masque" in resp.text


def _make_two_trackers():
    a = SearchResult(title="Dune.2021.A", size=1, seeders=5, leechers=0, source="t1",
                     category=Category.MOVIES, download_url="magnet:?xt=urn:btih:AAA")
    b = SearchResult(title="Dune.2021.B", size=1, seeders=5, leechers=0, source="t2",
                     category=Category.MOVIES, download_url="magnet:?xt=urn:btih:BBB")
    service = SearchService([FakeIndexer("t1", [a]), FakeIndexer("t2", [b])])
    config = Config(indexers=[IndexerConfig(name="t1", url="https://t1/api", api_key="k"),
                              IndexerConfig(name="t2", url="https://t2/api", api_key="k")])
    return TestClient(create_app(FakeContext(service, FakeTransmission(), config)))


def test_index_lists_trackers_checked():
    resp = _make_two_trackers().get("/")
    assert 'name="tracker" value="t1" checked' in resp.text
    assert 'name="tracker" value="t2" checked' in resp.text


def test_search_only_queries_chosen_trackers():
    resp = _make_two_trackers().get("/search", params={"q": "dune", "tracker": ["t2"]})
    assert "Dune.2021.B" in resp.text
    assert "Dune.2021.A" not in resp.text


def test_search_without_tracker_choice_queries_all():
    resp = _make_two_trackers().get("/search", params={"q": "dune"})
    assert "Dune.2021.A" in resp.text and "Dune.2021.B" in resp.text


def _typed(title, category):
    return SearchResult(title=title, size=1, seeders=5, leechers=0, source="t1",
                        category=category, download_url="magnet:?xt=urn:btih:" + title)


def test_search_all_hides_non_video_results():
    client, _ = _make([_typed("Dune.2021.1080p", Category.MOVIES),
                       _typed("Hans.Zimmer.Dune.OST.2021.FLAC", Category.OTHER)])
    resp = client.get("/search", params={"q": "dune", "cat": "all"})
    assert "Dune.2021.1080p" in resp.text
    assert "Hans.Zimmer.Dune.OST.2021.FLAC" not in resp.text
    assert "1 resultat hors sujet masque" in resp.text


def test_search_show_all_reveals_non_video_results():
    client, _ = _make([_typed("Hans.Zimmer.Dune.OST.2021.FLAC", Category.OTHER)])
    resp = client.get("/search", params={"q": "dune", "cat": "all", "show_all": "1"})
    assert "Hans.Zimmer.Dune.OST.2021.FLAC" in resp.text
