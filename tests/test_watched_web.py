from __future__ import annotations

from datetime import UTC, datetime

from fakes import CtxBase, JellyfinBase, TransmissionBase
from fastapi.testclient import TestClient

from torsearch.config import Config
from torsearch.db.database import Database
from torsearch.jellyfin.client import LibraryFile, WatchReport
from torsearch.library.movies import MovieLibrary
from torsearch.library.series import SeriesLibrary
from torsearch.models import WantedMovie, WantedSeries
from torsearch.monitor.grabs import AUTO, GrabRegistry
from torsearch.search.service import SearchService
from torsearch.transmission.client import TorrentInfo
from torsearch.users.store import Role, UserStore
from torsearch.web.auth import AuthSettings
from torsearch.web.routes import create_app

URL = "/downloads/cleanup/watched"


def _t(id, name, d):
    return TorrentInfo(id=id, name=name, percent=100.0, status="seeding", down_rate=0, up_rate=0,
                       size=1, info_hash=f"h{id}", download_dir=d)


def _files():
    show = "/media/disk2/Show/"
    return [
        LibraryFile(id="heat", kind="movie", name="Heat", year=1995, tmdb_id="949", size=8 * 1024**3,
                    paths=("/media/disk1/Films/Heat.mkv",)),
        LibraryFile(id="dune", kind="movie", name="Dune", year=2021, tmdb_id="438", size=1,
                    paths=("/media/disk1/Films/Dune.mkv",)),
        *(LibraryFile(id=f"e{n}", kind="episode", name="Show", tmdb_id="7", size=1, series_id="s",
                      season=1, episode=n, paths=(f"{show}Show.S01/e{n}.mkv",)) for n in (1, 2)),
    ]


class Jelly(JellyfinBase):
    def __init__(self):
        self.report = WatchReport(files=_files(), played={"Ana": {"heat": "2026-11-29T23:00:00Z", "e1": "", "e2": ""}},
                                  started={"Bob": {"heat"}})
        self.refreshed = 0

    async def watched(self):
        if isinstance(self.report, Exception):
            raise self.report
        return self.report

    async def refresh(self):
        self.refreshed += 1
        return True


class Tx(TransmissionBase):
    def __init__(self, library, series):
        self.torrents = [_t(1, "Heat.mkv", "/downloads/disk1/Films"), _t(2, "Dune.mkv", "/downloads/disk1/Films"),
                         _t(3, "Show.S01", "/downloads/disk2/Show")]
        self.library, self.series = library, series
        self.removed: list[tuple[int, bool]] = []
        self.seen: list[tuple[bool, list[str]]] = []
        self.fail = False

    async def list_torrents(self):
        return list(self.torrents)

    async def remove(self, torrent_id, delete_data=False):
        self.seen.append((self.library.get(949) is not None, self.series.get(7).skipped))
        if self.fail:
            raise RuntimeError("refus http://user:secret@host/")
        self.removed.append((torrent_id, delete_data))
        self.torrents = [t for t in self.torrents if t.id != torrent_id]


class Ctx(CtxBase):
    def __init__(self, tx, jelly):
        self.search_service = SearchService([])
        self.transmission, self.jellyfin, self.tmdb, self.config = tx, jelly, None, Config()


def _client(tmp_path, **kw):
    db = Database(tmp_path / "t.db")
    library, series = MovieLibrary(db.collection("movies")), SeriesLibrary(db.collection("series"))
    now = datetime.now(UTC)
    library.add(WantedMovie(tmdb_id=949, title="Heat", added_at=now))
    series.add(WantedSeries(tmdb_id=7, title="Show", added_at=now, skipped=["S00E01"]))
    grabs = GrabRegistry(db.collection("grabs"))
    grabs.record("h1", "Heat", AUTO, "movie:949")
    tx, jelly = Tx(library, series), Jelly()
    app = create_app(Ctx(tx, jelly), library=library, series_library=series, grabs=grabs, **kw)
    return TestClient(app), tx, jelly


def test_page_loads_the_list_afterwards(tmp_path):
    client, *_ = _client(tmp_path)
    assert f'hx-get="{URL}"' in client.get("/downloads/cleanup").text


def test_list_says_who_saw_what_and_preselects_nothing(tmp_path):
    client, *_ = _client(tmp_path)
    html = client.get(URL).text
    assert "Heat" in html and "Saison 1" in html and "Dune" not in html
    assert "Ana" in html and "Bob" in html and "29/11/2026" in html and "8.0 Go" in html
    assert 'value="movie:heat"' in html and "checked" not in html


def test_deleting_a_movie_leaves_the_watch_first_then_deletes_files(tmp_path):
    client, tx, jelly = _client(tmp_path)
    html = client.post(URL, data={"works": ["movie:heat", "movie:dune", "movie:zzz"]}).text
    assert tx.removed == [(1, True)]  # Dune was never watched
    assert tx.seen[0][0] is False  # no longer hunted when its files go
    assert client.app.state.grabs.get("h1") is None
    assert jelly.refreshed == 1
    assert 'value="movie:heat"' not in html and "Heat" not in html.split("</p>", 1)[1]


def test_deleting_a_season_skips_its_episodes_and_keeps_following(tmp_path):
    client, tx, _ = _client(tmp_path)
    client.post(URL, data={"works": ["season:s:1"]})
    assert tx.removed == [(3, True)]
    assert tx.seen[0][1] == ["S00E01", "S01E01", "S01E02"]
    assert client.app.state.series_library.get(7) is not None


def test_nothing_deleted_when_the_torrent_is_not_found(tmp_path):
    client, tx, _ = _client(tmp_path)
    tx.torrents = []
    html = client.post(URL, data={"works": ["movie:heat"]}).text
    assert tx.removed == [] and client.app.state.library.get(949) is not None
    assert "disabled" in html


def test_failures_are_reported_without_secrets(tmp_path):
    client, tx, jelly = _client(tmp_path)
    tx.fail = True
    html = client.post(URL, data={"works": ["movie:heat"]}).text
    assert "Heat" in html and "secret" not in html and "echec" in html.lower()
    jelly.report = RuntimeError("http://jelly/?api_key=SECRET")
    html = client.get(URL).text
    assert "Jellyfin" in html and "SECRET" not in html


def test_watched_list_without_jellyfin(tmp_path):
    client, _, jelly = _client(tmp_path)
    jelly.enabled = False
    assert "Reglages" in client.get(URL).text


def test_admin_only(tmp_path):
    users = UserStore(Database(tmp_path / "u.db").collection("users"))
    users.add("bob", "password1", Role.MEMBER)
    client, tx, _ = _client(tmp_path, auth=AuthSettings(enabled=True, secret_key="k"), users=users)
    client.post("/login", data={"username": "bob", "password": "password1", "next": "/"})
    assert client.get(URL).status_code == 403
    assert client.post(URL, data={"works": ["movie:heat"]}).status_code == 403
    assert tx.removed == []
