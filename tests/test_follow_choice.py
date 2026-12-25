from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from fakes import CtxBase, JellyfinBase, TmdbBase
from fastapi.testclient import TestClient

from torsearch.config import Config, MonitorConfig
from torsearch.library.following import skipped_for
from torsearch.library.movies import MovieLibrary
from torsearch.library.series import SeriesLibrary
from torsearch.models import EpisodeInfo, MediaResult, SeasonInfo, WantedSeries
from torsearch.web.routes import create_app

TODAY = date(2026, 12, 22)


def _season(n, *dates, count=None):
    return SeasonInfo(season_number=n, name=f"Saison {n}", episode_count=count or len(dates), episodes=[
        EpisodeInfo(season_number=n, episode_number=i, code=f"S{n:02d}E{i:02d}", air_date=d)
        for i, d in enumerate(dates, 1)])


SEASONS = [_season(1, "2020-01-01", "2020-01-08"), _season(2, "2022-01-01"),
           _season(3, "2026-12-21", "2026-12-22", "2099-01-01", None)]


def test_everything():
    assert skipped_for("all", [], set(), TODAY) == []


def test_upcoming_episodes_only():
    # Today's episode is still to come: it may not have been released yet.
    assert skipped_for("upcoming", SEASONS, set(), TODAY) == ["S01E01", "S01E02", "S02E01", "S03E01"]


def test_chosen_seasons_only():
    assert skipped_for("seasons", SEASONS, {2, 3}, TODAY) == ["S01", "S01E01", "S01E02"]


def test_incomplete_season_list_is_refused():
    assert skipped_for("upcoming", [], set(), TODAY) is None
    assert skipped_for("seasons", [], {1}, TODAY) is None
    assert skipped_for("upcoming", [SEASONS[0], _season(2, count=8)], set(), TODAY) is None
    assert skipped_for("seasons", [SEASONS[0], _season(2, count=8)], {1}, TODAY) is None


def test_nothing_chosen_or_unknown_season_is_refused():
    assert skipped_for("seasons", SEASONS, set(), TODAY) is None
    assert skipped_for("seasons", SEASONS, {9}, TODAY) is None
    assert skipped_for("autre", SEASONS, {1}, TODAY) is None


class Tmdb(TmdbBase):
    enabled = True

    def __init__(self):
        self.all_seasons = SEASONS
        self.known = True

    async def get_details(self, media_type, tmdb_id):
        return MediaResult(tmdb_id=7, media_type="tv", title="<i>Lost</i>", original_title="Lost VO", year="2020",
                           poster_path="/p.jpg") if self.known else None

    async def seasons(self, tv_id):
        return self.all_seasons


class Jelly(JellyfinBase):
    base_url = "http://jf"
    enabled = False

    async def owned(self):
        return {"tv:7": "x"}

    async def episodes(self, item_id):
        return {"S01E01", "S01E02"}


class Ctx(CtxBase):
    def __init__(self):
        self.tmdb, self.jellyfin = Tmdb(), Jelly()
        self.config = Config(monitor=MonitorConfig(enabled=True))


def _client(tmp_path, **followed):
    series, ctx = SeriesLibrary(tmp_path / "s.json"), Ctx()
    if followed:
        series.add(WantedSeries(tmdb_id=7, title="Lost", added_at=datetime.now(UTC) - timedelta(days=9), **followed))
    return TestClient(create_app(ctx, library=MovieLibrary(tmp_path / "m.json"), series_library=series)), series, ctx


def test_window_offers_the_choices(tmp_path):
    client, series, _ = _client(tmp_path)
    html = client.get("/series/7/follow").text
    assert 'value="all" checked' in html and 'value="upcoming"' in html
    assert html.count('name="season"') == 3 and "2/2 deja la" in html
    assert "&lt;i&gt;Lost" in html and "<i>Lost" not in html
    assert series.list() == []  # looking adds nothing


