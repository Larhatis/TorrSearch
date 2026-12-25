import asyncio

from fakes import CtxBase, JellyfinBase, SearchBase, TmdbBase, TransmissionBase

from torsearch.config import Config, MonitorConfig, SavedSearch
from torsearch.models import Category, SearchResult
from torsearch.monitor.history import MonitorHistory
from torsearch.monitor.runner import MonitorRunner, run_cycle, select_new
from torsearch.search.filters import ResultFilters


def _r(title, seeders=10, infohash=None, url=None):
    return SearchResult(title=title, size=1000, seeders=seeders, leechers=0, source="trk",
                        category=Category.MOVIES, download_url=url or ("magnet:?xt=urn:btih:" + title),
                        infohash=infohash)


class FakeSearch(SearchBase):
    def __init__(self, results, error=False):
        self._results = results
        self._error = error

    async def search(self, query, category):
        if self._error:
            raise RuntimeError("boom")
        return list(self._results)


class FakeTransmission(TransmissionBase):
    def __init__(self, torrents=None, list_error=False):
        self.added = []
        self.dirs = []
        self._torrents = torrents or []
        self._list_error = list_error

    async def add(self, url, download_dir=None):
        self.added.append(url)
        self.dirs.append(download_dir)
        return 1

    async def list_torrents(self):
        if self._list_error:
            raise TimeoutError("Transmission did not answer")
        return list(self._torrents)


def test_select_new_picks_best_unseen():
    res = [_r("low", seeders=5, infohash="A"), _r("high", seeders=50, infohash="B")]
    assert select_new(res, ResultFilters(), set()).title == "high"
    assert select_new(res, ResultFilters(), {"B"}).title == "low"
    assert select_new(res, ResultFilters(), {"A", "B"}) is None


