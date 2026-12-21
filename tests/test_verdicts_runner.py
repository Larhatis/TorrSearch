from datetime import UTC, datetime

from torsearch.config import Config, LibraryConfig, MonitorConfig
from torsearch.library.movies import MovieLibrary
from torsearch.library.series import SeriesLibrary
from torsearch.models import Category, SearchResult, WantedMovie, WantedSeries
from torsearch.monitor.history import MonitorHistory
from torsearch.monitor.runner import run_movie_cycle, run_series_cycle
from torsearch.monitor.schedule import SearchSchedule, movie_signature
from torsearch.monitor.verdicts import SearchVerdicts

NOW = datetime(2026, 12, 15, tzinfo=UTC)
GB = 1024 ** 3


def _r(title, infohash, size=GB, seeders=10):
    return SearchResult(title=title, size=size, seeders=seeders, leechers=0, source="trk",
                        category=Category.MOVIES, download_url="magnet:?xt=urn:btih:" + infohash,
                        infohash=infohash)


class Search:
    def __init__(self, results):
        self.results = results

    async def search(self, query, category):
        return list(self.results)


class Transmission:
    def __init__(self, free=None, add_error=False, list_error=False):
        self.free, self.add_error, self.list_error = free, add_error, list_error
        self.added = []

    async def free_space(self, path):
        return self.free

    async def add(self, url, download_dir=None):
        if self.add_error:
            raise RuntimeError("Transmission refused")
        self.added.append(url)
        return 1

    async def list_torrents(self):
        if self.list_error:
            raise TimeoutError("no answer")
        return []


class Jellyfin:
    def __init__(self, down=False):
        self.enabled, self.down = True, down

    async def owned(self):
        if self.down:
            raise RuntimeError("503")
        return {}

    async def episodes(self, item_id):
        return set()


class Tmdb:
    enabled = True

    def __init__(self, episodes):
        self._episodes = episodes

    async def episodes(self, tv_id):
        return set(self._episodes)


def _movies(tmp_path):
    lib = MovieLibrary(tmp_path / "lib.json")
    lib.add(WantedMovie(tmdb_id=1, title="Dune", year="2024", added_at=NOW))
    return lib


def _series(tmp_path):
    lib = SeriesLibrary(tmp_path / "series.json")
    lib.add(WantedSeries(tmdb_id=1, title="Show", year="2024", added_at=NOW))
    return lib


def _cfg(**library):
    return Config(monitor=MonitorConfig(enabled=True), library=LibraryConfig(**library))


async def _movie_cycle(tmp_path, results, tr=None, verdicts=None, **kw):
    verdicts = verdicts if verdicts is not None else SearchVerdicts()
    await run_movie_cycle(kw.pop("cfg", _cfg()), kw.pop("lib", None) or _movies(tmp_path), Search(results),
                          tr or Transmission(), MonitorHistory(tmp_path / "m.json"), verdicts=verdicts, **kw)
    return verdicts.get("movie:1")


async def test_movie_search_with_only_vo_explains_why(tmp_path):
    v = await _movie_cycle(tmp_path, [_r("Dune.2024.1080p.ENG.WEB", "A")])
    assert v.results == 1 and v.sent == []
    assert v.reasons == {"VO seule": 1}
    assert v.refused == [("Dune.2024.1080p.ENG.WEB", "VO seule")]


async def test_movie_sent_is_recorded(tmp_path):
    v = await _movie_cycle(tmp_path, [_r("Dune.2024.1080p.MULTi.WEB", "A")])
    assert v.sent == ["Dune.2024.1080p.MULTi.WEB"]


async def test_movie_postponed_for_disk_space(tmp_path):
    v = await _movie_cycle(tmp_path, [_r("Dune.2024.1080p.MULTi.WEB", "A", size=20 * GB)],
                           tr=Transmission(free=30 * GB))
    assert v.blocked == "disk"
    assert v.chosen == ["Dune.2024.1080p.MULTi.WEB"] and v.sent == []


async def test_movie_add_failure_is_not_nothing_retained(tmp_path):
    v = await _movie_cycle(tmp_path, [_r("Dune.2024.1080p.MULTi.WEB", "A")], tr=Transmission(add_error=True))
    assert v.chosen == ["Dune.2024.1080p.MULTi.WEB"] and v.sent == []
    assert v.summary == "1 resultat, envoi a Transmission echoue"


