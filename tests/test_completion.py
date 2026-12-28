from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from fakes import JellyfinBase, TmdbBase

from torsearch.db.database import Database
from torsearch.jellyfin.client import JellyfinItem
from torsearch.library.completion import LibraryCompletion, ScanFailed, describe_episodes, scan
from torsearch.models import EpisodeInfo, MediaResult, SeasonInfo


def _movie(i, title, year):
    return MediaResult(tmdb_id=i, media_type="movie", title=title, year=year,
                       released=f"{year}-06-01" if year else None)


def _season(n, episodes, air="2020-01-01", count=None):
    return SeasonInfo(season_number=n, episode_count=count or episodes, episodes=[
        EpisodeInfo(season_number=n, episode_number=e, code=f"S{n:02d}E{e:02d}", air_date=air)
        for e in range(1, episodes + 1)
    ])


def _eps(season, *numbers):
    return {f"S{season:02d}E{n:02d}" for n in numbers}


class Jelly(JellyfinBase):
    enabled = True

    def __init__(self, items, episodes=None):
        self.items, self.eps = items, episodes or {}

    async def items_or_none(self):
        return self.items

    async def episodes_or_none(self, item_id):
        return self.eps.get(item_id)


class Tmdb(TmdbBase):
    enabled = True

    def __init__(self, saga_ids=None, sagas=None, seasons=None):
        self.saga_ids, self.sagas, self.all_seasons = saga_ids or {}, sagas or {}, seasons or {}
        self.asked: list[int] = []

    async def saga_id(self, movie_id):
        self.asked.append(movie_id)
        return self.saga_ids.get(movie_id)

    async def saga(self, saga_id):
        return self.sagas.get(saga_id)

    async def seasons(self, tv_id):
        return self.all_seasons.get(tv_id, [])

    async def get_details(self, media_type, tmdb_id):
        return MediaResult(tmdb_id=tmdb_id, media_type="tv", title=f"Serie {tmdb_id}", original_title="Orig",
                           year="2020", poster_path="/p.jpg")


DUNE = ("Dune - Saga", [_movie(1, "Dune", "2021"), _movie(2, "Dune 2", "2024")])


def _film(i, name="Dune", year=2021):
    return JellyfinItem(id=f"m{i}", name=name, media_type="movie", year=year, tmdb_id=str(i) if i else None)


def _show(i, item_id=None):
    return JellyfinItem(id=item_id or f"t{i}", name=f"Serie {i}", media_type="tv", year=2020, tmdb_id=str(i))


async def test_missing_movie_of_a_saga():
    report = await scan(Jelly([_film(1), _film(5, "Seul", 1999)]), Tmdb({1: 86, 5: 0}, {86: DUNE}))
    [saga] = report.sagas
    assert (saga.id, saga.name, saga.owned, saga.total) == (86, "Dune - Saga", 1, 2)
    assert [m.tmdb_id for m in saga.missing] == [2]
    assert report.failed == 0


async def test_complete_saga_is_not_listed_and_fullest_comes_first():
    parts = [_movie(i, f"F{i}", "2000") for i in range(10, 14)]
    tmdb = Tmdb({1: 86, 2: 86, 10: 5, 20: 6, 21: 6}, {
        86: DUNE, 5: ("Peu", parts),
        6: ("Presque", [_movie(20, "A", "2001"), _movie(21, "B", "2002"), _movie(22, "C", "2003")]),
    })
    report = await scan(Jelly([_film(1), _film(2), _film(10), _film(20), _film(21)]), tmdb)
    assert [s.name for s in report.sagas] == ["Presque", "Peu"]


async def test_movie_without_tmdb_id_is_recognised_by_title_and_year():
    jelly = Jelly([_film(1), _film(None, "DUNE 2", 2023)])
    assert (await scan(jelly, Tmdb({1: 86}, {86: DUNE}))).sagas == []
    other = Jelly([_film(1), _film(None, "Dune 2", 1984)])
    assert len((await scan(other, Tmdb({1: 86}, {86: DUNE}))).sagas) == 1


