"""A quality chosen for one movie or series, and what the trackers offer in each quality."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fakes import CtxBase, JellyfinBase, SearchBase, TmdbBase, TransmissionBase
from fastapi.testclient import TestClient

from torsearch.config import Config, LibraryConfig, MonitorConfig, PathsConfig
from torsearch.db.database import Database
from torsearch.library.movies import MovieLibrary
from torsearch.library.series import SeriesLibrary
from torsearch.models import Category, EpisodeInfo, MediaResult, SearchResult, SeasonInfo, WantedMovie, WantedSeries
from torsearch.monitor.history import MonitorHistory, MonitorRecord
from torsearch.monitor.runner import run_movie_cycle, run_series_cycle
from torsearch.monitor.schedule import SearchSchedule, movie_signature, series_signature
from torsearch.search.availability import movie_options, series_options
from torsearch.search.outages import TrackerOutages
from torsearch.search.service import SearchService, title_queries
from torsearch.web.routes import create_app

NOW = datetime.now(UTC)
GB = 10**9


def _res(title, size=5 * GB, seeders=10):
    return SearchResult(title=title, size=size, seeders=seeders, leechers=0, source="t", category=Category.MOVIES,
                        download_url=f"https://tracker/dl?passkey=SECRET&t={title}", infohash=f"hash-{title}")


UHD = _res("Dune.2021.MULTi.2160p.WEB.H265-A", 18 * GB, 42)
UHD_VOSTFR = _res("Dune.2021.VOSTFR.2160p.WEB.H265-B", 15 * GB, 900)
HD = _res("Dune.2021.MULTi.1080p.WEB.H264-C", 8 * GB, 130)
HD_FEW = _res("Dune.2021.MULTi.1080p.WEB.H264-D", 7 * GB, 3)
OTHER = _res("Dune.Part.Two.2024.MULTi.720p.WEB-E")


def _movie(**kw):
    return WantedMovie(tmdb_id=1, title="Dune", year="2021", added_at=NOW, **kw)


def _series(**kw):
    return WantedSeries(tmdb_id=7, title="Lost", year="2004", added_at=NOW, **kw)


# --- the profile of one work ---

def test_chosen_quality_narrows_the_profile_and_stops_upgrades():
    profile = LibraryConfig(qualities=["2160p", "1080p"], upgrades=True, min_seeders=3)
    assert profile.for_quality(None) is profile
    narrowed = profile.for_quality("720p")
    assert (narrowed.qualities, narrowed.upgrades, narrowed.min_seeders) == (["720p"], False, 3)


def test_signature_changes_only_with_a_chosen_quality():
    assert "q=" not in movie_signature(_movie()) and "q=" not in series_signature(_series())
    assert movie_signature(_movie(quality="1080p")) != movie_signature(_movie())
    assert series_signature(_series(quality="1080p")) != series_signature(_series())


def test_queries_use_both_titles():
    assert title_queries("Dune", "Dune: VO", "2021") == ["Dune 2021", "Dune: VO 2021"]
    assert title_queries("Lost", "Lost") == ["Lost"]
    assert title_queries("Lost", " ") == ["Lost"]


# --- one line per quality ---

def _options(results, profile=None):
    return {o.quality: o for o in movie_options(results, "Dune", None, "2021", profile or LibraryConfig(), None)}


def test_best_release_of_each_quality():
    options = _options([UHD_VOSTFR, UHD, HD_FEW, HD, OTHER])
    assert list(options) == ["2160p", "1080p", "720p"]  # 480p only when there is one
    assert options["2160p"].release is UHD and options["2160p"].language == "multi"
    assert options["1080p"].release is HD
    assert options["720p"].release is None and not options["720p"].too_large


def test_quality_outside_the_general_profile_is_offered():
    options = _options([HD, _res("Dune.2021.FRENCH.480p.DVDRip-F")], LibraryConfig(qualities=["2160p"]))
    assert options["1080p"].release is HD and options["480p"].release is not None


def test_release_over_the_size_cap_is_not_offered():
    options = _options([UHD, HD], LibraryConfig(max_movie_gb=10))
    assert options["2160p"].release is None and options["2160p"].too_large
    assert options["1080p"].release is HD


def test_episode_is_not_offered_for_a_movie():
    assert _options([_res("Dune.2021.S01E01.MULTi.1080p.WEB-G")])["1080p"].release is None


def test_series_lines_count_the_episodes_found():
    aired = {f"S01E{n:02d}" for n in range(1, 11)} | {"S02E01", "S02E02"}
    results = [_res("Lost.2004.S01.MULTi.1080p.WEB-A", 20 * GB), _res("Lost.2004.S02E01.MULTi.1080p.WEB-A", 2 * GB),
               _res("Lost.2004.S02E02.VOSTFR.2160p.WEB-A", 9 * GB)]
    options = {o.quality: o for o in series_options(results, "Lost", None, "2004", aired,
                                                    LibraryConfig(max_episode_gb=5), None)}
    assert (options["1080p"].episodes, options["1080p"].size, options["1080p"].language) == (11, 2 * GB, "multi")
    assert options["2160p"].episodes == 0 and options["2160p"].too_large
    assert options["720p"].episodes == 0


# --- the surveillance ---

class Search(SearchBase):
    def __init__(self, *results, down=False):
        self.results, self.down, self.queries = list(results), down, []

    def unreachable(self):
        return self.down

    async def search(self, query, category=None, only=None):
        self.queries.append(query)
        return self.results


class Transmission(TransmissionBase):
    def __init__(self, fail=False, on_add=None):
        self.added, self.fail, self.on_add = [], fail, on_add

    async def add(self, url, download_dir=None):
        if self.on_add:
            self.on_add()
        if self.fail:
            raise RuntimeError("refus")
        self.added.append((url, download_dir))
        return SimpleNamespace(id=1, hash_string="abc")


CONFIG = Config(monitor=MonitorConfig(enabled=True), library=LibraryConfig(min_free_gb=0),
                paths=PathsConfig(by_category={"movies": "/films", "tv": "/series"}))


async def _movie_cycle(tmp_path, movie, results, config=CONFIG):
    db = Database(tmp_path / "t.db")
    library, transmission = MovieLibrary(db), Transmission()
    library.add(movie)
    await run_movie_cycle(config, library, Search(*results), transmission, MonitorHistory(db))
    return [url for url, _ in transmission.added], library


@pytest.mark.parametrize(("quality", "expected"), [(None, UHD), ("1080p", HD)])
async def test_movie_is_fetched_in_its_quality(tmp_path, quality, expected):
    added, _ = await _movie_cycle(tmp_path, _movie(quality=quality), [UHD, HD])
    assert added == [expected.download_url]


async def test_movie_waits_for_its_quality(tmp_path):
    added, library = await _movie_cycle(tmp_path, _movie(quality="2160p"), [HD])
    assert added == [] and library.get(1).status == "wanted"


@pytest.mark.parametrize("during", ["Autre", "Dune"])
async def test_movie_sent_by_hand_during_the_cycle_is_not_sent_twice(tmp_path, during):
    db = Database(tmp_path / "t.db")
    library, transmission = MovieLibrary(db), Transmission()
    library.add(WantedMovie(tmdb_id=9, title="Autre", year="2020", added_at=NOW))
    library.add(_movie())

    class Slow(Search):
        async def search(self, query, category=None, only=None):
            if query.startswith(during):  # meanwhile, someone picks a release of Dune
                library.mark_grabbed(1, HD.title, NOW)
            return self.results

    await run_movie_cycle(CONFIG, library, Slow(UHD), transmission, MonitorHistory(db))
    assert transmission.added == []


class Tmdb(TmdbBase):
    known = True

    async def air_dates(self, tv_id):
        return {"S01E01": "2004-01-01", "S01E02": "2004-01-08"}

    async def seasons(self, tv_id):
        return [SeasonInfo(season_number=1, name="Saison 1", episode_count=2, episodes=[
            EpisodeInfo(season_number=1, episode_number=n, code=f"S01E{n:02d}", air_date=f"2004-01-0{n}")
            for n in (1, 2)])]

    async def get_details(self, media_type, tmdb_id):
        if not self.known:
            return None
        title, year = ("Dune", "2021") if media_type == "movie" else ("Lost", "2004")
        return MediaResult(tmdb_id=tmdb_id, media_type=media_type, title=title, original_title=title, year=year,
                           poster_path="/p.jpg")


async def _series_cycle(tmp_path, series, results, config=CONFIG, records=()):
    db = Database(tmp_path / "t.db")
    library, transmission, history = SeriesLibrary(db), Transmission(), MonitorHistory(db)
    library.add(series)
    for record in records:
        history.add(record)
    await run_series_cycle(config, library, Search(*results), transmission, history, tmdb=Tmdb())
    return [url for url, _ in transmission.added]


async def test_series_waits_for_the_episode_in_its_quality(tmp_path):
    first = _res("Lost.2004.S01E01.MULTi.1080p.WEB-A", GB)
    second = _res("Lost.2004.S01E02.MULTi.2160p.WEB-A", GB)
    assert await _series_cycle(tmp_path, _series(quality="1080p"), [first, second]) == [first.download_url]


async def test_new_quality_does_not_fetch_what_we_have_again(tmp_path):
    config = CONFIG.model_copy(update={"library": LibraryConfig(min_free_gb=0, upgrades=True)})
    record = MonitorRecord(search="Lost", title="Lost.2004.S01E01-E02.MULTi.2160p.WEB-A", source="t",
                           download_url="u", kind="grabbed", at=NOW - timedelta(hours=1))
    results = [_res("Lost.2004.S01E01.MULTi.1080p.WEB-A", GB), _res("Lost.2004.S01E02.MULTi.1080p.WEB-A", GB)]
    series = _series(quality="1080p", grabbed=["S01E01", "S01E02"])
    assert await _series_cycle(tmp_path, series, results, config, [record]) == []


# --- the windows ---

class Ctx(CtxBase):
    def __init__(self, search, transmission):
        self.search_service, self.transmission = search, transmission
        self.tmdb, self.jellyfin, self.config = Tmdb(), JellyfinBase(), CONFIG


def _client(tmp_path, *results, down=False, fail=False):
    movies, series = MovieLibrary(tmp_path / "m.json"), SeriesLibrary(tmp_path / "s.json")
    transmission = Transmission(fail)
    client = TestClient(create_app(Ctx(Search(*results, down=down), transmission), library=movies,
                                   series_library=series))
    return SimpleNamespace(http=client, movies=movies, series=series, transmission=transmission)


def _choice(html, quality):
    return html.split(f'value="{quality}:')[1].split('"')[0]


def test_movie_window_opens_without_searching(tmp_path):
    app = _client(tmp_path, HD)
    html = app.http.get("/movies/1/follow").text
    assert 'name="choice" value="" checked' in html and 'hx-get="/movies/1/availability"' in html
    # Inherited from the form, "find button" finds none in the loader: htmx then sends nothing.
    assert 'hx-disabled-elt="this"' in html.split("/movies/1/availability")[1].split(">")[0]
    assert app.http.app.state.ctx.search_service.queries == [] and app.movies.list() == []


def test_movie_lines_hide_the_tracker_url(tmp_path):
    app = _client(tmp_path, UHD, HD)
    html = app.http.get("/movies/1/availability").text
    assert "4K" in html and "18.0 Go" in html and "130 seeders" in html and "sera attendue" in html
    assert "SECRET" not in html and "tracker/dl" not in html


def test_unreachable_trackers_are_not_called_unavailable(tmp_path):
    html = _client(tmp_path, down=True).http.get("/movies/1/availability").text
    assert "Aucun tracker" in html and "pas encore disponible" not in html
    assert 'value="1080p"' in html  # the choice stays possible


def test_available_movie_is_sent_at_once(tmp_path):
    app = _client(tmp_path, UHD, HD)
    rid = _choice(app.http.get("/movies/1/availability").text, "1080p")
    seen = []
    app.transmission.on_add = lambda: seen.append(app.movies.get(1).status)
    resp = app.http.post("/movies/1/follow", data={"choice": f"1080p:{rid}"})
    assert app.transmission.added == [(HD.download_url, "/films/Dune (2021) [tmdbid-1]")]
    movie = app.movies.get(1)
    assert (movie.status, movie.grabbed_title, movie.quality) == ("grabbed", HD.title, "1080p")
    assert seen == ["grabbed"]  # a cycle running meanwhile must not send it too
    assert 'id="media-action-movie-1"' in resp.text and resp.headers["HX-Trigger"] == "movie-followed"


def test_titles_are_escaped(tmp_path):
    app = _client(tmp_path, _res('Dune.2021.MULTi.1080p.WEB-"><b>x'))
    app.movies.add(_movie().model_copy(update={"title": "<b>Dune</b>", "original_title": "Dune"}))
    pages = [app.http.get("/movies/1/follow"), app.http.get("/movies/1/availability"),
             app.http.post("/movies/1/follow", data={"choice": "2160p"})]
    assert all("<b>" not in page.text for page in pages) and "&lt;b&gt;" in pages[1].text


def test_unavailable_quality_is_watched(tmp_path):
    app = _client(tmp_path, HD)
    assert "4K" in app.http.post("/movies/1/follow", data={"choice": "2160p"}).text
    assert app.movies.get(1).quality == "2160p" and app.movies.get(1).status == "wanted"
    app.http.post("/movies/1/follow", data={"choice": ""})
    assert app.movies.get(1).quality is None
    assert app.transmission.added == []


@pytest.mark.parametrize(("fail", "message"), [(True, "refus"), (False, "expire")])
def test_failed_send_keeps_the_movie_watched(tmp_path, fail, message):
    app = _client(tmp_path, HD, fail=fail)
    rid = _choice(app.http.get("/movies/1/availability").text, "1080p") if fail else "gone"
    html = app.http.post("/movies/1/follow", data={"choice": f"1080p:{rid}"}).text
    assert message in html and "reste surveille" in html
    movie = app.movies.get(1)
    assert (movie.status, movie.quality, movie.grabbed_title) == ("wanted", "1080p", None)


def test_movie_already_obtained_is_not_sent_again(tmp_path):
    app = _client(tmp_path, HD)
    app.movies.add(_movie(status="grabbed", grabbed_title=UHD.title, grabbed_at=NOW))
    rid = _choice(app.http.get("/movies/1/availability").text, "1080p")
    assert "deja obtenu" in app.http.post("/movies/1/follow", data={"choice": f"1080p:{rid}"}).text
    assert app.transmission.added == [] and app.movies.get(1).grabbed_title == UHD.title


def test_unknown_quality_is_refused(tmp_path):
    app = _client(tmp_path)
    assert "Qualite inconnue" in app.http.post("/movies/1/follow", data={"choice": "8K"}).text
    assert "Qualite inconnue" in app.http.post("/series/7/follow", data={"mode": "all", "choice": "8K"}).text
    assert app.movies.list() == [] and app.series.list() == []


def test_tmdb_silent_adds_nothing(tmp_path):
    app = _client(tmp_path)
    app.http.app.state.ctx.tmdb.known = False
    assert "TMDB" in app.http.get("/movies/1/follow").text
    assert "TMDB" in app.http.post("/movies/1/follow", data={"choice": "1080p"}).text
    assert app.movies.list() == []


def test_series_keeps_the_chosen_quality(tmp_path):
    app = _client(tmp_path, _res("Lost.2004.S01.MULTi.1080p.WEB-A", 4 * GB))
    assert 'hx-get="/series/7/availability"' in app.http.get("/series/7/follow").text
    lines = app.http.get("/series/7/availability").text
    assert "2/2 episodes" in lines and "2.0 Go/episode" in lines and "SECRET" not in lines
    app.http.post("/series/7/follow", data={"mode": "all", "choice": "1080p"})
    assert app.series.get(7).quality == "1080p"


def test_quality_changes_without_touching_the_seasons(tmp_path):
    app = _client(tmp_path)
    app.series.add(_series(skipped=["S01E01"], quality="1080p"))
    html = app.http.get("/series/7/follow").text
    assert 'value="keep" checked' in html and 'value="1080p" checked' in html
    app.http.post("/series/7/follow", data={"mode": "keep", "choice": "2160p"})
    assert (app.series.get(7).quality, app.series.get(7).skipped) == ("2160p", ["S01E01"])


def test_refused_form_remembers_the_quality(tmp_path):
    html = _client(tmp_path).http.post("/series/7/follow", data={"mode": "seasons", "choice": "2160p"}).text
    assert "au moins une saison" in html and 'value="2160p" checked' in html


def test_movie_page_offers_the_choice_until_it_is_obtained(tmp_path):
    app = _client(tmp_path)
    app.movies.add(_movie(quality="2160p"))
    html = app.http.get("/movies/1").text
    assert "Choisir la qualite" in html and "Qualite : 4K" in html
    app.movies.mark_grabbed(1, UHD.title, NOW)
    assert "Choisir la qualite" not in app.http.get("/movies/1").text




# --- found by the final review ---

async def test_movie_sent_by_hand_during_a_fallback_search_is_not_sent_twice(tmp_path):
    db = Database(tmp_path / "t.db")
    library, transmission, schedule = MovieLibrary(db), Transmission(), SearchSchedule()
    library.add(_movie())
    schedule.mark("movie:1", NOW, movie_signature(library.get(1)))  # not due: only trackers without RSS are asked

    class Slow(Search):
        async def search(self, query, category=None, only=None):
            library.mark_grabbed(1, HD.title, NOW)
            return self.results

    await run_movie_cycle(CONFIG, library, Slow(UHD), transmission, MonitorHistory(db), feed=[OTHER],
                          schedule=schedule, fallback=frozenset({"t"}))
    assert transmission.added == [] and library.get(1).grabbed_title == HD.title


@pytest.mark.parametrize("change", [lambda lib: lib.set_quality(7, "2160p"),
                                    lambda lib: lib.set_skipped(7, ["S01"]), lambda lib: lib.remove(7)])
async def test_series_choice_changed_during_the_search_waits_for_the_next_cycle(tmp_path, change):
    db = Database(tmp_path / "t.db")
    library, transmission = SeriesLibrary(db), Transmission()
    library.add(_series(quality="1080p"))

    class Slow(Search):
        async def search(self, query, category=None, only=None):
            change(library)
            return self.results

    pack = _res("Lost.2004.S01.MULTi.1080p.WEB-A", 2 * GB)
    await run_series_cycle(CONFIG, library, Slow(pack), transmission, MonitorHistory(db), tmdb=Tmdb())
    assert transmission.added == []


def test_unknown_episode_list_is_not_called_unavailable(tmp_path):
    app = _client(tmp_path, _res("Lost.2004.S01.MULTi.1080p.WEB-A", 4 * GB))

    async def silent(tv_id):
        return {}

    app.http.app.state.ctx.tmdb.air_dates = silent
    html = app.http.get("/series/7/availability").text
    assert "disponibilite inconnue" in html and "pas encore disponible" not in html and 'value="1080p"' in html


@pytest.mark.parametrize("path", ["/movies/1/availability", "/series/7/availability"])
def test_silent_tmdb_ends_the_loading_line(tmp_path, path):
    app = _client(tmp_path)
    app.http.app.state.ctx.tmdb.known = False
    resp = app.http.get(path)  # htmx ignores an error answer: the spinner would turn forever
    assert resp.status_code == 200 and "disponibilite inconnue" in resp.text and 'value="2160p"' in resp.text


def test_refused_form_remembers_the_general_setting(tmp_path):
    app = _client(tmp_path)
    app.series.add(_series(quality="1080p"))
    html = app.http.post("/series/7/follow", data={"mode": "seasons", "choice": ""}).text
    assert 'name="choice" value="" checked' in html and 'value="1080p" checked' not in html
    assert "Garder 1080p" in html


def test_paused_and_failing_trackers_together_are_unreachable():
    def service(paused, failing):
        throttles, outages = {}, TrackerOutages()
        found = SearchService([SimpleNamespace(name=n, enabled=True) for n in ("a", "b")], throttles=throttles,
                              outages=outages)
        for name in paused:
            throttles[name].block(60)
        for name in failing:
            outages.failed(name, "timeout", NOW)
        return found

    assert service(["a"], ["b"]).unreachable()
    assert not service(["a"], []).unreachable() and not service([], ["b"]).unreachable()
    assert SearchService([]).unreachable()