async def test_run_cycle_auto_grabs_and_records(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    cfg = Config(monitor=MonitorConfig(enabled=True),
                 saved_searches=[SavedSearch(name="s", query="q", mode="auto")])
    tr = FakeTransmission()
    created = await run_cycle(cfg, FakeSearch([_r("Best", seeders=99, infohash="X")]), tr, history)
    assert tr.added == ["magnet:?xt=urn:btih:Best"]
    assert [r.kind for r in created] == ["grabbed"]
    assert history.seen_keys("s") == {"X"}


async def test_run_cycle_notify_records_without_grab(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    cfg = Config(monitor=MonitorConfig(enabled=True),
                 saved_searches=[SavedSearch(name="s", query="q", mode="notify")])
    tr = FakeTransmission()
    created = await run_cycle(cfg, FakeSearch([_r("Found", infohash="Y")]), tr, history)
    assert tr.added == []
    assert [r.kind for r in created] == ["found"]


async def test_run_cycle_skips_already_seen(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    cfg = Config(monitor=MonitorConfig(enabled=True),
                 saved_searches=[SavedSearch(name="s", query="q", mode="auto")])
    search = FakeSearch([_r("Best", infohash="X")])
    await run_cycle(cfg, search, FakeTransmission(), history)
    assert await run_cycle(cfg, search, FakeTransmission(), history) == []


async def test_run_cycle_tv_grabs_all_episodes_without_duplicates(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    cfg = Config(
        monitor=MonitorConfig(enabled=True),
        saved_searches=[SavedSearch(name="Lanterns", query="Lanterns", category=Category.TV, mode="auto")],
    )
    tr = FakeTransmission()
    results = [
        _r("Lanterns.S01E01.MULTi.1080p", infohash="E01-1080"),
        _r("Lanterns.S01E01.MULTi.2160p", infohash="E01-2160"),
        _r("Lanterns.S01E02.MULTi.1080p", infohash="E02-1080"),
    ]
    created = await run_cycle(cfg, FakeSearch(results), tr, history)
    assert len(created) == 2
    assert [r.title for r in created] == ["Lanterns.S01E01.MULTi.1080p", "Lanterns.S01E02.MULTi.1080p"]
    assert len(tr.added) == 2

    created2 = await run_cycle(cfg, FakeSearch(results), tr, history)
    assert created2 == []


def test_select_new_tv_does_not_break_on_non_episodic_in_middle():
    from torsearch.monitor.runner import select_new_tv

    results = [
        _r("Lanterns.S01E01.MULTi.1080p", seeders=50, infohash="E01"),
        _r("Lanterns.2026.MULTi.1080p", seeders=40, infohash="MOVIE"),
        _r("Lanterns.S01E02.MULTi.1080p", seeders=30, infohash="E02"),
    ]
    picks = select_new_tv(results, ResultFilters(), seen_keys=set(), seen_episodes=set())
    assert [p.title for p in picks] == ["Lanterns.S01E01.MULTi.1080p", "Lanterns.S01E02.MULTi.1080p"]


def test_select_new_tv_fallback_when_no_episodes():
    from torsearch.monitor.runner import select_new_tv

    results = [
        _r("Lanterns.2026.MULTi.1080p", seeders=40, infohash="MOVIE"),
        _r("Lanterns.2026.MULTi.720p", seeders=20, infohash="MOVIE-720"),
    ]
    picks = select_new_tv(results, ResultFilters(), seen_keys=set(), seen_episodes=set())
    assert [p.title for p in picks] == ["Lanterns.2026.MULTi.1080p"]


async def test_run_cycle_disabled_globally(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    cfg = Config(monitor=MonitorConfig(enabled=False), saved_searches=[SavedSearch(name="s", query="q")])
    assert await run_cycle(cfg, FakeSearch([_r("X", infohash="Z")]), FakeTransmission(), history) == []


async def test_run_cycle_disabled_search_ignored(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    cfg = Config(monitor=MonitorConfig(enabled=True),
                 saved_searches=[SavedSearch(name="off", query="q", enabled=False)])
    assert await run_cycle(cfg, FakeSearch([_r("X", infohash="Z")]), FakeTransmission(), history) == []


async def test_run_cycle_resilient_to_search_error(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    cfg = Config(monitor=MonitorConfig(enabled=True), saved_searches=[SavedSearch(name="s", query="q")])
    assert await run_cycle(cfg, FakeSearch([], error=True), FakeTransmission(), history) == []


async def test_runner_start_and_stop(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")

    class Ctx(CtxBase):
        config = Config(monitor=MonitorConfig(enabled=False))
        search_service = FakeSearch([])
        transmission = FakeTransmission()

    runner = MonitorRunner(Ctx(), history)
    await runner.start()
    assert runner._task is not None
    await runner.stop()
    assert runner._task is None


class FakeNotifier:
    def __init__(self, fail=False):
        self.calls = []
        self._fail = fail

    async def notify(self, channels, record):
        self.calls.append((channels, record))
        if self._fail:
            raise RuntimeError("notif boom")


async def test_run_cycle_notifies_on_record(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    cfg = Config(monitor=MonitorConfig(enabled=True),
                 saved_searches=[SavedSearch(name="s", query="q", mode="notify")])
    notifier = FakeNotifier()
    await run_cycle(cfg, FakeSearch([_r("Found", infohash="Y")]), FakeTransmission(), history, notifier)
    assert len(notifier.calls) == 1
    assert notifier.calls[0][1].title == "Found"


async def test_run_cycle_survives_notifier_error(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    cfg = Config(monitor=MonitorConfig(enabled=True),
                 saved_searches=[SavedSearch(name="s", query="q", mode="auto")])
    created = await run_cycle(cfg, FakeSearch([_r("Best", infohash="X")]), FakeTransmission(), history, FakeNotifier(fail=True))
    assert [r.kind for r in created] == ["grabbed"]  # record created despite notif failure


from datetime import UTC, datetime

from torsearch.config import LibraryConfig
from torsearch.library.movies import MovieLibrary
from torsearch.models import WantedMovie
from torsearch.monitor.runner import run_movie_cycle

MNOW = datetime(2026, 6, 20, tzinfo=UTC)


def _lib(tmp_path):
    lib = MovieLibrary(tmp_path / "lib.json")
    lib.add(WantedMovie(tmdb_id=1, title="Dune", year="2024", added_at=MNOW))
    return lib


async def test_movie_cycle_grabs_and_marks(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    lib = _lib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True))
    tr = FakeTransmission()
    created = await run_movie_cycle(cfg, lib, FakeSearch([_r("Dune.2024.MULTi.1080p", seeders=50, infohash="X")]), tr, history)
    assert tr.added == ["magnet:?xt=urn:btih:Dune.2024.MULTi.1080p"]
    assert [r.kind for r in created] == ["grabbed"]
    assert lib.wanted() == []
    assert lib.list()[0].status == "grabbed"


async def test_movie_cycle_disabled_globally(tmp_path):
    cfg = Config(monitor=MonitorConfig(enabled=False))
    out = await run_movie_cycle(cfg, _lib(tmp_path), FakeSearch([_r("Dune.2024.MULTi.1080p", infohash="X")]),
                                FakeTransmission(), MonitorHistory(tmp_path / "m.json"))
    assert out == []


async def test_movie_cycle_respects_quality_profile(tmp_path):
    lib = _lib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True), library=LibraryConfig(qualities=["2160p"], min_seeders=1))
    tr = FakeTransmission()
    out = await run_movie_cycle(cfg, lib, FakeSearch([_r("Dune.2024.MULTi.1080p", seeders=50, infohash="X")]),
                                tr, MonitorHistory(tmp_path / "m.json"))
    assert out == []
    assert tr.added == []
    assert lib.wanted()


async def test_movie_cycle_skips_already_grabbed(tmp_path):
    lib = _lib(tmp_path)
    lib.mark_grabbed(1, "Dune.2024.MULTi.old", MNOW)
    cfg = Config(monitor=MonitorConfig(enabled=True))
    out = await run_movie_cycle(cfg, lib, FakeSearch([_r("Dune.2024.MULTi.1080p", infohash="X")]),
                                FakeTransmission(), MonitorHistory(tmp_path / "m.json"))
    assert out == []


async def test_movie_cycle_resilient_to_search_error(tmp_path):
    cfg = Config(monitor=MonitorConfig(enabled=True))
    out = await run_movie_cycle(cfg, _lib(tmp_path), FakeSearch([], error=True),
                                FakeTransmission(), MonitorHistory(tmp_path / "m.json"))
    assert out == []


from torsearch.library.series import SeriesLibrary
from torsearch.models import WantedSeries
from torsearch.monitor.runner import run_series_cycle


def _slib(tmp_path, grabbed=None):
    lib = SeriesLibrary(tmp_path / "series.json")
    lib.add(WantedSeries(tmdb_id=1, title="Show", year="2024", added_at=MNOW,
                         grabbed=grabbed or []))
    return lib


async def test_series_cycle_grabs_multiple_new_episodes(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    lib = _slib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True))
    tr = FakeTransmission()
    created = await run_series_cycle(cfg, lib, FakeSearch([
        _r("Show.S01E01.MULTi.1080p", seeders=50, infohash="A"),
        _r("Show.S01E02.MULTi.1080p", seeders=40, infohash="B"),
    ]), tr, history)
    assert len(tr.added) == 2
    assert [r.kind for r in created] == ["grabbed", "grabbed"]
    assert lib.list()[0].grabbed == ["S01E01", "S01E02"]


async def test_series_cycle_dedupes_same_episode(tmp_path):
    lib = _slib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True))
    tr = FakeTransmission()
    await run_series_cycle(cfg, lib, FakeSearch([
        _r("Show.S01E01.MULTi.2160p", seeders=80, infohash="A"),
        _r("Show.S01E01.MULTi.1080p", seeders=50, infohash="B"),
    ]), tr, MonitorHistory(tmp_path / "m.json"))
    assert len(tr.added) == 1


async def test_series_cycle_skips_already_grabbed(tmp_path):
    lib = _slib(tmp_path, grabbed=["S01E01"])
    cfg = Config(monitor=MonitorConfig(enabled=True))
    tr = FakeTransmission()
    out = await run_series_cycle(cfg, lib, FakeSearch([_r("Show.S01E01.MULTi.1080p", infohash="A")]),
                                 tr, MonitorHistory(tmp_path / "m.json"))
    assert out == []
    assert tr.added == []


async def test_series_cycle_disabled_globally(tmp_path):
    cfg = Config(monitor=MonitorConfig(enabled=False))
    out = await run_series_cycle(cfg, _slib(tmp_path), FakeSearch([_r("Show.S01E01", infohash="A")]),
                                 FakeTransmission(), MonitorHistory(tmp_path / "m.json"))
    assert out == []


async def test_series_cycle_respects_quality_profile(tmp_path):
    from torsearch.config import LibraryConfig
    lib = _slib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True), library=LibraryConfig(qualities=["2160p"]))
    tr = FakeTransmission()
    out = await run_series_cycle(cfg, lib, FakeSearch([_r("Show.S01E01.MULTi.1080p", seeders=50, infohash="A")]),
                                 tr, MonitorHistory(tmp_path / "m.json"))
    assert out == []
    assert tr.added == []


async def test_movie_cycle_uses_movies_path(tmp_path):
    from torsearch.config import PathsConfig
    lib = _lib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True), paths=PathsConfig(by_category={"movies": "/data/films"}))
    tr = FakeTransmission()
    await run_movie_cycle(cfg, lib, FakeSearch([_r("Dune.2024.MULTi.1080p", infohash="X")]),
                          tr, MonitorHistory(tmp_path / "m.json"))
    assert tr.dirs == ["/data/films/Dune (2024) [tmdbid-1]"]