async def test_rss_pass_without_send_keeps_the_last_search(tmp_path):
    lib = _movies(tmp_path)
    verdicts = SearchVerdicts()
    verdicts.record("movie:1", NOW, results=7, rejections=[], chosen=[], sent=[])
    schedule = SearchSchedule()
    schedule.mark("movie:1", datetime.now(UTC), movie_signature(lib.list()[0]))
    feed = [_r("Dune.2024.1080p.ENG.WEB", "A")]
    v = await _movie_cycle(tmp_path, [], lib=lib, verdicts=verdicts, feed=feed, schedule=schedule)
    assert v.results == 7  # a partial RSS pass does not overwrite the targeted search


async def test_movie_handled_again_clears_the_postponement(tmp_path):
    verdicts = SearchVerdicts()
    verdicts.block("movie:1", "disk", NOW)
    v = await _movie_cycle(tmp_path, [], verdicts=verdicts)
    assert v.blocked is None and v.summary == "aucun resultat sur les trackers"


async def _series_cycle(tmp_path, results, verdicts, jellyfin=None, tr=None, episodes=("S01E01",), lib=None):
    await run_series_cycle(_cfg(), lib or _series(tmp_path), Search(results), tr or Transmission(),
                           MonitorHistory(tmp_path / "m.json"), jellyfin=jellyfin, tmdb=Tmdb(episodes),
                           verdicts=verdicts)
    return verdicts.get("tv:1")


async def test_series_postponed_while_jellyfin_is_down_then_cleared(tmp_path):
    verdicts = SearchVerdicts()
    lib = _series(tmp_path)
    v = await _series_cycle(tmp_path, [], verdicts, jellyfin=Jellyfin(down=True), lib=lib)
    assert v.blocked == "jellyfin"
    v = await _series_cycle(tmp_path, [], verdicts, jellyfin=Jellyfin(), lib=lib)
    assert v.blocked is None


async def test_series_postponed_while_transmission_cannot_list(tmp_path):
    verdicts = SearchVerdicts()
    v = await _series_cycle(tmp_path, [], verdicts, tr=Transmission(list_error=True))
    assert v.blocked == "transmission"


async def test_series_search_explains_and_records_sends(tmp_path):
    verdicts = SearchVerdicts()
    v = await _series_cycle(tmp_path, [_r("Show.S01E01.1080p.MULTi.WEB", "A"), _r("Show.S01E01.1080p.ENG.WEB", "B")],
                            verdicts)
    assert v.sent == ["Show.S01E01.1080p.MULTi.WEB"]
    assert v.reasons == {"VO seule": 1}


async def test_complete_series_forgets_its_summary(tmp_path):
    verdicts = SearchVerdicts()
    verdicts.record("tv:1", NOW, results=3, rejections=[], chosen=[], sent=[])
    lib = SeriesLibrary(tmp_path / "series.json")
    lib.add(WantedSeries(tmdb_id=1, title="Show", year="2024", added_at=NOW, grabbed=["S01E01"]))
    v = await _series_cycle(tmp_path, [], verdicts, lib=lib)
    assert v is None


def test_build_app_exposes_verdicts_kept_in_the_database(tmp_path):
    from torsearch import main

    d = tmp_path / "data"
    kwargs = {"settings_path": str(d / "settings.json"), "bootstrap_config_path": str(tmp_path / "none.yaml"),
              "monitor_path": str(d / "monitor.json"), "library_path": str(d / "library.json"),
              "series_path": str(d / "series.json"), "users_path": str(d / "users.json"),
              "requests_path": str(d / "requests.json"), "db_path": str(d / "torsearch.db")}
    main.build_app(**kwargs).state.verdicts.block("movie:1", "disk", NOW)
    assert main.build_app(**kwargs).state.verdicts.get("movie:1").blocked == "disk"


