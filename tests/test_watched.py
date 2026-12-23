"""Watched movies and seasons: who saw them, which torrent holds them, what may be deleted."""

import httpx
import pytest
import respx

from torsearch.config import JellyfinConfig
from torsearch.jellyfin.client import JellyfinClient, LibraryFile, WatchReport
from torsearch.library.watched import build_watched, holds
from torsearch.transmission.client import TorrentInfo

GB = 1024**3


def _t(id, name, d="/downloads/disk1/Films", h=None):
    return TorrentInfo(id=id, name=name, percent=100.0, status="seeding", down_rate=0, up_rate=0,
                       size=1, info_hash=h or f"h{id}", download_dir=d)


def _movie(id, name, *paths, size=GB, tmdb="1"):
    return LibraryFile(id=id, kind="movie", name=name, year=2020, tmdb_id=tmdb, size=size,
                       paths=paths or (f"/media/disk1/Films/{name}.mkv",))


def _ep(id, season, number, path=None, series="S", tmdb="7", size=GB, last=None):
    return LibraryFile(id=id, kind="episode", name="Show", tmdb_id=tmdb, size=size, series_id=series,
                       season=season, episode=number, episode_end=last,
                       paths=(path or f"/media/disk2/Show/Show.S{season:02d}.1080p-X/e{number}.mkv",))


def _report(files, played=None, started=None):
    return WatchReport(files=files, played=played or {}, started=started or {})


PACK = _t(9, "Show.S01.1080p-X", "/downloads/disk2/Show")


def test_torrent_is_found_by_path_whatever_the_mount_root():
    film = "/media/disk1/Films/Heat.mkv"
    assert holds(_t(1, "Heat.mkv", "/downloads/disk1/Films/"), film)
    assert holds(_t(1, "Show.S01", "/downloads/disk2/Show"), "/media/disk2/Show/Show.S01/e1.mkv")
    assert not holds(_t(1, "Heat.mkv", "/downloads/disk2/Films"), film)  # another disk
    assert not holds(_t(1, "Heat", "/downloads/disk1/Films"), film)
    assert not holds(_t(1, "Heat.mkv", ""), film)
    assert not holds(_t(1, "", "/downloads/disk1"), film)


def test_movie_lists_who_saw_it_and_who_did_not_finish():
    report = _report([_movie("a", "Heat"), _movie("b", "Dune", size=5 * GB), _movie("c", "Jamais vu")],
                     played={"Ana": {"a": "2026-11-29T23:36:26.8Z", "b": ""}, "Bob": {"a": "2026-12-01T08:00:00Z"}},
                     started={"Cleo": {"a"}})
    works = build_watched(report, [_t(1, "Heat.mkv"), _t(2, "Dune.mkv")])
    assert [w.title for w in works] == ["Dune", "Heat"]  # biggest first
    heat = works[1]
    assert heat.viewers == ["Ana", "Bob"] and heat.unfinished == ["Cleo"]
    assert heat.last_watched == "01/12/2026" and works[0].last_watched == ""
    assert heat.key == "movie:a" and heat.blocked is None and [t.id for t in heat.torrents] == [1]


def test_season_needs_one_person_who_saw_every_episode():
    files = [_ep("e1", 1, 1), _ep("e2", 1, 2)]
    split = _report(files, played={"Ana": {"e1": ""}, "Bob": {"e2": ""}})
    assert build_watched(split, [PACK]) == []
    [work] = build_watched(_report(files, played={"Ana": {"e1": "", "e2": ""}, "Bob": {"e2": ""}}), [PACK])
    assert work.kind == "season" and work.scope == "Saison 1" and work.size == 2 * GB
    assert work.viewers == ["Ana"] and work.unfinished == ["Bob"]
    assert work.episodes == {"S01E01", "S01E02"} and work.tmdb_ids == {"7"} and work.blocked is None


def test_double_episode_covers_both_numbers():
    [work] = build_watched(_report([_ep("e1", 1, 1, last=2)], played={"Ana": {"e1": ""}}), [PACK])
    assert work.episodes == {"S01E01", "S01E02"}


def test_file_without_torrent_blocks_the_whole_work():
    files = [_ep("e1", 1, 1), _ep("e2", 1, 2, path="/media/disk2/Show/autre/e2.mkv")]
    [work] = build_watched(_report(files, played={"Ana": {"e1": "", "e2": ""}}), [PACK])
    assert "torrent" in work.blocked


def test_every_version_of_a_movie_needs_its_torrent():
    movie = _movie("a", "Heat", "/media/disk1/Films/Heat.mkv", "/media/disk1/Films/Heat.4K.mkv")
    report = _report([movie], played={"Ana": {"a": ""}})
    assert build_watched(report, [_t(1, "Heat.mkv")])[0].blocked
    both = build_watched(report, [_t(1, "Heat.mkv"), _t(2, "Heat.4K.mkv")])[0]
    assert both.blocked is None and [t.id for t in both.torrents] == [1, 2]


def test_torrent_shared_with_another_season_is_never_deletable():
    pack = _t(9, "Show.S01-S02", "/downloads/disk2/Show")
    files = [_ep("e1", 1, 1, "/media/disk2/Show/Show.S01-S02/a.mkv"),
             _ep("e2", 2, 1, "/media/disk2/Show/Show.S01-S02/b.mkv")]
    [work] = build_watched(_report(files, played={"Ana": {"e1": ""}}), [pack])
    assert "autre" in work.blocked