async def test_series_cycle_uses_tv_path(tmp_path):
    from torsearch.config import PathsConfig
    lib = _slib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True), paths=PathsConfig(by_category={"tv": "/data/series"}))
    tr = FakeTransmission()
    await run_series_cycle(cfg, lib, FakeSearch([_r("Show.S01E01.MULTi.1080p", infohash="A")]),
                           tr, MonitorHistory(tmp_path / "m.json"))
    # A new show gets a folder Jellyfin identifies for sure, remembered for the next grabs.
    assert tr.dirs == ["/data/series/Show (2024) [tmdbid-1]/Saison 01"]
    assert lib.get(1).folder == "/data/series/Show (2024) [tmdbid-1]"


async def test_series_cycle_files_into_the_folder_jellyfin_already_has(tmp_path):
    # Seen in production: season 9 went to "Rick et Morty" (French TMDB title) next to the
    # existing "Rick.and.Morty" folder, and Jellyfin showed two series.
    from torsearch.config import PathsConfig

    class Jelly(JellyfinBase):
        enabled = True

        async def owned(self):
            return {}

        async def series_paths(self, tmdb_id):
            return [("/media/disk2/Show.Original", 40)] if tmdb_id == 1 else []

        async def find_matching(self, query):
            return None

    lib = _slib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True), paths=PathsConfig(by_category={"tv": "/downloads/disk2"}))
    tr = FakeTransmission()
    await run_series_cycle(cfg, lib, FakeSearch([_r("Show.S09E01.MULTi.1080p", infohash="A")]),
                           tr, MonitorHistory(tmp_path / "m.json"), jellyfin=Jelly())
    assert tr.dirs == ["/downloads/disk2/Show.Original/Saison 09"]


# --- Feature 1: Jellyfin auto-refresh on download completion ---

class _Torrent:
    def __init__(self, tid, percent, name="Show", info_hash=""):
        self.id = tid
        self.percent = percent
        self.name = name
        self.info_hash = info_hash


class FakeTransmissionList(TransmissionBase):
    def __init__(self, torrents, error=False):
        self._torrents = torrents
        self._error = error

    async def list_torrents(self):
        if self._error:
            raise RuntimeError("boom")
        return list(self._torrents)


class FakeJellyfin(JellyfinBase):
    def __init__(self, enabled=True, owned=None, episodes=None, down=False, episodes_down=False):
        self.enabled = enabled
        self._owned = owned or {}
        self._episodes = episodes or {}
        self._down = down
        self._episodes_down = episodes_down
        self.refresh_calls = 0
        self.owned_calls = 0

    async def refresh(self):
        self.refresh_calls += 1
        return True

    async def owned_or_none(self):
        self.owned_calls += 1
        return await super().owned_or_none()

    async def owned(self):
        if self._down:
            raise RuntimeError("503 Service Unavailable")
        return dict(self._owned)

    async def episodes(self, item_id):
        if self._episodes_down:
            raise RuntimeError("All connection attempts failed")
        return set(self._episodes.get(item_id, set()))


class FakeTmdb(TmdbBase):
    def __init__(self, enabled=True, episodes=None):
        self.enabled = enabled
        self._episodes = episodes or {}

    async def episodes(self, tv_id):
        return set(self._episodes.get(tv_id, set()))


async def test_refresh_triggers_on_new_completion():
    from torsearch.monitor.runner import run_jellyfin_refresh
    jf = FakeJellyfin()
    tr = FakeTransmissionList([_Torrent(1, 100.0), _Torrent(2, 42.0)])
    seen = await run_jellyfin_refresh(tr, jf, set())
    assert jf.refresh_calls == 1
    assert seen == {1}