async def test_disk_postponement_survives_a_pass_without_targeted_search(tmp_path):
    # Review finding: the next RSS pass wiped "disk" and the card then claimed a Transmission failure.
    lib, verdicts = _movies(tmp_path), SearchVerdicts()
    big = _r("Dune.2024.1080p.MULTi.WEB", "A", size=20 * GB)
    v = await _movie_cycle(tmp_path, [big], tr=Transmission(free=30 * GB), lib=lib, verdicts=verdicts)
    assert v.blocked == "disk"
    schedule = SearchSchedule()
    schedule.mark("movie:1", datetime.now(UTC), movie_signature(lib.list()[0]))
    feed = [_r("Other.Movie.2024.1080p.MULTi", "Z")]
    v = await _movie_cycle(tmp_path, [], tr=Transmission(free=30 * GB), lib=lib, verdicts=verdicts,
                           feed=feed, schedule=schedule)
    assert v.blocked == "disk"
    assert v.summary == "1 resultat, envoi reporte"
    v = await _movie_cycle(tmp_path, [big], tr=Transmission(free=500 * GB), lib=lib, verdicts=verdicts)
    assert v.blocked is None and v.sent == ["Dune.2024.1080p.MULTi.WEB"]


async def test_rss_send_does_not_count_the_whole_feed(tmp_path):
    # Review finding: a send from the feed recorded "150 resultats · 140 autre titre".
    from torsearch.monitor.schedule import series_signature

    lib, verdicts = _series(tmp_path), SearchVerdicts()
    schedule = SearchSchedule()
    schedule.mark("tv:1", datetime.now(UTC), series_signature(lib.list()[0]))
    feed = [_r("Show.S01E01.1080p.MULTi.WEB", "A")] + [_r(f"Other.S01E0{i}.1080p.MULTi", f"O{i}") for i in range(5)]
    await run_series_cycle(_cfg(), lib, Search([]), Transmission(), MonitorHistory(tmp_path / "m.json"),
                           tmdb=Tmdb(("S01E01",)), feed=feed, schedule=schedule, verdicts=verdicts)
    v = verdicts.get("tv:1")
    assert v.sent == ["Show.S01E01.1080p.MULTi.WEB"]
    assert v.results == 1 and "autre titre" not in v.reasons


class DownSearch(Search):
    """Every tracker failed on this pass."""

    def all_down(self):
        return True


async def test_movie_search_with_every_tracker_down_says_so(tmp_path):
    verdicts = SearchVerdicts()
    await run_movie_cycle(_cfg(), _movies(tmp_path), DownSearch([]), Transmission(),
                          MonitorHistory(tmp_path / "m.json"), verdicts=verdicts)
    v = verdicts.get("movie:1")
    assert v.blocked == "trackers" and v.summary == "trackers injoignables"


async def test_series_search_with_every_tracker_down_says_so(tmp_path):
    verdicts = SearchVerdicts()
    await run_series_cycle(_cfg(), _series(tmp_path), DownSearch([]), Transmission(),
                           MonitorHistory(tmp_path / "m.json"), tmdb=Tmdb(("S01E01",)), verdicts=verdicts)
    assert verdicts.get("tv:1").blocked == "trackers"


async def test_rejections_explained_only_when_recorded(tmp_path, monkeypatch):
    import torsearch.monitor.runner as runner
    calls = []
    real = runner.explain_rejections
    monkeypatch.setattr(runner, "explain_rejections", lambda *a, **k: calls.append(1) or real(*a, **k))
    lib = _series(tmp_path)
    schedule = SearchSchedule()
    verdicts = SearchVerdicts()
    await run_series_cycle(_cfg(), lib, Search([]), Transmission(), MonitorHistory(tmp_path / "m.json"),
                           tmdb=Tmdb(("S01E01",)), verdicts=verdicts, schedule=schedule)
    assert len(calls) == 1  # targeted search: recorded
    await run_series_cycle(_cfg(), lib, Search([]), Transmission(), MonitorHistory(tmp_path / "m.json"),
                           tmdb=Tmdb(("S01E01",)), verdicts=verdicts, schedule=schedule,
                           feed=[_r("Other.S01E01.1080p.MULTi.WEB", "Z")])
    assert len(calls) == 1  # RSS pass with nothing sent: nothing recorded, nothing to explain


async def test_series_explanation_sees_the_episodes_as_they_were_before_sending(tmp_path):
    verdicts = SearchVerdicts()
    results = [_r("Show.S01E01.1080p.MULTi.WEB", "A"), _r("Show.S01E01.2160p.MULTi.WEB", "B", seeders=1)]
    v = await _series_cycle(tmp_path, results, verdicts, episodes=())  # no TMDB dates: "have" decides
    assert len(v.sent) == 1
    assert "episodes deja la" not in v.reasons  # the release just sent does not explain the other one
