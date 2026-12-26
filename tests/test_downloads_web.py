from datetime import UTC, datetime, timedelta

from fakes import JellyfinBase, TransmissionBase
from fastapi.testclient import TestClient

from torsearch.config import Config
from torsearch.transmission.client import TorrentInfo
from torsearch.web.routes import create_app


class FakeTransmission(TransmissionBase):
    def __init__(self, torrents=None, fail=False):
        self._torrents = torrents or []
        self._fail = fail
        self.calls = []

    async def list_torrents(self):
        if self._fail:
            raise RuntimeError("down")
        return self._torrents

    async def pause(self, tid):
        self.calls.append(("pause", tid))

    async def resume(self, tid):
        self.calls.append(("resume", tid))

    async def remove(self, tid, delete_data=False):
        self.calls.append(("remove", tid, delete_data))


class FakeJellyfin(JellyfinBase):
    enabled = True

    def __init__(self):
        self.refreshed = False
        self.base_url = "http://jf:8096"

    async def refresh(self):
        self.refreshed = True
        return True

    async def owned(self):
        return {}


class FakeContext:
    def __init__(self, transmission, jellyfin=None):
        self.transmission = transmission
        self.jellyfin = jellyfin or FakeJellyfin()
        self.search_service = None
        self.config = Config()


def _client(transmission, jellyfin=None):
    return TestClient(create_app(FakeContext(transmission, jellyfin=jellyfin)))


def _ti(**o):
    base = dict(id=1, name="ubuntu.iso", percent=50.0, status="downloading",
                down_rate=1024, up_rate=0, size=2_000_000_000)
    base.update(o)
    return TorrentInfo(**base)


def test_downloads_page_has_autorefresh_container():
    resp = _client(FakeTransmission()).get("/downloads")
    assert resp.status_code == 200
    assert 'id="downloads-list"' in resp.text
    assert "every 3s" in resp.text


def test_downloads_list_renders_torrents():
    resp = _client(FakeTransmission([_ti(name="MyShow.S01E01"), _ti(id=2, name="MyMovie")])).get("/downloads/list")
    assert resp.status_code == 200
    assert "MyShow.S01E01" in resp.text
    assert "MyMovie" in resp.text


def test_downloads_list_empty_shows_placeholder():
    resp = _client(FakeTransmission([])).get("/downloads/list")
    assert "Aucun" in resp.text


def test_downloads_list_shows_error_when_transmission_down():
    resp = _client(FakeTransmission(fail=True)).get("/downloads/list")
    assert resp.status_code == 200
    assert "injoignable" in resp.text.lower()


def test_pause_calls_transmission_and_rerenders():
    fake = FakeTransmission([_ti(id=5, name="X")])
    resp = _client(fake).post("/downloads/5/pause")
    assert resp.status_code == 200
    assert ("pause", 5) in fake.calls


def test_resume_calls_transmission():
    fake = FakeTransmission([_ti(id=5, name="X", status="stopped")])
    _client(fake).post("/downloads/5/resume")
    assert ("resume", 5) in fake.calls


def test_delete_calls_transmission():
    fake = FakeTransmission([_ti(id=5, name="X", info_hash="abc")])
    _client(fake).post("/downloads/abc/delete")
    assert ("remove", 5, False) in fake.calls


def test_delete_calls_transmission_with_delete_data():
    fake = FakeTransmission([_ti(id=5, name="X", info_hash="abc")])
    _client(fake).post("/downloads/abc/delete?delete_data=true")
    assert ("remove", 5, True) in fake.calls


def test_delete_targets_infohash_not_a_stale_id():
    # Transmission renumbers its torrents on restart: the page's id may now be another torrent.
    fake = FakeTransmission([_ti(id=1, name="Other", info_hash="other"), _ti(id=7, name="X", info_hash="ABC")])
    _client(fake).post("/downloads/abc/delete?delete_data=true")
    assert fake.calls == [("remove", 7, True)]


def test_delete_of_a_vanished_torrent_removes_nothing():
    fake = FakeTransmission([_ti(id=5, name="Other", info_hash="other")])
    resp = _client(fake).post("/downloads/abc/delete?delete_data=true")
    assert fake.calls == []
    assert "introuvable" in resp.text