async def test_refresh_not_repeated_without_new_completion():
    from torsearch.monitor.runner import run_jellyfin_refresh
    jf = FakeJellyfin()
    tr = FakeTransmissionList([_Torrent(1, 100.0)])
    seen = await run_jellyfin_refresh(tr, jf, {1})
    assert jf.refresh_calls == 0
    assert seen == {1}


async def test_refresh_triggers_again_when_another_finishes():
    from torsearch.monitor.runner import run_jellyfin_refresh
    jf = FakeJellyfin()
    tr = FakeTransmissionList([_Torrent(1, 100.0), _Torrent(2, 100.0)])
    seen = await run_jellyfin_refresh(tr, jf, {1})
    assert jf.refresh_calls == 1
    assert seen == {1, 2}


async def test_refresh_skipped_when_jellyfin_disabled():
    from torsearch.monitor.runner import run_jellyfin_refresh
    jf = FakeJellyfin(enabled=False)
    tr = FakeTransmissionList([_Torrent(1, 100.0)])
    seen = await run_jellyfin_refresh(tr, jf, set())
    assert jf.refresh_calls == 0
    assert seen == set()


async def test_refresh_survives_transmission_error():
    from torsearch.monitor.runner import run_jellyfin_refresh
    jf = FakeJellyfin()
    tr = FakeTransmissionList([], error=True)
    seen = await run_jellyfin_refresh(tr, jf, {5})
    assert jf.refresh_calls == 0
    assert seen == {5}


async def test_refresh_noop_when_jellyfin_none():
    from torsearch.monitor.runner import run_jellyfin_refresh
    tr = FakeTransmissionList([_Torrent(1, 100.0)])
    seen = await run_jellyfin_refresh(tr, None, set())
    assert seen == set()


async def _until(condition) -> None:
    for _ in range(100):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition never met")


def _completion_runner(monkeypatch, transmission, jellyfin):
    """A started-ready runner whose completion check runs fast and whose cycle does nothing."""
    monkeypatch.setattr("torsearch.monitor.runner.COMPLETION_CHECK_SECONDS", 0.01)

    class Ctx(CtxBase):
        config = Config(monitor=MonitorConfig(enabled=True, interval_minutes=60))

    ctx = Ctx()
    ctx.transmission, ctx.jellyfin = transmission, jellyfin
    runner = MonitorRunner(ctx, history=None)

    async def fake_run_once(force=False):
        return []

    runner.run_once = fake_run_once  # type: ignore[method-assign]
    return runner


async def test_finished_download_is_scanned_without_waiting_for_a_cycle(monkeypatch):
    tr, jf = FakeTransmissionList([_Torrent(1, 100.0), _Torrent(2, 42.0)]), FakeJellyfin()
    runner = _completion_runner(monkeypatch, tr, jf)
    await runner.start()
    try:
        await _until(lambda: jf.refresh_calls == 1)
        await asyncio.sleep(0.05)
        assert jf.refresh_calls == 1  # nothing new: no other scan
        tr._torrents = [_Torrent(1, 100.0), _Torrent(2, 100.0)]
        await _until(lambda: jf.refresh_calls == 2)
    finally:
        await runner.stop()


async def test_completion_check_survives_an_unexpected_error(monkeypatch):
    jf = FakeJellyfin()
    runner = _completion_runner(monkeypatch, FakeTransmissionList([None]), jf)  # breaks t.percent
    await runner.start()
    try:
        await asyncio.sleep(0.05)
        runner._ctx.transmission._torrents = [_Torrent(1, 100.0)]
        await _until(lambda: jf.refresh_calls == 1)
    finally:
        await runner.stop()


async def test_stop_ends_the_completion_check(monkeypatch):
    tr, jf = FakeTransmissionList([]), FakeJellyfin()
    runner = _completion_runner(monkeypatch, tr, jf)
    await runner.start()
    await runner.stop()
    tr._torrents = [_Torrent(1, 100.0)]
    await asyncio.sleep(0.05)
    assert jf.refresh_calls == 0


# --- Feature 2: targeted missing-episode series cycle ---

async def test_series_cycle_targets_only_missing_episodes(tmp_path):
    lib = _slib(tmp_path)  # tmdb_id=1, no grabbed
    cfg = Config(monitor=MonitorConfig(enabled=True))
    tr = FakeTransmission()
    jf = FakeJellyfin(owned={"tv:1": "jf1"}, episodes={"jf1": {"S01E01"}})
    tmdb = FakeTmdb(episodes={1: {"S01E01", "S01E02", "S01E03"}})
    created = await run_series_cycle(cfg, lib, FakeSearch([
        _r("Show.S01E01.MULTi.1080p", seeders=50, infohash="A"),  # already in Jellyfin -> skip
        _r("Show.S01E02.MULTi.1080p", seeders=40, infohash="B"),  # missing -> grab
        _r("Show.S01E03.MULTi.1080p", seeders=30, infohash="C"),  # missing -> grab
        _r("Show.S01E04.MULTi.1080p", seeders=20, infohash="D"),  # not aired -> skip
    ]), tr, MonitorHistory(tmp_path / "m.json"), jellyfin=jf, tmdb=tmdb)
    assert len(tr.added) == 2
    assert [r.title for r in created] == ["Show.S01E02.MULTi.1080p", "Show.S01E03.MULTi.1080p"]
    assert lib.list()[0].grabbed == ["S01E02", "S01E03"]


async def test_series_cycle_skips_complete_series(tmp_path):
    lib = _slib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True))
    tr = FakeTransmission()
    jf = FakeJellyfin(owned={"tv:1": "jf1"}, episodes={"jf1": {"S01E01"}})
    tmdb = FakeTmdb(episodes={1: {"S01E01"}})  # everything aired is present
    out = await run_series_cycle(cfg, lib, FakeSearch([_r("Show.S01E01.MULTi.1080p", infohash="A")]),
                                 tr, MonitorHistory(tmp_path / "m.json"), jellyfin=jf, tmdb=tmdb)
    assert out == []
    assert tr.added == []


