from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from fakes import CtxBase, TransmissionBase
from fastapi.testclient import TestClient

from torsearch.config import Config
from torsearch.db.database import Database
from torsearch.jellyfin.client import JellyfinItem
from torsearch.library.completion import CompletionReport, LibraryCompletion, SagaGap, SeriesGap
from torsearch.library.movies import MovieLibrary
from torsearch.library.series import SeriesLibrary
from torsearch.models import EpisodeInfo, MediaResult, SeasonInfo
from torsearch.search.service import SearchService
from torsearch.web.auth import AuthSettings
from torsearch.web.routes import create_app


def _media(i, title, kind="movie"):
    return MediaResult(tmdb_id=i, media_type=kind, title=title, original_title=f"{title} VO", year="2020",
                       poster_path="/p.jpg")


REPORT = CompletionReport(
    at=datetime.now(UTC),
    sagas=[SagaGap(id=86, name="Dune - Saga", owned=1, total=3, missing=[_media(2, "Dune 2"), _media(3, "Dune 3")])],
    series=[
        SeriesGap(show=_media(7, "Lost", "tv"), holes=["S01E02"], following=["S03E01", "S03E02"]),
        SeriesGap(show=_media(8, "<b>Dark</b>", "tv"), holes=[], following=["S02E01"]),
        SeriesGap(show=_media(9, "Trous", "tv"), holes=["S01E04"], following=[]),
    ],
    renumbered=["One Piece"], failed=2,
)


class Service:
    enabled = True


def _eps(season, *numbers):
    return [f"S{season:02d}E{n:02d}" for n in numbers]


class Jelly(Service):
    base_url = "http://jf"

    def __init__(self):
        self.have: dict[str, str] = {}
        self.down = False
        self.episodes = {"t7": set(_eps(1, 1, 3) + _eps(2, 1)), "t8": set(_eps(1, 1)), "t9": set(_eps(1, 1, 2, 3, 5))}

    async def owned(self):
        return {} if self.down else self.have

    async def owned_or_none(self):
        return None if self.down else self.have

    async def items_or_none(self):
        return None if self.down else [
            JellyfinItem(id=k, name=k, media_type="tv", tmdb_id=k[1:]) for k in self.episodes]

    async def episodes_or_none(self, item_id):
        return self.episodes[item_id]


class Tmdb(Service):
    shows = {7: ("Lost", {1: 3, 2: 1, 3: 2}), 8: ("<b>Dark</b>", {1: 1, 2: 1}), 9: ("Trous", {1: 5})}

    async def seasons(self, tv_id):
        return [SeasonInfo(season_number=n, episode_count=count, episodes=[
            EpisodeInfo(season_number=n, episode_number=e, code=f"S{n:02d}E{e:02d}", air_date="2020-01-01")
            for e in range(1, count + 1)]) for n, count in self.shows[tv_id][1].items()]

    async def get_details(self, media_type, tmdb_id):
        return _media(tmdb_id, self.shows[tmdb_id][0], "tv")


class Transmission(TransmissionBase):
    names: list[str] = []
    down = False

    async def list_torrents(self):
        if self.down:
            raise RuntimeError("down")
        return [SimpleNamespace(name=n) for n in self.names]


class Ctx(CtxBase):
    def __init__(self):
        self.search_service = SearchService([])
        self.transmission = Transmission()
        self.config = Config()
        self.tmdb = Tmdb()
        self.jellyfin = Jelly()

    def update_settings(self, config):
        self.config = config


class Monitor:
    woken = 0

    def wake(self):
        self.woken += 1


def _setup(tmp_path, report=REPORT, auth=None):
    db = Database(tmp_path / "t.db")
    store = db.collection("completion")
    if report is not None:
        store.upsert("report", report.model_dump(mode="json"))
    completion = LibraryCompletion(store, db.collection("movie_sagas"))
    scans: list[set] = []
    completion.start = lambda j, t, followed=(), now=None: scans.append(set(followed)) or True  # type: ignore
    movies, series = MovieLibrary(db.collection("movies")), SeriesLibrary(db.collection("series"))
    ctx, app_kwargs = Ctx(), {"auth": auth} if auth else {}
    app = create_app(ctx, library=movies, series_library=series, completion=completion, **app_kwargs)
    app.state.monitor = Monitor()
    return TestClient(app), ctx, movies, series, completion, scans, app.state.monitor


