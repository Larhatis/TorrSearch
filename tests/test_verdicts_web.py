from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from torsearch.context import AppContext
from torsearch.library.movies import MovieLibrary
from torsearch.library.series import SeriesLibrary
from torsearch.models import Category, SearchResult, WantedMovie, WantedSeries
from torsearch.monitor.history import MonitorHistory
from torsearch.monitor.verdicts import SearchVerdicts
from torsearch.settings.store import SettingsStore
from torsearch.web.routes import create_app
from torsearch.web.templating import ago

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _r(title, seeders=10):
    return SearchResult(title=title, size=1, seeders=seeders, leechers=0, source="trk",
                        category=Category.MOVIES, download_url="magnet:?xt=urn:btih:" + title)


def test_ago():
    assert ago(NOW - timedelta(seconds=20), now=NOW) == "il y a 1 min"
    assert ago(NOW - timedelta(minutes=5), now=NOW) == "il y a 5 min"
    assert ago(NOW - timedelta(hours=3), now=NOW) == "il y a 3 h"
    assert ago(NOW - timedelta(days=3), now=NOW) == "il y a 3 j"


def _client(tmp_path, verdicts):
    movies = MovieLibrary(tmp_path / "lib.json")
    series = SeriesLibrary(tmp_path / "series.json")
    app = create_app(AppContext(SettingsStore(tmp_path / "settings.json")),
                     history=MonitorHistory(tmp_path / "m.json"), library=movies, series_library=series,
                     verdicts=verdicts)
    return TestClient(app), movies, series


def test_surveillance_card_explains_a_wanted_movie(tmp_path):
    verdicts = SearchVerdicts()
    verdicts.record("movie:1", datetime.now(UTC), results=12,
                    rejections=[(_r(f"Dune.ENG.{i}"), "unsupported_language:vo") for i in range(9)]
                    + [(_r(f"Dune.REMUX.{i}"), "too_large") for i in range(3)], chosen=[], sent=[])
    verdicts.block("movie:1", "disk", datetime.now(UTC))
    client, movies, _ = _client(tmp_path, verdicts)
    _monitor_on(client)
    movies.add(WantedMovie(tmdb_id=1, title="Dune", year="2024", added_at=NOW))
    html = client.get("/surveillance").text
    assert "12 resultats, aucun retenu" in html
    assert "9 VO seule" in html and "3 trop gros" in html
    assert "Reporte : disque plein" in html


def test_surveillance_card_of_a_grabbed_movie_has_no_explanation(tmp_path):
    verdicts = SearchVerdicts()
    verdicts.record("movie:1", datetime.now(UTC), results=4, rejections=[], chosen=[], sent=[])
    client, movies, _ = _client(tmp_path, verdicts)
    movies.add(WantedMovie(tmdb_id=1, title="Dune", year="2024", added_at=NOW))
    movies.mark_grabbed(1, "Dune.2024.1080p.MULTi", NOW)
    assert "aucun retenu" not in client.get("/surveillance").text


def test_surveillance_card_explains_a_series(tmp_path):
    verdicts = SearchVerdicts()
    verdicts.block("tv:7", "jellyfin", datetime.now(UTC))
    client, _, series = _client(tmp_path, verdicts)
    _monitor_on(client)
    series.add(WantedSeries(tmdb_id=7, title="Show", year="2024", added_at=NOW))
    assert "Reporte : Jellyfin injoignable" in client.get("/surveillance").text


def test_surveillance_page_without_verdicts_store(tmp_path):
    client, movies, _ = _client(tmp_path, None)
    movies.add(WantedMovie(tmdb_id=1, title="Dune", year="2024", added_at=NOW))
    assert "Recherche active trackers" in client.get("/surveillance").text


def _monitor_on(client):
    from torsearch.config import MonitorConfig
    from torsearch.settings.mutations import set_monitor
    ctx = client.app.state.ctx
    ctx.update_settings(set_monitor(ctx.config, MonitorConfig(enabled=True)))


def test_postponement_says_since_when(tmp_path):
    verdicts = SearchVerdicts()
    verdicts.block("movie:1", "disk", datetime.now(UTC) - timedelta(hours=3))
    client, movies, _ = _client(tmp_path, verdicts)
    _monitor_on(client)
    movies.add(WantedMovie(tmdb_id=1, title="Dune", year="2024", added_at=NOW))
    assert "Reporte : disque plein (il y a 3 h)" in client.get("/surveillance").text


def test_postponement_hidden_while_monitoring_is_off(tmp_path):
    verdicts = SearchVerdicts()
    verdicts.block("movie:1", "disk", datetime.now(UTC))
    client, movies, _ = _client(tmp_path, verdicts)
    movies.add(WantedMovie(tmdb_id=1, title="Dune", year="2024", added_at=NOW))
    assert "Reporte" not in client.get("/surveillance").text