async def test_series_cycle_season_pack_covers_missing(tmp_path):
    lib = _slib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True))
    tr = FakeTransmission()
    jf = FakeJellyfin(owned={}, episodes={})  # nothing in Jellyfin
    tmdb = FakeTmdb(episodes={1: {"S02E01", "S02E02"}})
    await run_series_cycle(cfg, lib, FakeSearch([
        _r("Show.S02.COMPLETE.MULTi.1080p", seeders=60, infohash="P"),
    ]), tr, MonitorHistory(tmp_path / "m.json"), jellyfin=jf, tmdb=tmdb)
    assert len(tr.added) == 1
    assert lib.list()[0].grabbed == ["S02E01", "S02E02"]


async def test_series_cycle_prefers_smaller_torrent_for_small_gap(tmp_path):
    lib = _slib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True))
    tr = FakeTransmission()
    # Only S02E05 is missing (E01-E04 already in Jellyfin).
    jf = FakeJellyfin(owned={"tv:1": "jf1"},
                      episodes={"jf1": {"S02E01", "S02E02", "S02E03", "S02E04"}})
    tmdb = FakeTmdb(episodes={1: {f"S02E0{n}" for n in range(1, 6)}})
    results = [
        SearchResult(title="Show.S02.COMPLETE.MULTi.1080p", size=20_000_000_000, seeders=100,
                     leechers=0, source="t", category=Category.TV,
                     download_url="magnet:?P", infohash="P"),
        SearchResult(title="Show.S02E05.MULTi.1080p", size=500_000_000, seeders=40,
                     leechers=0, source="t", category=Category.TV,
                     download_url="magnet:?S", infohash="S"),
    ]
    created = await run_series_cycle(cfg, lib, FakeSearch(results), tr,
                                     MonitorHistory(tmp_path / "m.json"), jellyfin=jf, tmdb=tmdb)
    assert [r.title for r in created] == ["Show.S02E05.MULTi.1080p"]  # the single, not the 20 GB pack
    assert lib.list()[0].grabbed == ["S02E05"]


# --- Improvement 1: re-grab failed downloads after cooldown ---

from datetime import UTC, timedelta


def _grab_record(title, when, search="Show"):
    from torsearch.monitor.history import MonitorRecord
    return MonitorRecord(search=search, title=title, source="trk",
                         download_url="magnet:?" + title, kind="grabbed", at=when)