def test_page_lists_the_gaps(tmp_path):
    client, *_, scans, _ = _setup(tmp_path)
    html = client.get("/discover/complete").text
    assert "Dune - Saga" in html and "Dune 2" in html and "1 / 3" in html
    assert "saison 3 (2 episodes)" in html and "S01E02" in html
    assert "&lt;b&gt;Dark" in html and "<b>Dark" not in html
    assert "One Piece" in html and "2 oeuvre(s) non verifiee(s)" in html
    assert scans == []  # fresh result
    assert "/discover/complete" in client.get("/discover").text


def test_first_visit_and_old_result_start_a_scan(tmp_path):
    client, *_, scans, _ = _setup(tmp_path, report=None)
    client.get("/discover/complete")
    assert len(scans) == 1
    old = REPORT.model_copy(update={"at": datetime.now(UTC) - timedelta(days=2)})
    client, *_, scans, _ = _setup(tmp_path, report=old)
    client.get("/discover/complete")
    assert len(scans) == 1


def test_no_scan_without_jellyfin_or_tmdb(tmp_path):
    client, ctx, *_, scans, _ = _setup(tmp_path, report=None)
    ctx.jellyfin.enabled = False
    assert "Jellyfin" in client.get("/discover/complete").text
    client.post("/discover/complete/scan")
    assert scans == []


def test_scan_button_leaves_followed_series_out(tmp_path):
    client, _, _, series, _, scans, _ = _setup(tmp_path)
    client.post("/discover/complete/series/8/watch", data={"mode": "next"})
    client.post("/discover/complete/scan")
    assert scans == [{8}]


def test_watch_one_movie_then_the_whole_saga(tmp_path):
    client, ctx, movies, _, _, _, monitor = _setup(tmp_path)
    html = client.post("/discover/complete/saga/86/watch", data={"movie": "2"}).text
    assert [m.tmdb_id for m in movies.list()] == [2]
    [movie] = movies.list()
    assert (movie.title, movie.original_title, movie.year, movie.status) == ("Dune 2", "Dune 2 VO", "2020", "wanted")
    assert "Dune - Saga" in html and "Dune 3" in html
    assert ctx.config.monitor.enabled and monitor.woken == 1
    html = client.post("/discover/complete/saga/86/watch").text
    assert [m.tmdb_id for m in movies.list()] == [2, 3]
    assert "Dune - Saga" not in html.split("Series incompletes")[0].split("Sagas incompletes")[1]


def test_unknown_work_adds_nothing(tmp_path):
    client, _, movies, series, *_ = _setup(tmp_path)
    client.post("/discover/complete/saga/99/watch")
    client.post("/discover/complete/saga/86/watch", data={"movie": "77"})
    client.post("/discover/complete/series/99/watch", data={"mode": "all"})
    client.post("/discover/complete/series/7/watch", data={"mode": "tout"})
    assert movies.list() == [] and series.list() == []


def test_following_the_rest_leaves_older_gaps_alone(tmp_path):
    client, _, _, series, *_ = _setup(tmp_path)
    client.post("/discover/complete/series/7/watch", data={"mode": "next"})
    assert series.get(7).skipped == ["S01E02"] and series.get(7).grabbed == []
    assert series.get(7).original_title == "Lost VO"


def test_completing_a_series_chases_everything(tmp_path):
    client, _, _, series, *_ = _setup(tmp_path)
    html = client.post("/discover/complete/series/7/watch", data={"mode": "all"}).text
    assert series.get(7).grabbed == [] and series.get(7).skipped == []
    assert "Lost" in html.split("Sagas incompletes")[0]  # the confirmation
    assert 'series/7/watch' not in html


def test_buttons_match_the_gap(tmp_path):
    html = _setup(tmp_path)[0].get("/discover/complete").text
    assert html.count('value="next"') == 2  # Lost and Dark, not "Trous"
    assert html.count('value="all"') == 2  # Lost and Trous


def test_movie_now_in_jellyfin_leaves_the_page(tmp_path):
    client, ctx, movies, *_ = _setup(tmp_path)
    ctx.jellyfin.have = {"movie:2": "x"}
    assert "Dune 2" not in client.get("/discover/complete").text
    client.post("/discover/complete/saga/86/watch")
    assert [m.tmdb_id for m in movies.list()] == [3]


def test_older_gaps_are_read_again_when_clicking(tmp_path):
    client, ctx, _, series, *_ = _setup(tmp_path)
    ctx.jellyfin.episodes["t7"] = set(_eps(2, 1))  # season 1 deleted since the scan
    client.post("/discover/complete/series/7/watch", data={"mode": "next"})
    assert series.get(7).skipped == _eps(1, 1, 2, 3)


def test_movie_already_in_transmission_is_not_added(tmp_path):
    client, ctx, movies, *_ = _setup(tmp_path)
    ctx.transmission.names = ["Dune.2.2020.MULTi.1080p.WEB-GRP"]
    html = client.post("/discover/complete/saga/86/watch").text
    assert [m.tmdb_id for m in movies.list()] == [3]
    assert "deja dans Transmission" in html


