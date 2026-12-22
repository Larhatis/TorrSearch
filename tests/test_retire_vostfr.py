"""Chantier 17: the old VOSTFR copy is removed once its French replacement is done."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fakes import CtxBase, SearchBase

from torsearch.config import Config, MonitorConfig
from torsearch.library.movies import MovieLibrary
from torsearch.library.series import SeriesLibrary
from torsearch.models import WantedMovie, WantedSeries
from torsearch.monitor.grabs import GrabRegistry
from torsearch.monitor.retire import retire_replaced_copies
from torsearch.monitor.stalled import DailyNotice
from torsearch.transmission.client import TorrentInfo

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
ON = Config(monitor=MonitorConfig(enabled=True))
VOST = "The.Odyssey.2026.STV.VOSTFR.1080p.WEB.H264.AAC-Cortex91"
VF = "L.Odyssee.2026.MULTI.VF2.2160p.Bluray.x265-Amen"


def _t(id, name, hash, percent=100.0, done=NOW - timedelta(hours=3), error_code=0):
    return TorrentInfo(id=id, name=name, percent=percent, status="seeding", down_rate=0, up_rate=0, size=1,
                       info_hash=hash, error_code=error_code, done_date=done)


class Tx:
    def __init__(self, torrents, fail=False):
        self.torrents, self.fail, self.removed = torrents, fail, []

    async def list_torrents(self):
        return list(self.torrents)

    async def remove(self, torrent_id, delete_data=False):
        if self.fail:
            raise RuntimeError("refused")
        self.removed.append((torrent_id, delete_data))


def _movies(tmp_path):
    lib = MovieLibrary(tmp_path / "movies.json")
    lib.add(WantedMovie(tmdb_id=7, title="L'Odyssée", original_title="The Odyssey", year="2026", added_at=NOW))
    return lib


def _grabs(tmp_path, *entries):
    grabs = GrabRegistry(tmp_path / "grabs.db")
    for hash, title, origin, target, at in entries:
        grabs.record(hash, title, origin, target=target, at=at)
    return grabs


OLD, NEW = NOW - timedelta(days=50), NOW - timedelta(hours=10)


def _added_as_registered(torrents, entries):
    """Transmission added each torrent when the registry says (the surveillance sent it)."""
    at = {hash: when for hash, _title, _origin, _target, when in entries}
    return [t if t.date_added else t.model_copy(update={"date_added": at.get(t.info_hash)}) for t in torrents]


async def _run(tmp_path, torrents, entries, config=ON, tx=None, series=None, movies=None, **kw):
    tx = tx or Tx(_added_as_registered(torrents, entries))
    grabs = _grabs(tmp_path, *entries)
    removed = await retire_replaced_copies(tx, grabs, config, NOW, library=movies or _movies(tmp_path),
                                           series_library=series, **kw)
    return removed, tx, grabs


async def test_vostfr_of_a_movie_is_removed_with_its_files(tmp_path):
    removed, tx, grabs = await _run(tmp_path, [_t(1, VOST, "aa"), _t(2, VF, "bb")],
                                    [("aa", VOST, "auto", "movie:7", OLD), ("bb", VF, "auto", "movie:7", NEW)])
    assert removed == [VOST]
    assert tx.removed == [(1, True)]
    assert grabs.get("aa") is None and grabs.get("bb") is not None


async def test_entry_without_target_is_matched_by_title(tmp_path):
    # Registry entries older than v0.12.0 have no target (the production VOSTFR of The Odyssey).
    removed, tx, _ = await _run(tmp_path, [_t(1, VOST, "aa"), _t(2, VF, "bb")],
                                [("aa", VOST, "auto", "", OLD), ("bb", VF, "auto", "movie:7", NEW)])
    assert removed == [VOST]


async def test_title_matching_two_works_is_left_alone(tmp_path):
    movies = _movies(tmp_path)
    movies.add(WantedMovie(tmdb_id=8, title="The Odyssey", year="2026", added_at=NOW))
    removed, _, _ = await _run(tmp_path, [_t(1, VOST, "aa"), _t(2, VF, "bb")],
                               [("aa", VOST, "auto", "", OLD), ("bb", VF, "auto", "movie:7", NEW)], movies=movies)
    assert removed == []


async def test_nothing_removed_until_the_french_copy_is_done_for_two_hours(tmp_path):
    entries = [("aa", VOST, "auto", "movie:7", OLD), ("bb", VF, "auto", "movie:7", NEW)]
    for vf in (_t(2, VF, "bb", percent=60.0, done=None),
               _t(2, VF, "bb", done=NOW - timedelta(minutes=30)),
               _t(2, VF, "bb", done=None),  # Transmission never set doneDate
               _t(2, VF, "bb", error_code=3)):
        removed, tx, _ = await _run(tmp_path, [_t(1, VOST, "aa"), vf], entries)
        assert removed == [] and tx.removed == []


async def test_copies_chosen_by_a_person_are_never_removed(tmp_path):
    torrents = [_t(1, VOST, "aa"), _t(2, VF, "bb")]
    removed, _, _ = await _run(tmp_path / "a", torrents,
                               [("aa", VOST, "manual", "movie:7", OLD), ("bb", VF, "auto", "movie:7", NEW)])
    assert removed == []
    removed, _, _ = await _run(tmp_path / "b", torrents,
                               [("aa", VOST, "auto", "movie:7", OLD), ("bb", VF, "manual", "movie:7", NEW)])
    assert removed == []


async def test_older_french_copy_does_not_remove_a_newer_vostfr(tmp_path):
    removed, _, _ = await _run(tmp_path, [_t(1, VOST, "aa"), _t(2, VF, "bb")],
                               [("aa", VOST, "auto", "movie:7", NEW), ("bb", VF, "auto", "movie:7", OLD)])
    assert removed == []


async def test_same_name_is_never_removed(tmp_path):
    removed, _, _ = await _run(tmp_path, [_t(1, VF, "aa"), _t(2, VF, "bb")],
                               [("aa", VOST, "auto", "movie:7", OLD), ("bb", VF, "auto", "movie:7", NEW)])
    assert removed == []  # same files on disk: deleting one would delete the other


async def test_nothing_while_monitoring_is_off_or_removal_fails(tmp_path):
    torrents = [_t(1, VOST, "aa"), _t(2, VF, "bb")]
    entries = [("aa", VOST, "auto", "movie:7", OLD), ("bb", VF, "auto", "movie:7", NEW)]
    removed, tx, _ = await _run(tmp_path / "a", torrents, entries, config=Config())
    assert removed == [] and tx.removed == []
    removed, _, grabs = await _run(tmp_path / "b", torrents, entries,
                                   tx=Tx(_added_as_registered(torrents, entries), fail=True))
    assert removed == [] and grabs.get("aa") is not None  # kept: tried again next cycle


async def test_series_vostfr_removed_only_when_every_episode_is_covered(tmp_path):
    series = SeriesLibrary(tmp_path / "series.json")
    series.add(WantedSeries(tmdb_id=3, title="Severance", year="2022", added_at=NOW))
    vost = "Severance.S01E01E02.VOSTFR.1080p.WEB-GRP"
    vf1, vf2 = "Severance.S01E01.MULTi.1080p.WEB-GRP", "Severance.S01E02.MULTi.1080p.WEB-GRP"
    entries = [("aa", vost, "auto", "tv:3", OLD), ("bb", vf1, "auto", "tv:3", NEW), ("cc", vf2, "auto", "", NEW)]
    part = [_t(1, vost, "aa"), _t(2, vf1, "bb"), _t(3, vf2, "cc", percent=50.0, done=None)]
    removed, _, _ = await _run(tmp_path / "a", part, entries, series=series)
    assert removed == []  # S01E02 is not French yet
    full = [_t(1, vost, "aa"), _t(2, vf1, "bb"), _t(3, vf2, "cc")]
    removed, _, _ = await _run(tmp_path / "b", full, entries, series=series)
    assert removed == [vost]


async def test_more_than_five_candidates_removes_nothing_and_warns_once_a_day(tmp_path):
    movies = MovieLibrary(tmp_path / "movies.json")
    torrents, entries = [], []
    for i in range(7):
        movies.add(WantedMovie(tmdb_id=i, title=f"Film{i}", year="2026", added_at=NOW))
        v, f = f"Film{i}.2026.VOSTFR.1080p.WEB-X", f"Film{i}.2026.MULTi.1080p.WEB-X"
        torrents += [_t(10 + i, v, f"v{i}"), _t(20 + i, f, f"f{i}")]
        entries += [(f"v{i}", v, "auto", f"movie:{i}", OLD), (f"f{i}", f, "auto", f"movie:{i}", NEW)]
    notifier, notice = Notifier(), DailyNotice()
    removed, tx, _ = await _run(tmp_path, torrents, entries, movies=movies, notifier=notifier, notice=notice)
    assert removed == [] and tx.removed == []  # a mass match smells of a bug: stop, never delete
    assert len(notifier.messages) == 1
    await _run(tmp_path / "again", torrents, entries, movies=movies, notifier=notifier, notice=notice)
    assert len(notifier.messages) == 1


class Notifier:
    def __init__(self):
        self.messages = []

    async def notify_message(self, channels, title, body):
        self.messages.append((title, body))


async def test_series_episode_is_never_matched_to_a_movie_of_the_same_name(tmp_path):
    movies = MovieLibrary(tmp_path / "movies.json")
    movies.add(WantedMovie(tmdb_id=9, title="Fargo", year="1996", added_at=NOW))
    old, vf = "Fargo.S05E01.VOSTFR.1080p.WEB-GRP", "Fargo.1996.MULTi.1080p.BluRay-GRP"
    removed, _, _ = await _run(tmp_path, [_t(1, old, "aa"), _t(2, vf, "bb")],
                               [("aa", old, "auto", "", OLD), ("bb", vf, "auto", "movie:9", NEW)], movies=movies)
    assert removed == []


async def test_episode_of_an_older_series_is_never_matched_to_a_remake(tmp_path):
    series = SeriesLibrary(tmp_path / "series.json")
    series.add(WantedSeries(tmdb_id=4, title="Shogun", year="2024", added_at=NOW))
    old, vf = "Shogun.1980.S01E01.VOSTFR.1080p.WEB-GRP", "Shogun.S01E01.MULTi.1080p.WEB-GRP"
    removed, _, _ = await _run(tmp_path, [_t(1, old, "aa"), _t(2, vf, "bb")],
                               [("aa", old, "auto", "", OLD), ("bb", vf, "auto", "tv:4", NEW)], series=series)
    assert removed == []


async def test_vostfr_added_by_hand_in_transmission_is_kept(tmp_path):
    # The surveillance later "sent" the same release: Transmission returned the existing torrent
    # and the registry wrote it "auto" -- but it was added weeks before by a person.
    removed, _, _ = await _run(tmp_path, [_t(1, VOST, "aa").model_copy(update={"date_added": OLD - timedelta(days=9)}),
                                          _t(2, VF, "bb")],
                               [("aa", VOST, "auto", "movie:7", OLD), ("bb", VF, "auto", "movie:7", NEW)])
    assert removed == []


async def test_monitor_runner_retires_after_its_purge(tmp_path):
    from torsearch.monitor.history import MonitorHistory
    from torsearch.monitor.runner import MonitorRunner

    now = datetime.now(UTC)
    tx = Tx([_t(1, VOST, "aa").model_copy(update={"date_added": now - timedelta(days=50)}),
             _t(2, VF, "bb", done=now - timedelta(hours=3)).model_copy(update={"date_added": now - timedelta(hours=10)})])

    class Ctx(CtxBase):
        config = ON
        search_service = SearchBase()
        transmission = tx

    grabs = _grabs(tmp_path, ("aa", VOST, "auto", "movie:7", now - timedelta(days=50)),
                   ("bb", VF, "auto", "movie:7", now - timedelta(hours=10)))
    await MonitorRunner(Ctx(), MonitorHistory(tmp_path / "m.json"), library=_movies(tmp_path),
                        grabs=grabs).run_once()
    assert tx.removed == [(1, True)]



async def test_a_failure_in_the_removal_never_stops_the_monitor_cycle(tmp_path):
    from torsearch.monitor.history import MonitorHistory
    from torsearch.monitor.runner import MonitorRunner

    class BrokenGrabs(GrabRegistry):
        def all(self):
            raise ValueError("bad row")

    class Ctx(CtxBase):
        config = ON
        search_service = SearchBase()
        transmission = Tx([])

    await MonitorRunner(Ctx(), MonitorHistory(tmp_path / "m.json"), grabs=BrokenGrabs(tmp_path / "g.db")).run_once()