async def test_series_cycle_regrabs_failed_after_window(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    # Episode was grabbed 3 days ago but never landed in Jellyfin.
    now = datetime.now(UTC)
    history.add(_grab_record("Show.S01E02.MULTi.1080p", now - timedelta(hours=72)))
    lib = _slib(tmp_path, grabbed=["S01E02"])
    cfg = Config(monitor=MonitorConfig(enabled=True, regrab_hours=48))
    tr = FakeTransmission()
    jf = FakeJellyfin(owned={"tv:1": "jf1"}, episodes={"jf1": set()})  # absent from Jellyfin
    tmdb = FakeTmdb(episodes={1: {"S01E01", "S01E02"}})
    created = await run_series_cycle(cfg, lib, FakeSearch([
        _r("Show.S01E01.MULTi.1080p", seeders=50, infohash="A"),
        _r("Show.S01E02.MULTi.1080p", seeders=40, infohash="B"),
    ]), tr, history, jellyfin=jf, tmdb=tmdb)
    titles = {r.title for r in created}
    assert "Show.S01E02.MULTi.1080p" in titles  # re-grabbed despite being in series.grabbed
    assert len(tr.added) == 2


async def test_series_cycle_keeps_recent_grab_in_cooldown(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    now = datetime.now(UTC)
    history.add(_grab_record("Show.S01E02.MULTi.1080p", now - timedelta(hours=1)))  # still downloading
    lib = _slib(tmp_path, grabbed=["S01E02"])
    cfg = Config(monitor=MonitorConfig(enabled=True, regrab_hours=48))
    tr = FakeTransmission()
    jf = FakeJellyfin(owned={"tv:1": "jf1"}, episodes={"jf1": set()})
    tmdb = FakeTmdb(episodes={1: {"S01E01", "S01E02"}})
    created = await run_series_cycle(cfg, lib, FakeSearch([
        _r("Show.S01E01.MULTi.1080p", seeders=50, infohash="A"),
        _r("Show.S01E02.MULTi.1080p", seeders=40, infohash="B"),
    ]), tr, history, jellyfin=jf, tmdb=tmdb)
    assert [r.title for r in created] == ["Show.S01E01.MULTi.1080p"]  # E02 still in cooldown
    assert len(tr.added) == 1


async def test_series_cycle_legacy_grabbed_not_regrabbed(tmp_path):
    # grabbed before this feature: present in series.grabbed but no history record.
    history = MonitorHistory(tmp_path / "m.json")
    lib = _slib(tmp_path, grabbed=["S01E01"])
    cfg = Config(monitor=MonitorConfig(enabled=True, regrab_hours=48))
    tr = FakeTransmission()
    jf = FakeJellyfin(owned={"tv:1": "jf1"}, episodes={"jf1": set()})  # absent, but no history
    tmdb = FakeTmdb(episodes={1: {"S01E01"}})
    out = await run_series_cycle(cfg, lib, FakeSearch([_r("Show.S01E01.MULTi.1080p", infohash="A")]),
                                 tr, history, jellyfin=jf, tmdb=tmdb)
    assert out == []  # legacy grab kept, no re-grab storm
    assert tr.added == []


# --- Improvement 3: fetch Jellyfin owned() once per cycle ---

async def test_series_cycle_fetches_owned_once(tmp_path):
    lib = SeriesLibrary(tmp_path / "series.json")
    lib.add(WantedSeries(tmdb_id=1, title="ShowA", year="2024", added_at=MNOW))
    lib.add(WantedSeries(tmdb_id=2, title="ShowB", year="2024", added_at=MNOW))
    cfg = Config(monitor=MonitorConfig(enabled=True))
    jf = FakeJellyfin(owned={}, episodes={})
    tmdb = FakeTmdb(episodes={})
    await run_series_cycle(cfg, lib, FakeSearch([]), FakeTransmission(),
                           MonitorHistory(tmp_path / "m.json"), jellyfin=jf, tmdb=tmdb)
    assert jf.owned_calls == 1


# --- Improvement A: re-grab failed movie downloads (Jellyfin as truth) ---

async def test_movie_cycle_regrabs_failed_after_window(tmp_path):
    lib = _lib(tmp_path)
    now = datetime.now(UTC)
    lib.mark_grabbed(1, "Dune.2024.MULTi.old", now - timedelta(hours=72))  # grabbed long ago
    cfg = Config(monitor=MonitorConfig(enabled=True, regrab_hours=48))
    tr = FakeTransmission()
    jf = FakeJellyfin(owned={})  # not present in Jellyfin -> failed download
    created = await run_movie_cycle(cfg, lib, FakeSearch([_r("Dune.2024.MULTi.1080p", seeders=50, infohash="X")]),
                                    tr, MonitorHistory(tmp_path / "m.json"), jellyfin=jf)
    assert len(tr.added) == 1
    assert [r.kind for r in created] == ["grabbed"]


async def test_movie_cycle_present_in_jellyfin_not_regrabbed(tmp_path):
    lib = _lib(tmp_path)
    now = datetime.now(UTC)
    lib.mark_grabbed(1, "Dune.2024.MULTi.old", now - timedelta(hours=72))
    cfg = Config(monitor=MonitorConfig(enabled=True, regrab_hours=48))
    tr = FakeTransmission()
    jf = FakeJellyfin(owned={"movie:1": "jf1"})  # confirmed present
    out = await run_movie_cycle(cfg, lib, FakeSearch([_r("Dune.2024.MULTi.1080p", infohash="X")]),
                                tr, MonitorHistory(tmp_path / "m.json"), jellyfin=jf)
    assert out == []
    assert tr.added == []


async def test_movie_cycle_recent_grab_in_cooldown(tmp_path):
    lib = _lib(tmp_path)
    now = datetime.now(UTC)
    lib.mark_grabbed(1, "Dune.2024.MULTi.old", now - timedelta(hours=1))  # still downloading
    cfg = Config(monitor=MonitorConfig(enabled=True, regrab_hours=48))
    tr = FakeTransmission()
    jf = FakeJellyfin(owned={})
    out = await run_movie_cycle(cfg, lib, FakeSearch([_r("Dune.2024.MULTi.1080p", infohash="X")]),
                                tr, MonitorHistory(tmp_path / "m.json"), jellyfin=jf)
    assert out == []
    assert tr.added == []


async def test_movie_cycle_jellyfin_disabled_keeps_grabbed(tmp_path):
    lib = _lib(tmp_path)
    now = datetime.now(UTC)
    lib.mark_grabbed(1, "Dune.2024.MULTi.old", now - timedelta(hours=72))
    cfg = Config(monitor=MonitorConfig(enabled=True, regrab_hours=48))
    tr = FakeTransmission()
    out = await run_movie_cycle(cfg, lib, FakeSearch([_r("Dune.2024.MULTi.1080p", infohash="X")]),
                                tr, MonitorHistory(tmp_path / "m.json"), jellyfin=None)
    assert out == []
    assert tr.added == []


# --- Jellyfin down: unknown is not "absent" (seen in production, Dexter: Resurrection S01) ---

async def test_series_cycle_sends_nothing_while_jellyfin_is_down(tmp_path):
    # Season 1 was owned before the show was followed: only Jellyfin knew it. Jellyfin
    # restarting (503) read as "no episode", and a second copy of the season was sent.
    lib = _slib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True))
    tr = FakeTransmission()
    jf = FakeJellyfin(down=True)
    tmdb = FakeTmdb(episodes={1: {"S01E01", "S01E02"}})
    out = await run_series_cycle(cfg, lib, FakeSearch([_r("Show.S01.COMPLETE.MULTi.2160p", infohash="P")]),
                                 tr, MonitorHistory(tmp_path / "m.json"), jellyfin=jf, tmdb=tmdb)
    assert out == []
    assert tr.added == []


async def test_series_cycle_skips_a_show_whose_episodes_jellyfin_cannot_list(tmp_path):
    lib = _slib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True))
    tr = FakeTransmission()
    jf = FakeJellyfin(owned={"tv:1": "jf1"}, episodes_down=True)
    tmdb = FakeTmdb(episodes={1: {"S01E01", "S01E02"}})
    out = await run_series_cycle(cfg, lib, FakeSearch([_r("Show.S01.COMPLETE.MULTi.2160p", infohash="P")]),
                                 tr, MonitorHistory(tmp_path / "m.json"), jellyfin=jf, tmdb=tmdb)
    assert out == []
    assert tr.added == []


async def test_series_cycle_uses_the_real_client_failure_signal(tmp_path):
    # The real client never raises: it must still tell "unreachable" from "empty".
    import httpx
    import respx

    from torsearch.config import JellyfinConfig
    from torsearch.jellyfin.client import JellyfinClient

    lib = _slib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True))
    tr = FakeTransmission()
    jf = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    tmdb = FakeTmdb(episodes={1: {"S01E01"}})
    with respx.mock:
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(503))
        out = await run_series_cycle(cfg, lib, FakeSearch([_r("Show.S01E01.MULTi.1080p", infohash="A")]),
                                     tr, MonitorHistory(tmp_path / "m.json"), jellyfin=jf, tmdb=tmdb)
    assert out == []
    assert tr.added == []