def test_nothing_is_added_when_a_service_does_not_answer(tmp_path):
    client, ctx, movies, series, *_ = _setup(tmp_path)
    ctx.transmission.down = True
    assert "ne repond pas" in client.post("/discover/complete/saga/86/watch").text
    ctx.transmission.down, ctx.jellyfin.down = False, True
    assert "ne repond pas" in client.post("/discover/complete/saga/86/watch").text
    assert "ne repond pas" in client.post("/discover/complete/series/7/watch", data={"mode": "all"}).text
    assert movies.list() == [] and series.list() == []


def test_ignore_and_restore(tmp_path):
    client, *_ = _setup(tmp_path)
    html = client.post("/discover/complete/ignore", data={"key": "saga:86"}).text
    assert "Dune 2" not in html and "Dune - Saga" in html  # listed among the ignored ones
    client.post("/discover/complete/ignore", data={"key": "n'importe quoi"})
    html = client.post("/discover/complete/restore", data={"key": "saga:86"}).text
    assert "Dune 2" in html and "Ignores" not in html


def test_status_polls_until_the_scan_ends(tmp_path):
    client, *_, completion, _, _ = _setup(tmp_path)
    assert 'hx-get="/discover/complete/body"' in client.get("/discover/complete/status").text
    type(completion).running, saved = property(lambda self: True), type(completion).running
    try:
        assert "every 2s" in client.get("/discover/complete/status").text
        assert "every 2s" in client.get("/discover/complete").text
    finally:
        type(completion).running = saved


def test_admin_only(tmp_path):
    client, *_ = _setup(tmp_path, auth=AuthSettings(enabled=True, username="a", password="b", secret_key="k" * 32))
    assert client.get("/discover/complete", follow_redirects=False).status_code in (302, 303, 307)



def _days_ago(n):
    return (datetime.now(UTC).date() - timedelta(days=n)).isoformat()


def _next(i, title, days):
    return SeriesGap(show=_media(i, title, "tv"), holes=[], following=["S02E01"], newest=_days_ago(days))


def _film(i, title, days):
    return _media(i, title).model_copy(update={"released": _days_ago(days)})


def _summary(tmp_path, series=(), sagas=()):
    report = CompletionReport(at=datetime.now(UTC), series=list(series), sagas=list(sagas))
    client, ctx, *_ = _setup(tmp_path, report=report)
    return client, ctx, client.get("/discover/complete/summary").text


def test_summary_names_the_latest_sequels_newest_first(tmp_path):
    saga = SagaGap(id=86, name="Dune - Saga", owned=1, total=4, last_owned=_days_ago(700), missing=[
        _film(1, "Avant Dune", 900), _film(2, "Dune 2", 500), _film(3, "Dune 3", 30)])
    gap = SeriesGap(show=_media(9, "Trous", "tv"), holes=["S01E04"], following=[])
    client, ctx, html = _summary(
        tmp_path, [_next(6, "Vieille", 400), _next(7, "Lost", 200), _next(8, "<b>Dark</b>", 3), gap], [saga])
    assert "La suite est sortie" in html and 'href="/discover/complete"' in html
    assert html.index("&lt;b&gt;Dark") < html.index("Dune 3") < html.index("Lost")
    # Out for more than a year, or missing before what is owned: on the page only.
    assert all(title not in html for title in ("Vieille", "Trous", "Avant Dune", "Dune 2", "autre"))
    client.post("/discover/complete/series/7/watch", data={"mode": "next"})
    client.post("/discover/complete/ignore", data={"key": "tv:8"})
    ctx.jellyfin.have = {"movie:3": "x"}
    assert client.get("/discover/complete/summary").text.strip() == ""


def test_summary_shortens_a_long_list(tmp_path):
    html = _summary(tmp_path, [_next(i, f"Serie {i}", i) for i in range(20, 27)])[2]
    assert "Serie 22" in html and "Serie 23" not in html and "4 autres" in html


def test_summary_is_silent_without_result_or_with_one_from_before(tmp_path):
    client, *_, scans, _ = _setup(tmp_path, report=None)
    assert client.get("/discover/complete/summary").text.strip() == "" and scans == []
    assert _setup(tmp_path)[0].get("/discover/complete/summary").text.strip() == ""  # stored by v0.27


def test_pages_load_the_summary(tmp_path):
    client, *_ = _setup(tmp_path)
    for page in ("/discover", "/surveillance"):
        assert 'hx-get="/discover/complete/summary"' in client.get(page).text