def test_list_buttons_target_infohash():
    fake = FakeTransmission([_ti(id=5, name="X", info_hash="abc")])
    html = _client(fake).get("/downloads/list").text
    assert "/downloads/abc/delete" in html
    assert "/downloads/5/delete" not in html


def test_activity_alias_renders_downloads_page():
    resp = _client(FakeTransmission()).get("/activity")
    assert resp.status_code == 200
    assert 'id="downloads-list"' in resp.text


def test_scan_jellyfin_calls_refresh_and_returns_toast():
    jelly = FakeJellyfin()
    resp = _client(FakeTransmission(), jellyfin=jelly).post("/downloads/scan-jellyfin")
    assert resp.status_code == 200
    assert jelly.refreshed is True
    assert "Jellyfin" in resp.text


def test_downloads_list_displays_eta_and_rates():
    torrent = _ti(
        name="Blockbuster.2024.1080p",
        percent=62.5,
        status="downloading",
        down_rate=8_500_000,
        up_rate=250_000,
        size=3_500_000_000,
        eta=185,
        peers_connected=14,
    )
    resp = _client(FakeTransmission([torrent])).get("/downloads/list")
    assert resp.status_code == 200
    assert "Blockbuster.2024.1080p" in resp.text
    assert "8.1 Mo/s" in resp.text
    assert "3m 5s" in resp.text
    assert "Telechargement" in resp.text


class _LeakyTransmission(FakeTransmission):
    async def list_torrents(self):
        raise RuntimeError("Invalid URL 'http://u:TR-SECRET@:9091/transmission/rpc'")


def test_transmission_errors_never_show_credentials():
    resp = _client(_LeakyTransmission()).get("/downloads/list")
    assert "injoignable" in resp.text.lower()
    assert "TR-SECRET" not in resp.text


def test_downloads_list_filters_and_counters():
    t_down = _ti(id=1, name="Downloading.Movie", percent=50.0, status="downloading", down_rate=1000, up_rate=0)
    t_seed = _ti(id=2, name="Completed.Movie", percent=100.0, status="seeding", down_rate=0, up_rate=500)
    t_pause = _ti(id=3, name="Paused.Movie", percent=20.0, status="stopped", down_rate=0, up_rate=0)
    torrents = [t_down, t_seed, t_pause]
    fake = FakeTransmission(torrents)
    client = _client(fake)

    # 1. Filter: all (default)
    resp_all = client.get("/downloads/list")
    assert resp_all.status_code == 200
    assert "Downloading.Movie" in resp_all.text
    assert "Completed.Movie" in resp_all.text
    assert "Paused.Movie" in resp_all.text
    # Tabs exist with counters
    assert "En cours" in resp_all.text
    assert "Termines" in resp_all.text
    assert "Actifs" in resp_all.text
    assert "En pause" in resp_all.text

    # 2. Filter: downloading
    resp_down = client.get("/downloads/list?filter=downloading")
    assert resp_down.status_code == 200
    assert "Downloading.Movie" in resp_down.text
    assert "Completed.Movie" not in resp_down.text
    assert "Paused.Movie" not in resp_down.text
    assert 'filter=downloading' in resp_down.text

    # 3. Filter: completed
    resp_comp = client.get("/downloads/list?filter=completed")
    assert resp_comp.status_code == 200
    assert "Completed.Movie" in resp_comp.text
    assert "Downloading.Movie" not in resp_comp.text

    # 4. Filter: active
    resp_act = client.get("/downloads/list?filter=active")
    assert resp_act.status_code == 200
    assert "Downloading.Movie" in resp_act.text  # down_rate = 1000
    assert "Completed.Movie" in resp_act.text    # up_rate = 500
    assert "Paused.Movie" not in resp_act.text   # rate = 0

    # 5. Filter: paused
    resp_pause = client.get("/downloads/list?filter=paused")
    assert resp_pause.status_code == 200
    assert "Paused.Movie" in resp_pause.text
    assert "Downloading.Movie" not in resp_pause.text

    # 6. Action preserves filter query
    resp_action = client.post("/downloads/1/pause?filter=downloading")
    assert resp_action.status_code == 200
    assert 'filter=downloading' in resp_action.text