def test_seasons_sharing_a_torrent_are_one_line_once_all_seen():
    """A complete-series torrent cannot be deleted by halves."""
    pack = _t(9, "Show.S01-S02", "/downloads/disk2/Show")
    files = [_ep("e1", 1, 1, "/media/disk2/Show/Show.S01-S02/a.mkv"),
             _ep("e2", 2, 1, "/media/disk2/Show/Show.S01-S02/b.mkv")]
    [work] = build_watched(_report(files, played={"Ana": {"e1": "", "e2": ""}, "Bob": {"e1": ""}}), [pack])
    assert work.scope == "Saisons 1, 2" and work.blocked is None and work.size == 2 * GB
    assert work.viewers == ["Ana"] and work.unfinished == ["Bob"]
    assert work.episodes == {"S01E01", "S02E01"} and work.key == "season:S:1+season:S:2"
    # Each season seen, but by two people: nobody saw all of it, so it stays.
    split = build_watched(_report(files, played={"Ana": {"e1": ""}, "Bob": {"e2": ""}}), [pack])
    assert len(split) == 2 and all(w.blocked for w in split)


def test_movies_sharing_a_torrent_are_one_line_once_all_seen():
    pack = _t(9, "Trilogie", "/downloads/disk1/Films")
    files = [_movie("a", "Un", "/media/disk1/Films/Trilogie/1.mkv", tmdb="1"),
             _movie("b", "Deux", "/media/disk1/Films/Trilogie/2.mkv", tmdb="2")]
    [work] = build_watched(_report(files, played={"Ana": {"a": "", "b": ""}}), [pack])
    assert work.title == "Deux + Un" and work.tmdb_ids == {"1", "2"} and work.blocked is None


def test_torrent_still_downloading_is_not_deletable():
    pack = PACK.model_copy(update={"percent": 60.0})
    [work] = build_watched(_report([_ep("e1", 1, 1)], played={"Ana": {"e1": ""}}), [pack])
    assert "telechargement" in work.blocked


def test_episode_without_season_still_protects_the_torrent_holding_it():
    files = [_ep("e1", 1, 1), LibraryFile(id="x", kind="episode", name="Show", series_id="S",
                                          paths=("/media/disk2/Show/Show.S01.1080p-X/bonus.mkv",))]
    [work] = build_watched(_report(files, played={"Ana": {"e1": "", "x": ""}}), [PACK])
    assert work.blocked


USERS = [{"Id": "u1", "Name": "Ana", "Policy": {"IsAdministrator": True}}, {"Id": "u2", "Name": "Bob"}]
LIBRARY = {"Items": [
    {"Id": "m", "Type": "Movie", "Name": "Heat", "ProductionYear": 1995, "ProviderIds": {"Tmdb": "949"},
     "Path": "/m/F/Heat.mkv", "MediaSources": [{"Path": "/m/F/Heat.mkv", "Size": 10},
                                               {"Path": "/m/F/Heat4K.mkv", "Size": 20}]},
    {"Id": "s", "Type": "Series", "Name": "Show", "ProductionYear": 2008, "ProviderIds": {"Tmdb": "7"}},
    {"Id": "e", "Type": "Episode", "Name": "Pilote", "SeriesId": "s", "SeriesName": "Show",
     "ParentIndexNumber": 1, "IndexNumber": 1, "Path": "/m/S/e.mkv", "MediaSources": [{"Size": 5}]},
    {"Id": "v", "Type": "Episode", "SeriesId": "s", "LocationType": "Virtual"},
    {"Id": "b", "Type": "BoxSet", "Name": "Collection"},
]}


def _jellyfin():
    return JellyfinClient(JellyfinConfig(url="http://jelly", api_key="k"))


def _user_items(request):
    if request.url.params.get("Filters") == "IsPlayed":
        return httpx.Response(200, json={"Items": [
            {"Id": "m", "Type": "Movie", "UserData": {"LastPlayedDate": "2026-11-29T23:36:26Z"}}]})
    if request.url.params.get("Filters") == "IsResumable":
        return httpx.Response(200, json={"Items": [{"Id": "e", "Type": "Episode"}]})
    return httpx.Response(200, json=LIBRARY)


async def test_jellyfin_watch_report():
    with respx.mock:
        respx.get("http://jelly/Users").mock(return_value=httpx.Response(200, json=USERS))
        respx.get(url__regex=r"http://jelly/Users/u\d/Items").mock(side_effect=_user_items)
        report = await _jellyfin().watched()
    assert [f.id for f in report.files] == ["m", "e"]
    movie, episode = report.files
    assert movie.paths == ("/m/F/Heat.mkv", "/m/F/Heat4K.mkv") and movie.size == 30 and movie.tmdb_id == "949"
    assert episode.name == "Show" and episode.tmdb_id == "7" and episode.year == 2008
    assert (episode.season, episode.episode, episode.paths) == (1, 1, ("/m/S/e.mkv",))
    assert report.played == {"Ana": {"m": "2026-11-29T23:36:26Z"}, "Bob": {"m": "2026-11-29T23:36:26Z"}}
    assert report.started == {"Ana": {"e"}, "Bob": {"e"}}


async def test_one_unreadable_account_fails_the_whole_report():
    """A viewer we cannot read may be in the middle of the film: no list rather than a wrong one."""
    with respx.mock:
        respx.get("http://jelly/Users").mock(return_value=httpx.Response(200, json=USERS))
        respx.get("http://jelly/Users/u1/Items").mock(side_effect=_user_items)
        respx.get("http://jelly/Users/u2/Items").mock(return_value=httpx.Response(500))
        with pytest.raises(httpx.HTTPError):
            await _jellyfin().watched()
