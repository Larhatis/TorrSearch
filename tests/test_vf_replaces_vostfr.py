"""Chantier 16: a release taken in VOSTFR (or without language) is replaced by a French one."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fakes import SearchBase, TmdbBase, TransmissionBase

from torsearch.config import Config, LibraryConfig, MonitorConfig
from torsearch.db.database import Database
from torsearch.library.movies import MovieLibrary
from torsearch.library.series import SeriesLibrary
from torsearch.models import Category, SearchResult, WantedMovie, WantedSeries
from torsearch.monitor.history import MonitorHistory, MonitorRecord
from torsearch.monitor.runner import run_movie_cycle, run_series_cycle
from torsearch.monitor.schedule import SearchSchedule
from torsearch.parser.release import parse_release
from torsearch.search.decision import replacement_reason, wants_better_language

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
QUALITIES = ["2160p", "1080p"]


def _reason(candidate, previous, at=NOW - timedelta(days=60), upgrades=False):
    return replacement_reason(parse_release(candidate), previous, at, NOW, qualities=QUALITIES, upgrades=upgrades)


# --- rule ------------------------------------------------------------------------------

def test_french_replaces_vostfr():
    assert _reason("Digger.2026.MULTi.1080p.WEB-GRP", "Digger.2026.VOSTFR.1080p.WEB-DUDU") == "language"
    assert _reason("Digger.2026.FRENCH.1080p.WEB-GRP", "Digger.2026.VOSTFR.1080p.WEB-DUDU") == "language"


def test_release_without_language_or_in_vo_is_left_alone():
    # Since v0.14.1 the monitor never takes them: only a person did, maybe a French release
    # whose name does not say so. Replacing it would download a second copy.
    assert _reason("MobLand.S02E08.MULTi.1080p.WEB-GRP", "MobLand.S02E08.1080p.WEB.H264-GRP") is None
    assert _reason("Dune.2024.MULTi.1080p.WEB-GRP", "Dune.2024.ENG.1080p.WEB-GRP") is None


def test_language_beats_resolution():
    assert _reason("Digger.2026.MULTi.1080p.WEB-GRP", "Digger.2026.VOSTFR.2160p.WEB-DUDU") == "language"


def test_no_language_replacement_otherwise():
    assert _reason("Digger.2026.VOSTFR.2160p.WEB-X", "Digger.2026.VOSTFR.1080p.WEB-DUDU") is None
    assert _reason("Digger.2026.FRENCH.1080p.WEB-X", "Digger.2026.MULTi.1080p.WEB-GRP") is None
    assert _reason("Digger.2026.MULTi.1080p.WEB-GRP", "Digger.2026.VOSTFR.1080p.WEB-DUDU",
                   at=NOW - timedelta(days=400)) is None  # more than a year: let it be


def test_wants_better_language():
    assert wants_better_language("Digger.2026.VOSTFR.1080p.WEB-DUDU", NOW - timedelta(days=60), NOW)
    assert not wants_better_language("Digger.2026.MULTi.1080p.WEB-GRP", NOW - timedelta(days=60), NOW)
    assert not wants_better_language("Digger.2026.VOSTFR.1080p.WEB-DUDU", NOW - timedelta(days=400), NOW)


# --- cycles ----------------------------------------------------------------------------

def _res(title, category=Category.MOVIES, seeders=10):
    return SearchResult(title=title, size=1_000_000, seeders=seeders, leechers=1, source="t1", category=category,
                        download_url=f"magnet:?xt=urn:btih:{title}", infohash=f"hash-{title}")


class Search(SearchBase):
    def __init__(self, results):
        self.results, self.calls = results, 0

    async def search(self, query, category=Category.ALL, only=None):
        self.calls += 1
        return list(self.results)


class FakeTransmission(TransmissionBase):
    def __init__(self, names=(), percent=100.0):
        self.added: list[str] = []
        self.names, self.percent = names, percent

    async def add(self, url, download_dir=None):
        self.added.append(url)

    async def list_torrents(self):
        from torsearch.transmission.client import TorrentInfo
        return [TorrentInfo(id=i, name=n, percent=self.percent, status="seeding", down_rate=0, up_rate=0, size=1)
                for i, n in enumerate(self.names)]


def _cfg():
    return Config(monitor=MonitorConfig(enabled=True), library=LibraryConfig(qualities=QUALITIES))


def _movie(tmp_path, grabbed_title, days_ago=60):
    db = Database(tmp_path / "db.sqlite")
    lib = MovieLibrary(db)
    lib.add(WantedMovie(tmdb_id=1, title="Digger", year="2026", added_at=NOW - timedelta(days=90)))
    lib.mark_grabbed(1, grabbed_title, datetime.now(UTC) - timedelta(days=days_ago))
    return db, lib


async def test_movie_in_vostfr_gets_its_vf(tmp_path):
    db, lib = _movie(tmp_path, "Digger.2026.VOSTFR.1080p.WEB-DUDU")
    search = Search([_res("Digger.2026.VOSTFR.1080p.WEB-DUDU"), _res("Digger.2026.MULTi.1080p.WEB-GRP", seeders=3)])
    records = await run_movie_cycle(_cfg(), lib, search, FakeTransmission(), MonitorHistory(db),
                                    schedule=SearchSchedule())
    assert [r.title for r in records] == ["Digger.2026.MULTi.1080p.WEB-GRP"]
    assert lib.get(1).grabbed_title == "Digger.2026.MULTi.1080p.WEB-GRP"


async def test_movie_in_vostfr_waits_when_no_vf(tmp_path):
    db, lib = _movie(tmp_path, "Digger.2026.VOSTFR.1080p.WEB-DUDU")
    search = Search([_res("Digger.2026.VOSTFR.2160p.WEB-X")])
    records = await run_movie_cycle(_cfg(), lib, search, FakeTransmission(), MonitorHistory(db),
                                    schedule=SearchSchedule())
    assert records == [] and search.calls >= 1
    assert lib.get(1).grabbed_title == "Digger.2026.VOSTFR.1080p.WEB-DUDU"


async def test_movie_in_french_or_too_old_is_not_searched(tmp_path):
    for title, days in (("Digger.2026.MULTi.1080p.WEB-GRP", 60), ("Digger.2026.VOSTFR.1080p.WEB-DUDU", 400)):
        db, lib = _movie(tmp_path / str(days), title, days_ago=days)
        search = Search([_res("Digger.2026.MULTi.2160p.WEB-GRP")])
        await run_movie_cycle(_cfg(), lib, search, FakeTransmission(), MonitorHistory(db), schedule=SearchSchedule())
        assert search.calls == 0


class FakeTmdb(TmdbBase):
    enabled = True

    async def air_dates(self, tv_id):
        return {"S01E01": "2026-10-20"}


def _series(tmp_path, grabbed_title):
    db = Database(tmp_path / "db.sqlite")
    lib = SeriesLibrary(db)
    lib.add(WantedSeries(tmdb_id=1, title="Severance", added_at=NOW - timedelta(days=90), grabbed=["S01E01"]))
    history = MonitorHistory(db)
    history.add(MonitorRecord(search="Severance", title=grabbed_title, source="t1", download_url="magnet:old",
                              kind="grabbed", at=datetime.now(UTC) - timedelta(days=30)))
    return lib, history


async def test_complete_series_with_a_vostfr_episode_is_searched_and_replaced(tmp_path):
    lib, history = _series(tmp_path, "Severance.S01E01.VOSTFR.1080p.WEB-GRP")
    search = Search([_res("Severance.S01E01.MULTi.1080p.WEB-GRP", Category.TV)])
    records = await run_series_cycle(_cfg(), lib, search, FakeTransmission(), history, tmdb=FakeTmdb(),
                                     schedule=SearchSchedule())
    assert [r.title for r in records] == ["Severance.S01E01.MULTi.1080p.WEB-GRP"]
    again = await run_series_cycle(_cfg(), lib, search, FakeTransmission(), history, tmdb=FakeTmdb(),
                                   schedule=SearchSchedule())
    assert again == []  # the episode is French now


async def test_complete_series_in_french_is_not_searched(tmp_path):
    lib, history = _series(tmp_path, "Severance.S01E01.MULTi.1080p.WEB-GRP")
    search = Search([_res("Severance.S01E01.MULTi.2160p.WEB-GRP", Category.TV)])
    await run_series_cycle(_cfg(), lib, search, FakeTransmission(), history, tmdb=FakeTmdb(),
                           schedule=SearchSchedule())
    assert search.calls == 0


async def test_vf_hunt_does_not_query_rss_less_trackers_every_cycle(tmp_path):
    from torsearch.monitor.schedule import movie_signature, series_signature
    db, lib = _movie(tmp_path, "Digger.2026.VOSTFR.1080p.WEB-DUDU")
    schedule = SearchSchedule()
    schedule.mark("movie:1", datetime.now(UTC), movie_signature(lib.get(1)))  # targeted search not due
    search = Search([])
    feed = [_res("Other.2026.MULTi.1080p.WEB-GRP")]
    await run_movie_cycle(_cfg(), lib, search, FakeTransmission(), MonitorHistory(db), schedule=schedule,
                          feed=feed, fallback=frozenset({"no-rss"}))
    assert search.calls == 0  # the daily targeted search is enough

    lib_s, history = _series(tmp_path / "s", "Severance.S01E01.VOSTFR.1080p.WEB-GRP")
    schedule.mark("tv:1", datetime.now(UTC), series_signature(lib_s.get(1)))
    await run_series_cycle(_cfg(), lib_s, search, FakeTransmission(), history, tmdb=FakeTmdb(), schedule=schedule,
                           feed=feed, fallback=frozenset({"no-rss"}))
    assert search.calls == 0



# --- A French copy added outside TorrSearch (seen in production: The Odyssey downloaded twice) ---

async def test_french_copy_already_in_transmission_ends_the_movie_hunt(tmp_path):
    db = Database(tmp_path / "db.sqlite")
    lib = MovieLibrary(db)
    lib.add(WantedMovie(tmdb_id=1, title="L'Odyssée", original_title="The Odyssey", year="2026",
                        added_at=NOW - timedelta(days=90)))
    lib.mark_grabbed(1, "The.Odyssey.2026.STV.VOSTFR.1080p.WEB-Cortex91", datetime.now(UTC) - timedelta(days=60))
    search = Search([_res("L.Odyssee.2026.MULTI.VF2.2160p.Bluray-Amen")])
    tx = FakeTransmission(names=["The.Odyssey.2026.MULTI.VFQ.2160p.BluRay.4KLight.x265-SpK79.mkv"])
    records = await run_movie_cycle(_cfg(), lib, search, tx, MonitorHistory(db), schedule=SearchSchedule())
    assert records == [] and search.calls == 0 and tx.added == []
    assert lib.get(1).grabbed_title == "The.Odyssey.2026.MULTI.VFQ.2160p.BluRay.4KLight.x265-SpK79.mkv"


async def test_french_episode_already_in_transmission_ends_the_series_hunt(tmp_path):
    lib, history = _series(tmp_path, "Severance.S01E01.VOSTFR.1080p.WEB-GRP")
    search = Search([_res("Severance.S01E01.MULTi.1080p.WEB-GRP", Category.TV)])
    tx = FakeTransmission(names=["Severance.S01E01.MULTi.2160p.WEB-X.mkv"])
    records = await run_series_cycle(_cfg(), lib, search, tx, history, tmdb=FakeTmdb(), schedule=SearchSchedule())
    assert records == [] and search.calls == 0



async def test_french_copy_without_year_or_dead_does_not_end_the_movie_hunt(tmp_path):
    for names in (["Digger.MULTi.1080p.WEB-X.mkv"], ["Digger.2026.MULTi.1080p.WEB-X.mkv"]):
        db, lib = _movie(tmp_path / str(len(names[0])), "Digger.2026.VOSTFR.1080p.WEB-DUDU")
        tx = FakeTransmission(names=names, percent=0.0 if "2026.MULTi" in names[0] else 100.0)
        search = Search([_res("Digger.2026.MULTi.1080p.WEB-GRP")])
        await run_movie_cycle(_cfg(), lib, search, tx, MonitorHistory(db), schedule=SearchSchedule())
        assert search.calls >= 1  # no year, or a copy that never started: keep looking


async def test_left_out_episode_is_never_replaced(tmp_path):
    """Deleted from the cleanup page after being watched: its French version must not bring it back."""
    lib, history = _series(tmp_path, "Severance.S01E01.VOSTFR.1080p.WEB-GRP")
    lib.set_skipped(1, ["S01E01"])
    search = Search([_res("Severance.S01E01.MULTi.1080p.WEB-GRP", Category.TV)])
    records = await run_series_cycle(_cfg(), lib, search, FakeTransmission(), history, tmdb=FakeTmdb(),
                                     schedule=SearchSchedule())
    assert records == [] and search.calls == 0