async def test_new_season_and_older_gaps_are_told_apart():
    tmdb = Tmdb(seasons={7: [_season(1, 2), _season(2, 3), _season(3, 2), _season(4, 2, air="2999-01-01")]})
    report = await scan(Jelly([_show(7)], {"t7": _eps(1, 1) | _eps(2, 1, 2)}), tmdb)
    [gap] = report.series
    assert gap.holes == ["S01E02"] and gap.following == ["S02E03", "S03E01", "S03E02"]
    assert gap.show.title == "Serie 7" and gap.show.original_title == "Orig"


async def test_complete_series_and_empty_folder_are_not_listed():
    tmdb = Tmdb(seasons={7: [_season(1, 2)], 8: [_season(1, 2)]})
    jelly = Jelly([_show(7), _show(8)], {"t7": _eps(1, 1, 2) | {"S00E05"}, "t8": set()})
    report = await scan(jelly, tmdb)
    assert report.series == [] and report.failed == 0 and report.renumbered == []


async def test_two_folders_of_a_series_add_up():
    jelly = Jelly([_show(7, "a"), _show(7, "b")], {"a": _eps(1, 1), "b": _eps(1, 2)})
    assert (await scan(jelly, Tmdb(seasons={7: [_season(1, 2)]}))).series == []


async def test_unidentified_folder_of_the_same_series_is_reported_never_offered():
    lost = JellyfinItem(id="x", name="SERIE 7", media_type="tv", year=2021)
    jelly = Jelly([_show(7), lost], {"t7": _eps(1, 1), "x": _eps(1, 2)})
    report = await scan(jelly, Tmdb(seasons={7: [_season(1, 2)]}))
    assert report.series == [] and report.renumbered == ["Serie 7"]


async def test_other_numbering_is_reported_never_offered():
    jelly = Jelly([_show(7)], {"t7": _eps(1, *range(1, 25))})
    report = await scan(jelly, Tmdb(seasons={7: [_season(1, 12), _season(2, 12)]}))
    assert report.series == [] and report.renumbered == ["Serie 7"]


async def test_unknown_is_not_missing():
    # 7: Jellyfin mute; 8: TMDB mute; 9: a season failed to load; 10: whole answer
    tmdb = Tmdb({1: None}, seasons={7: [_season(1, 2)], 9: [_season(1, 2), _season(2, 0, count=8)],
                                    10: [_season(1, 2)]})
    jelly = Jelly([_film(1), _show(7), _show(8), _show(9), _show(10)],
                  {"t8": _eps(1, 1), "t9": _eps(1, 1), "t10": _eps(1, 1)})
    report = await scan(jelly, tmdb)
    assert report.failed == 4
    assert [g.show.tmdb_id for g in report.series] == [10]


async def test_tracked_works_are_not_scanned():
    tmdb = Tmdb(seasons={7: [_season(1, 2)]})
    report = await scan(Jelly([_show(7)], {"t7": _eps(1, 1)}), tmdb, followed={7})
    assert report.series == []


async def test_scan_fails_when_nothing_answers():
    for jelly, tmdb in ((Jelly(None), Tmdb()), (Jelly([_film(1), _show(2)], {"t2": _eps(1, 1)}), Tmdb())):
        try:
            await scan(jelly, tmdb)
        except ScanFailed:
            continue
        raise AssertionError("scan should have failed")


def test_describe_episodes():
    assert describe_episodes(["S02E03", "S03E01", "S03E02"]) == "S02E03, saison 3 (2 episodes)"
    assert describe_episodes([]) == ""


def _completion(tmp_path):
    db = Database(tmp_path / "t.db")
    return LibraryCompletion(db.collection("completion"), db.collection("movie_sagas"))


async def _run(completion, jelly, tmdb, now=None):
    completion.start(jelly, tmdb, now=now)
    await completion.wait()


async def test_result_is_kept_and_saga_ids_are_cached(tmp_path):
    completion, tmdb = _completion(tmp_path), Tmdb({1: 86}, {86: DUNE})
    assert completion.report() is None and completion.is_stale()
    await _run(completion, Jelly([_film(1)]), tmdb)
    again = _completion(tmp_path)  # restart
    report = again.report()
    assert report is not None and report.sagas[0].missing[0].title == "Dune 2"
    assert not again.is_stale()
    assert again.is_stale(datetime.now(UTC) + timedelta(hours=25))
    await _run(again, Jelly([_film(1)]), tmdb)
    assert tmdb.asked == [1]
    await _run(again, Jelly([_film(1)]), tmdb, now=datetime.now(UTC) + timedelta(days=31))
    assert tmdb.asked == [1, 1]