async def test_movie_cycle_does_not_regrab_while_jellyfin_is_down(tmp_path):
    lib = _lib(tmp_path)
    now = datetime.now(UTC)
    lib.mark_grabbed(1, "Dune.2024.MULTi.old", now - timedelta(hours=72))
    cfg = Config(monitor=MonitorConfig(enabled=True, regrab_hours=48))
    tr = FakeTransmission()
    jf = FakeJellyfin(down=True)
    out = await run_movie_cycle(cfg, lib, FakeSearch([_r("Dune.2024.MULTi.1080p", seeders=50, infohash="X")]),
                                tr, MonitorHistory(tmp_path / "m.json"), jellyfin=jf)
    assert out == []
    assert tr.added == []


# --- Transmission cannot list: unknown is not "nothing downloading" either ---

async def test_series_cycle_sends_nothing_while_transmission_cannot_list(tmp_path):
    # S01E01 has been downloading for days: neither in Jellyfin yet nor in the recent
    # history. Only Transmission knows; a failed listing must not read as "missing".
    lib = _slib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True))
    tr = FakeTransmission([_Torrent(1, 40.0, name="Show.S01E01.MULTi.1080p")], list_error=True)
    tmdb = FakeTmdb(episodes={1: {"S01E01"}})
    out = await run_series_cycle(cfg, lib, FakeSearch([_r("Show.S01E01.MULTi.2160p", infohash="A")]),
                                 tr, MonitorHistory(tmp_path / "m.json"), jellyfin=FakeJellyfin(), tmdb=tmdb)
    assert out == []
    assert tr.added == []


async def test_free_tv_search_sends_nothing_while_transmission_cannot_list(tmp_path):
    cfg = Config(
        monitor=MonitorConfig(enabled=True),
        saved_searches=[SavedSearch(name="Lanterns", query="Lanterns", category=Category.TV, mode="auto")],
    )
    tr = FakeTransmission([_Torrent(1, 15.0, name="Lanterns.S01E01.MULTi.1080p.mkv")], list_error=True)
    created = await run_cycle(cfg, FakeSearch([_r("Lanterns.S01E01.MULTi.2160p", infohash="E01")]), tr,
                              MonitorHistory(tmp_path / "m.json"))
    assert created == []
    assert tr.added == []


# --- Improvement R2: quality upgrades (movies, opt-in) ---

async def test_movie_cycle_upgrades_quality_when_enabled(tmp_path):
    lib = _lib(tmp_path)
    lib.mark_grabbed(1, "Dune.2024.MULTi.720p", MNOW)
    cfg = Config(monitor=MonitorConfig(enabled=True), library=LibraryConfig(upgrades=True))
    tr = FakeTransmission()
    created = await run_movie_cycle(cfg, lib, FakeSearch([_r("Dune.2024.MULTi.1080p", seeders=50, infohash="U")]),
                                    tr, MonitorHistory(tmp_path / "m.json"))
    assert [r.title for r in created] == ["Dune.2024.MULTi.1080p"]
    assert lib.list()[0].grabbed_title == "Dune.2024.MULTi.1080p"


async def test_movie_cycle_no_upgrade_when_disabled(tmp_path):
    lib = _lib(tmp_path)
    lib.mark_grabbed(1, "Dune.2024.MULTi.720p", MNOW)
    cfg = Config(monitor=MonitorConfig(enabled=True), library=LibraryConfig(upgrades=False))
    tr = FakeTransmission()
    out = await run_movie_cycle(cfg, lib, FakeSearch([_r("Dune.2024.MULTi.1080p", infohash="U")]),
                                tr, MonitorHistory(tmp_path / "m.json"))
    assert out == []
    assert lib.list()[0].grabbed_title == "Dune.2024.MULTi.720p"


async def test_movie_cycle_no_upgrade_when_not_better(tmp_path):
    lib = _lib(tmp_path)
    lib.mark_grabbed(1, "Dune.2024.MULTi.1080p", MNOW)
    cfg = Config(monitor=MonitorConfig(enabled=True), library=LibraryConfig(upgrades=True))
    tr = FakeTransmission()
    out = await run_movie_cycle(cfg, lib, FakeSearch([_r("Dune.2024.MULTi.1080p", infohash="U")]),
                                tr, MonitorHistory(tmp_path / "m.json"))
    assert out == []
    assert tr.added == []


async def test_run_cycle_tv_skips_episodes_already_in_transmission(tmp_path):
    history = MonitorHistory(tmp_path / "m.json")
    cfg = Config(
        monitor=MonitorConfig(enabled=True),
        saved_searches=[SavedSearch(name="Lanterns", query="Lanterns", category=Category.TV, mode="auto")],
    )
    # Transmission already has S01E01 downloading
    tr = FakeTransmission([_Torrent(1, 15.0, name="Lanterns.S01E01.MULTi.1080p.mkv")])
    results = [
        _r("Lanterns.S01E01.MULTi.1080p", infohash="E01-1080"),
        _r("Lanterns.S01E02.MULTi.1080p", infohash="E02-1080"),
    ]
    created = await run_cycle(cfg, FakeSearch(results), tr, history)
    # Should only grab S01E02
    assert len(created) == 1
    assert created[0].title == "Lanterns.S01E02.MULTi.1080p"


