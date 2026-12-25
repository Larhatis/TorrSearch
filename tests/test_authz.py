from fakes import CtxBase, JellyfinBase, TmdbBase, TransmissionBase
from fastapi.testclient import TestClient

from torsearch.config import Config
from torsearch.db.database import Database
from torsearch.library.movies import MovieLibrary
from torsearch.library.series import SeriesLibrary
from torsearch.monitor.history import MonitorHistory
from torsearch.search.service import SearchService
from torsearch.transmission.client import AddedTorrent, TorrentInfo
from torsearch.users.store import Role, UserStore
from torsearch.web.auth import AuthSettings
from torsearch.web.routes import create_app


class FakeIndexer:
    name = "t1"
    enabled = True

    async def search(self, q, c):
        return []


class FakeTransmission(TransmissionBase):
    def __init__(self):
        self.removed = []

    async def add(self, url, download_dir=None):
        return AddedTorrent(id=1)

    async def list_torrents(self):
        return [TorrentInfo(id=5, name="X", percent=100.0, status="seeding", down_rate=0, up_rate=0,
                            size=1, info_hash="abc")]

    async def remove(self, tid, delete_data=False):
        self.removed.append((tid, delete_data))


class FakeTmdb(TmdbBase):
    enabled = True

    async def trending(self, media_type="all", page=1):
        return []

    async def search(self, q):
        return []


class FakeJellyfin(JellyfinBase):
    base_url = ""
    enabled = False

    async def owned(self):
        return {}


class FakeCtx(CtxBase):
    def __init__(self):
        self.search_service = SearchService([FakeIndexer()])
        self.transmission = FakeTransmission()
        self.config = Config()
        self.tmdb = FakeTmdb()
        self.jellyfin = FakeJellyfin()


def _client(tmp_path):
    store = UserStore(Database(tmp_path / "t.db").collection("users"))
    store.add("admin", "pw", Role.ADMIN)
    store.add("mem", "pw", Role.MEMBER)
    store.add("guest", "pw", Role.GUEST)
    auth = AuthSettings(enabled=True, secret_key="k")
    history = MonitorHistory(tmp_path / "m.json")
    return TestClient(create_app(
        FakeCtx(), auth=auth, users=store, history=history,
        library=MovieLibrary(tmp_path / "lib.json"),
        series_library=SeriesLibrary(tmp_path / "series.json"),
    ))


def _login(client, user):
    client.post("/login", data={"username": user, "password": "pw", "next": "/"},
                follow_redirects=False)


def test_login_sets_role_in_session(tmp_path):
    client = _client(tmp_path)
    _login(client, "mem")
    # member reaches a member route -> proves role was stored and honored
    assert client.get("/search", params={"q": "x"}).status_code == 200


def test_guest_blocked_from_admin_and_member_routes(tmp_path):
    client = _client(tmp_path)
    _login(client, "guest")
    assert client.get("/settings").status_code == 403
    assert client.get("/search", params={"q": "x"}).status_code == 403
    assert client.post("/download", data={"download_url": "magnet:?x"}).status_code == 403
    assert client.get("/surveillance").status_code == 403
    assert client.get("/library").status_code == 403
    for kind in ("movies", "series"):
        assert client.get(f"/{kind}/1/follow").status_code == 403
        assert client.get(f"/{kind}/1/availability").status_code == 403
        assert client.post(f"/{kind}/1/follow", data={"mode": "all"}).status_code == 403
    # Watching a work starts automatic downloads: guests go through requests, never this.
    assert client.post("/discover/library/add",
                       data={"media_type": "movie", "tmdb_id": "1", "title": "X"}).status_code in (403, 404, 405)


def test_guest_allowed_on_open_routes(tmp_path):
    client = _client(tmp_path)
    _login(client, "guest")
    assert client.get("/").status_code == 200
    assert client.get("/discover").status_code == 200


def test_member_blocked_from_admin_routes_only(tmp_path):
    client = _client(tmp_path)
    _login(client, "mem")
    assert client.get("/settings").status_code == 403
    assert client.get("/surveillance").status_code == 403
    assert client.get("/library").status_code == 403
    # but member can use the member capabilities
    assert client.get("/search", params={"q": "x"}).status_code == 200
    assert client.get("/downloads").status_code == 200


def test_admin_allowed_everywhere(tmp_path):
    client = _client(tmp_path)
    _login(client, "admin")
    assert client.get("/settings").status_code == 200
    assert client.get("/surveillance").status_code == 200
    assert client.get("/search", params={"q": "x"}).status_code == 200


def test_guest_redirected_to_discover_after_login(tmp_path):
    client = _client(tmp_path)
    resp = client.post("/login", data={"username": "guest", "password": "pw", "next": "/"},
                       follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/discover"


def test_member_lands_on_home_after_login(tmp_path):
    client = _client(tmp_path)
    resp = client.post("/login", data={"username": "mem", "password": "pw", "next": "/"},
                       follow_redirects=False)
    assert resp.headers["location"] == "/"


def test_status_panel_is_admin_only(tmp_path):
    client = _client(tmp_path)
    for user in ("guest", "mem"):
        _login(client, user)
        assert client.get("/settings/status").status_code == 403
        client.post("/logout", follow_redirects=False)


def test_only_admin_deletes_torrent_files(tmp_path):
    client = _client(tmp_path)
    removed = client.app.state.ctx.transmission.removed
    _login(client, "mem")
    assert client.post("/downloads/abc/delete?delete_data=true").status_code == 403
    assert "+ Donnees" not in client.get("/downloads/list").text
    client.post("/downloads/abc/delete")  # the torrent alone: files stay on disk
    assert removed == [(5, False)]
    client.post("/logout")
    _login(client, "admin")
    assert "+ Donnees" in client.get("/downloads/list").text
    client.post("/downloads/abc/delete?delete_data=true")
    assert removed == [(5, False), (5, True)]