async def test_failed_scan_keeps_the_last_result(tmp_path):
    completion = _completion(tmp_path)
    await _run(completion, Jelly([_film(1)]), Tmdb({1: 86}, {86: DUNE}))
    await _run(completion, Jelly(None), Tmdb())
    assert "Jellyfin" in completion.error
    assert completion.report().sagas
    await _run(completion, Jelly([_film(1)]), Tmdb({1: 86}, {86: DUNE}))
    assert completion.error == ""


async def test_unexpected_error_ends_the_scan(tmp_path):
    class Broken(Jelly):
        async def items_or_none(self):
            raise RuntimeError("boum")

    completion = _completion(tmp_path)
    await _run(completion, Broken([]), Tmdb())
    assert completion.error and not completion.running


async def test_only_one_scan_at_a_time_and_stop(tmp_path):
    class Slow(Jelly):
        async def items_or_none(self):
            await asyncio.sleep(30)

    completion = _completion(tmp_path)
    assert completion.start(Slow([]), Tmdb()) is True
    assert completion.running
    assert completion.start(Slow([]), Tmdb()) is False
    await completion.stop()
    assert not completion.running


def test_ignore_and_restore(tmp_path):
    completion = _completion(tmp_path)
    completion.ignore("saga:86", "Dune - Saga")
    assert _completion(tmp_path).ignored() == {"saga:86": "Dune - Saga"}
    completion.restore("saga:86")
    assert completion.ignored() == {}


async def test_a_sequel_is_newer_than_the_last_owned_movie():
    parts = [_movie(1, "Un", "2001"), _movie(2, "Deux", "2004"), _movie(3, "Trois", "2009"), _movie(4, "Quatre", None)]
    report = await scan(Jelly([_film(2, "Deux", 2004)]), Tmdb({2: 5}, {5: ("Saga", parts)}))
    [saga] = report.sagas
    assert [m.tmdb_id for m in saga.missing] == [1, 3, 4]
    assert [m.tmdb_id for m in saga.sequels] == [3]


async def test_the_newest_sequel_comes_first():
    tmdb = Tmdb({1: 86, 11: 5, 20: 6}, {
        86: DUNE,  # sequel of 2024
        5: ("Avant", [_movie(10, "A", "1990"), _movie(11, "B", "1995")]),  # only an older gap
        6: ("Ancienne", [_movie(20, "C", "1980"), _movie(21, "D", "1983")]),
    }, seasons={7: [_season(1, 3)], 8: [_season(1, 2)], 9: [_season(1, 1), _season(2, 2, air="2026-03-01")]})
    jelly = Jelly([_film(1), _film(11, "B", 1995), _film(20, "C", 1980), _show(7), _show(8), _show(9)],
                  {"t7": _eps(1, 1, 3), "t8": _eps(1, 1), "t9": _eps(1, 1)})
    report = await scan(jelly, tmdb)
    assert [(s.name, s.newest) for s in report.sagas] == [
        ("Dune - Saga", "2024-06-01"), ("Ancienne", "1983-06-01"), ("Avant", None)]
    assert [(g.show.tmdb_id, g.newest) for g in report.series] == [(9, "2026-03-01"), (8, "2020-01-01"), (7, None)]


async def test_a_tmdb_outage_keeps_the_last_result_even_with_known_sagas(tmp_path):
    completion = _completion(tmp_path)
    jelly = Jelly([_film(1), _film(2), _film(5, "Seul", 1999), _show(7)], {"t7": _eps(1, 1)})
    parts = ("Dune - Saga", [*DUNE[1], _movie(3, "Dune 3", "2026")])
    await _run(completion, jelly, Tmdb({1: 86, 2: 86, 5: 0}, {86: parts}, seasons={7: [_season(1, 2)]}))
    assert completion.report().sagas and completion.report().series
    await _run(completion, jelly, Tmdb())  # saga ids are cached: only the saga and the series fail
    assert completion.error and completion.report().sagas and completion.report().series