def test_follow_adds_the_series_with_its_choice(tmp_path):
    client, series, _ = _client(tmp_path)
    resp = client.post("/series/7/follow", data={"mode": "seasons", "season": ["2", "3"]})
    added = series.get(7)
    assert (added.title, added.original_title, added.year, added.poster_path) == (
        "<i>Lost</i>", "Lost VO", "2020", "/p.jpg")
    assert added.skipped == ["S01", "S01E01", "S01E02"] and added.grabbed == []
    assert 'id="media-action-tv-7"' in resp.text and 'hx-swap-oob="true"' in resp.text
    assert "<i>Lost" not in resp.text
    assert resp.headers["HX-Trigger"] == "series-followed"


def test_new_choice_replaces_the_previous_one(tmp_path):
    client, series, _ = _client(tmp_path, skipped=["S01", "S01E01"], grabbed=["S02E01"])
    html = client.get("/series/7/follow").text
    modes = html.split('name="season"')[0]
    assert 'value="keep" checked' in modes and modes.count("checked") == 1  # saving at once changes nothing
    assert [("checked" in part.split(">")[0]) for part in html.split('name="season"')[1:]] == [False, True, True]
    client.post("/series/7/follow", data={"mode": "all"})
    assert series.get(7).skipped == [] and series.get(7).grabbed == ["S02E01"]


def test_refused_choice_changes_nothing(tmp_path):
    client, series, ctx = _client(tmp_path)
    resp = client.post("/series/7/follow", data={"mode": "seasons"})
    assert "Choisis au moins une saison" in resp.text and "HX-Trigger" not in resp.headers
    ctx.tmdb.all_seasons = []
    assert "TMDB" in client.post("/series/7/follow", data={"mode": "upcoming"}).text
    assert client.post("/series/7/follow", data={"mode": "autre"}).status_code == 200
    ctx.tmdb.known = False
    assert "TMDB" in client.get("/series/7/follow").text
    assert "TMDB" in client.post("/series/7/follow", data={"mode": "all"}).text
    assert series.list() == []


def test_detail_shows_ignored_seasons_apart(tmp_path):
    client, *_ = _client(tmp_path, skipped=["S02", "S02E01"])
    html = client.get("/series/7").text
    assert "Ignoree" in html and "0/1 acquis" not in html
    assert "2/7 episodes acquis" in html  # skipped is not acquired
    assert 'hx-get="/series/7/follow"' in html and "series-followed from:body" in html


def test_asking_for_one_episode_of_an_ignored_season(tmp_path):
    client, series, _ = _client(tmp_path, skipped=["S01", "S01E01", "S01E02"])
    client.post("/series/7/episode/S01E02/toggle")
    assert series.get(7).skipped == ["S01E01"] and series.get(7).grabbed == []


def _ticked(html):
    return [("checked" in part.split(">")[0]) for part in html.split('name="season"')[1:]]


def test_partly_left_out_season_is_not_ticked_for_the_user(tmp_path):
    # Saving it ticked would bring its left-out episodes back.
    client, *_ = _client(tmp_path, skipped=["S03E01"], grabbed=["S03E02"])
    html = client.get("/series/7/follow").text
    assert _ticked(html) == [True, True, False] and "1 ignore" in html


def test_asking_for_one_episode_keeps_later_ones_left_out(tmp_path):
    client, series, ctx = _client(tmp_path, skipped=["S02"])  # announced without episodes back then
    ctx.tmdb.all_seasons = [_season(2, "2022-01-01", "2022-01-08", "2022-01-15")]
    client.post("/series/7/episode/S02E02/toggle")
    assert series.get(7).skipped == ["S02E01", "S02E03"] and series.get(7).grabbed == []


def test_episode_of_season_100_does_not_touch_season_10(tmp_path):
    client, series, _ = _client(tmp_path, skipped=["S10", "S10E01", "S100E01"])
    client.post("/series/7/episode/S100E01/toggle")
    assert series.get(7).skipped == ["S10", "S10E01"]