async def test_run_cycle_syncs_with_series_library(tmp_path):
    from datetime import UTC, datetime

    from torsearch.library.series import SeriesLibrary
    from torsearch.models import WantedSeries
    history = MonitorHistory(tmp_path / "m.json")
    series_lib = SeriesLibrary(tmp_path / "series.json")
    series_lib.add(WantedSeries(tmdb_id=123, title="Lanterns", grabbed=["S01E01"], added_at=datetime.now(UTC)))

    cfg = Config(
        monitor=MonitorConfig(enabled=True),
        saved_searches=[SavedSearch(name="Lanterns", query="Lanterns", category=Category.TV, mode="auto")],
    )
    tr = FakeTransmission()
    results = [
        _r("Lanterns.S01E01.MULTi.1080p", infohash="E01-1080"),
        _r("Lanterns.S01E02.MULTi.1080p", infohash="E02-1080"),
    ]
    created = await run_cycle(cfg, FakeSearch(results), tr, history, series_library=series_lib)
    # S01E01 was already grabbed in series_lib -> skips S01E01, grabs S01E02
    assert len(created) == 1
    assert created[0].title == "Lanterns.S01E02.MULTi.1080p"
    # Series library is updated with newly grabbed episode
    item = series_lib.get(123)
    assert item is not None and "S01E02" in item.grabbed


async def test_monitor_runner_lock_serializes_concurrent_calls(tmp_path):
    import asyncio

    import pytest
    history = MonitorHistory(tmp_path / "m.json")
    cfg = Config(monitor=MonitorConfig(enabled=True))
    ctx = type("Ctx", (), {"config": cfg, "transmission": FakeTransmission(), "search_service": FakeSearch([])})()
    runner = MonitorRunner(ctx, history)

    order = []

    async def mock_run_cycle(*args, **kwargs):
        order.append("start")
        await asyncio.sleep(0.05)
        order.append("end")
        return []

    import torsearch.monitor.runner as runner_mod
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(runner_mod, "run_cycle", mock_run_cycle)
    try:
        t1 = asyncio.create_task(runner.run_once())
        t2 = asyncio.create_task(runner.run_once())
        await asyncio.gather(t1, t2)
        assert order == ["start", "end", "start", "end"]
    finally:
        monkeypatch.undo()



async def test_run_soon_during_a_cycle_is_not_lost():
    import asyncio

    from torsearch.monitor.runner import MonitorRunner

    class Ctx(CtxBase):
        config = Config(monitor=MonitorConfig(enabled=True, interval_minutes=60))

    runner = MonitorRunner(Ctx(), history=None)
    calls: list[bool] = []
    first_started = asyncio.Event()
    release_first = asyncio.Event()

    async def fake_run_once(force=False):
        calls.append(force)
        if len(calls) == 1:
            first_started.set()
            await release_first.wait()
        return []

    runner.run_once = fake_run_once  # type: ignore[method-assign]
    await runner.start()
    await asyncio.wait_for(first_started.wait(), 1)
    runner.run_soon(force=True)  # clicked while the first cycle runs
    release_first.set()
    for _ in range(50):
        if len(calls) >= 2:
            break
        await asyncio.sleep(0.01)
    await runner.stop()
    assert calls[:2] == [False, True]


async def test_series_folder_not_remembered_when_the_send_fails(tmp_path):
    from torsearch.config import PathsConfig

    class Failing(FakeTransmission):
        async def add(self, url, download_dir=None):
            raise RuntimeError("Transmission down")

    lib = _slib(tmp_path)
    cfg = Config(monitor=MonitorConfig(enabled=True), paths=PathsConfig(by_category={"tv": "/data/series"}))
    await run_series_cycle(cfg, lib, FakeSearch([_r("Show.S01E01.MULTi.1080p", infohash="A")]),
                           Failing(), MonitorHistory(tmp_path / "m.json"))
    assert lib.get(1).folder is None


async def test_free_search_files_an_episode_in_the_folder_jellyfin_knows(tmp_path):
    # A free search for a show nobody follows: S03 joins the existing folder, it must not
    # start "Squid Game/" (a second series in Jellyfin).
    from torsearch.config import PathsConfig
    from torsearch.jellyfin.client import JellyfinSeries

    class Jelly(JellyfinBase):
        enabled = True

        async def series_list(self):
            return [JellyfinSeries("93405", "Squid Game", None, 2021,
                                   "/media/disk2/Squid.Game.S02.MULTi.1080p.WEB.H265-FW", 7)]

    cfg = Config(
        monitor=MonitorConfig(enabled=True), paths=PathsConfig(by_category={"tv": "/downloads/disk2"}),
        saved_searches=[SavedSearch(name="Squid", query="Squid Game", category=Category.TV, mode="auto")],
    )
    tr = FakeTransmission()
    await run_cycle(cfg, FakeSearch([_r("Squid.Game.S03E01.MULTi.1080p", infohash="E01")]), tr,
                    MonitorHistory(tmp_path / "m.json"), jellyfin=Jelly())
    assert tr.dirs == ["/downloads/disk2/Squid.Game.S02.MULTi.1080p.WEB.H265-FW/Saison 03"]


async def test_free_search_of_a_followed_show_uses_its_remembered_folder(tmp_path):
    from torsearch.config import PathsConfig
    from torsearch.library.series import SeriesLibrary
    from torsearch.models import WantedSeries

    lib = SeriesLibrary(tmp_path / "s.json")
    lib.add(WantedSeries(tmdb_id=60625, title="Rick et Morty", original_title="Rick and Morty", year="2013",
                         added_at=datetime.now(UTC), folder="/downloads/disk2/Rick.and.Morty"))
    cfg = Config(
        monitor=MonitorConfig(enabled=True), paths=PathsConfig(by_category={"tv": "/downloads/disk2"}),
        saved_searches=[SavedSearch(name="Rick and Morty", query="Rick and Morty", category=Category.TV,
                                    mode="auto")],
    )
    tr = FakeTransmission()
    await run_cycle(cfg, FakeSearch([_r("Rick.and.Morty.S09E02.MULTi.1080p", infohash="E02")]), tr,
                    MonitorHistory(tmp_path / "m.json"), series_library=lib)
    assert tr.dirs == ["/downloads/disk2/Rick.and.Morty/Saison 09"]