def test_downloads_list_never_triggers_jellyfin_scans():
    """Polling the Activity list must not scan Jellyfin: the monitor loop does it once per cycle.

    The page used to fire one full library scan per finished torrent after every app or
    Transmission restart (ids kept in memory), i.e. hundreds of scans at once.
    """
    jelly = FakeJellyfin()
    torrents = [_ti(id=900 + i, name=f"Done.{i}", percent=100.0, status="seeding") for i in range(3)]
    resp = _client(FakeTransmission(torrents), jellyfin=jelly).get("/downloads/list")
    assert resp.status_code == 200
    assert jelly.refreshed is False


def test_every_deletion_asks_for_confirmation():
    fake = FakeTransmission([_ti(id=5, name='X "2024" & Co', info_hash="abc")])
    html = _client(fake).get("/downloads/list").text
    buttons = [b for b in html.split("<button")[1:] if "/delete" in b.split(">")[0]]
    assert len(buttons) == 2
    for button in buttons:
        assert 'hx-confirm="' in button and "X &#34;2024&#34; &amp; Co" in button.split("</button>")[0]
    assert "Les fichiers restent" in buttons[0]
    assert "definitif" in buttons[1]


def _many(n):
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return [_ti(id=i, name=f"Torrent.{i:03d}.end", percent=100.0, status="seeding", down_rate=0,
                info_hash=f"h{i}", date_added=start + timedelta(days=i)) for i in range(n)]


def test_page_opens_on_running_downloads_with_a_search_field():
    html = _client(FakeTransmission()).get("/downloads").text
    assert 'hx-get="/downloads/list?filter=downloading"' in html
    assert 'name="q"' in html
    # Outside the list, which is redrawn every 3 s: typing must not lose the focus.
    assert html.index('name="q"') < html.index('id="downloads-list"')


def test_list_shows_the_newest_torrents_and_a_button_for_more():
    client = _client(FakeTransmission(_many(70)))
    html = client.get("/downloads/list?filter=completed").text
    assert html.count(".end</span>") == 30
    assert html.index("Torrent.069.end</span>") < html.index("Torrent.040.end</span>")
    assert "Torrent.039.end" not in html
    assert "Voir plus" in html and "limit=60" in html
    everything = client.get("/downloads/list?filter=completed&limit=90").text
    assert everything.count(".end</span>") == 70
    assert "Voir plus" not in everything


def test_search_matches_words_whatever_the_dots_and_accents():
    torrents = [_ti(id=1, name="Les.Évadés.1994.MULTi"), _ti(id=2, name="Dune.2021.MULTi")]
    client = _client(FakeTransmission(torrents))
    html = client.get("/downloads/list", params={"q": "evades  les"}).text
    assert "vadés.1994" in html
    assert "Dune.2021" not in html
    assert "Aucun torrent" in client.get("/downloads/list", params={"q": "matrix"}).text


def test_refresh_and_actions_keep_the_search_and_the_length():
    client = _client(FakeTransmission(_many(70)))
    state = "filter=completed&amp;limit=60&amp;q=a%26b%20torrent"
    html = client.get("/downloads/list", params={"filter": "completed", "limit": 60, "q": "a&b torrent"}).text
    assert f'hx-get="/downloads/list?{state}"' in html
    html = client.post("/downloads/1/pause?filter=completed&limit=60&q=torrent").text
    assert html.count(".end</span>") == 60
    assert "/pause?filter=completed&amp;limit=60&amp;q=torrent" in html


def test_a_silly_limit_is_bounded():
    client = _client(FakeTransmission(_many(3)))
    assert client.get("/downloads/list?limit=-5").text.count(".end</span>") == 3


def test_the_refreshing_list_sets_no_inherited_hx_sync():
    """htmx hands hx-sync down: "drop" on the list would ignore a click made during a refresh."""
    client = _client(FakeTransmission(_many(1)))
    for html in (client.get("/downloads").text, client.get("/downloads/list").text):
        assert "hx-sync" not in html.split('<div id="downloads-list"')[1].split(">")[0]
