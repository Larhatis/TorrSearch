import asyncio
import contextlib
import threading
import time
from types import SimpleNamespace

from torsearch.config import TransmissionConfig
from torsearch.transmission.client import TorrentInfo, TransmissionClient


class FakeRpc:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.added = []

    def add_torrent(self, url, download_dir=None, timeout=None):
        self.added.append(url)
        self.last_download_dir = download_dir
        self.last_timeout = timeout
        return SimpleNamespace(id=42, hash_string="ABCDEF")


async def test_add_returns_torrent_id_and_passes_url():
    created = {}

    def factory(**kwargs):
        client = FakeRpc(**kwargs)
        created["client"] = client
        return client

    cfg = TransmissionConfig(host="tr.local", port=9092, username="u", password="p")
    tc = TransmissionClient(cfg, client_factory=factory)
    added = await tc.add("magnet:?xt=urn:btih:XYZ")

    assert added.id == 42
    assert added.info_hash == "abcdef"
    assert created["client"].added == ["magnet:?xt=urn:btih:XYZ"]
    assert created["client"].kwargs["host"] == "tr.local"
    assert created["client"].kwargs["port"] == 9092
    assert created["client"].kwargs["protocol"] == "http"



async def test_add_reads_the_legacy_hashstring_field():
    # Older transmission-rpc torrents only expose ``hashString``.
    class LegacyRpc(FakeRpc):
        def add_torrent(self, url, download_dir=None, timeout=None):
            return SimpleNamespace(id=7, hashString="ABC123")

    tc = TransmissionClient(TransmissionConfig(), client_factory=lambda **kw: LegacyRpc(**kw))
    added = await tc.add("magnet:?xt=urn:btih:A")
    assert (added.id, added.info_hash) == (7, "abc123")

async def test_add_passes_download_dir():
    captured = {}

    def factory(**kwargs):
        captured["client"] = FakeRpc(**kwargs)
        return captured["client"]

    tc = TransmissionClient(TransmissionConfig(), client_factory=factory)
    await tc.add("magnet:?xt=urn:btih:A", download_dir="/data/films")
    assert captured["client"].last_download_dir == "/data/films"

    await tc.add("magnet:?xt=urn:btih:B")
    assert captured["client"].last_download_dir is None


async def test_https_config_uses_https_protocol():
    captured = {}

    def factory(**kwargs):
        captured.update(kwargs)
        return FakeRpc(**kwargs)

    await TransmissionClient(TransmissionConfig(https=True), client_factory=factory).add("magnet:?xt=urn:btih:A")
    assert captured["protocol"] == "https"


async def test_empty_credentials_become_none():
    captured = {}

    def factory(**kwargs):
        captured.update(kwargs)
        return FakeRpc(**kwargs)

    await TransmissionClient(TransmissionConfig(), client_factory=factory).add("magnet:?xt=urn:btih:A")
    assert captured["username"] is None
    assert captured["password"] is None


async def test_client_created_once_with_short_timeout():
    created = []

    def factory(**kwargs):
        created.append(kwargs)
        return FakeRpc(**kwargs)

    tc = TransmissionClient(TransmissionConfig(), client_factory=factory)
    await tc.add("magnet:?xt=urn:btih:A")
    await tc.add("magnet:?xt=urn:btih:B")
    assert len(created) == 1
    assert created[0]["timeout"] == 10.0


def _fake_torrent(**o):
    base = dict(id=1, name="ubuntu.iso", progress=42.5, status="downloading",
                rate_download=1000, rate_upload=50, total_size=2000)
    base.update(o)
    return SimpleNamespace(**base)


class FakeRpcFull:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.torrents = [
            _fake_torrent(id=1, name="A"),
            _fake_torrent(id=2, name="B", progress=100.0, status="seeding"),
        ]
        self.calls = []

    def get_torrents(self, arguments=None):
        return self.torrents

    def stop_torrent(self, tid):
        self.calls.append(("stop", tid))

    def start_torrent(self, tid):
        self.calls.append(("start", tid))

    def remove_torrent(self, tid, delete_data=False):
        self.calls.append(("remove", tid, delete_data))


def _client_with(rpc):
    return TransmissionClient(TransmissionConfig(), client_factory=lambda **k: rpc)


async def test_list_torrents_maps_fields():
    infos = await _client_with(FakeRpcFull()).list_torrents()
    assert [i.name for i in infos] == ["A", "B"]
    a = infos[0]
    assert isinstance(a, TorrentInfo)
    assert a.id == 1 and a.percent == 42.5 and a.status == "downloading"
    assert a.down_rate == 1000 and a.up_rate == 50 and a.size == 2000


async def test_pause_calls_stop_torrent():
    rpc = FakeRpcFull()
    await _client_with(rpc).pause(7)
    assert ("stop", 7) in rpc.calls


async def test_resume_calls_start_torrent():
    rpc = FakeRpcFull()
    await _client_with(rpc).resume(7)
    assert ("start", 7) in rpc.calls


async def test_remove_calls_remove_torrent_without_data():
    rpc = FakeRpcFull()
    await _client_with(rpc).remove(7)
    assert ("remove", 7, False) in rpc.calls


async def test_rpc_does_not_block_the_event_loop():
    class SlowRpc(FakeRpcFull):
        def get_torrents(self, arguments=None):
            time.sleep(0.3)  # blocking I/O, like the real transmission-rpc client
            return self.torrents

    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    task = asyncio.create_task(ticker())
    infos = await _client_with(SlowRpc()).list_torrents()
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert [i.name for i in infos] == ["A", "B"]
    assert ticks >= 10  # the loop kept running while the RPC was in flight


async def test_add_gets_a_longer_timeout_than_other_calls():
    # Adding by URL: Transmission answers only after fetching the .torrent itself.
    rpc = FakeRpc()
    await TransmissionClient(TransmissionConfig(), client_factory=lambda **k: rpc).add("https://t/x.torrent")
    assert rpc.last_timeout == 60.0


async def test_handshake_runs_off_the_event_loop_thread():
    seen = {}

    def factory(**kwargs):
        seen["thread"] = threading.get_ident()
        return FakeRpc(**kwargs)

    await TransmissionClient(TransmissionConfig(), client_factory=factory).add("magnet:?xt=urn:btih:A")
    assert seen["thread"] != threading.get_ident()


async def test_failed_handshake_is_retried_on_next_call():
    attempts = []

    def factory(**kwargs):
        attempts.append(kwargs)
        if len(attempts) == 1:
            raise ConnectionError("down")
        return FakeRpc(**kwargs)

    tc = TransmissionClient(TransmissionConfig(), client_factory=factory)
    with contextlib.suppress(ConnectionError):
        await tc.add("magnet:?xt=urn:btih:A")
    assert (await tc.add("magnet:?xt=urn:btih:A")).id == 42
    assert len(attempts) == 2


async def test_calls_do_not_queue_behind_a_dead_host():
    def factory(**kwargs):
        time.sleep(0.3)  # handshake timing out against an unreachable host
        raise ConnectionError("down")

    tc = TransmissionClient(TransmissionConfig(), client_factory=factory)
    start = time.monotonic()
    results = await asyncio.gather(*(tc.list_torrents() for _ in range(4)), return_exceptions=True)
    assert all(isinstance(r, ConnectionError) for r in results)
    assert time.monotonic() - start < 0.6  # in parallel (~0.3 s), not one after another (~1.2 s)


class FakeRpcSession(FakeRpcFull):
    def get_session(self):
        return SimpleNamespace(version="4.0.6 (38c164933e)")

    def session_stats(self):
        return SimpleNamespace(torrent_count=12)


async def test_test_reports_version_and_torrent_count():
    assert await _client_with(FakeRpcSession()).test() == (True, "v4.0.6 · 12 torrents")


async def test_test_never_raises_and_masks_credentials():
    def factory(**kwargs):
        raise RuntimeError("Invalid URL 'http://u:TR-SECRET@:9091/transmission/rpc'")

    ok, message = await TransmissionClient(TransmissionConfig(), client_factory=factory).test()
    assert ok is False
    assert "TR-SECRET" not in message


async def test_test_explains_unreachable_host_and_rejected_credentials():
    from transmission_rpc import TransmissionAuthError, TransmissionConnectError

    def unreachable(**kwargs):
        raise TransmissionConnectError("can't connect to transmission daemon: HTTPConnectionPool(...)")

    def rejected(**kwargs):
        raise TransmissionAuthError("transmission daemon require auth")

    cfg = TransmissionConfig(host="omv", port=9091)
    assert await TransmissionClient(cfg, client_factory=unreachable).test() == (False, "Injoignable (omv:9091).")
    assert await TransmissionClient(cfg, client_factory=rejected).test() == (False, "Identifiants refusés (401).")


def test_torrent_info_formatted_properties():
    t = TorrentInfo(
        id=1,
        name="Film.mkv",
        percent=45.2,
        status="downloading",
        down_rate=12_500_000,
        up_rate=450_000,
        size=4_800_000_000,
        eta=125,
        peers_connected=18,
        peers_sending=12,
        info_hash="abcd1234ef",
    )
    assert t.size_formatted == "4.47 Go"
    assert t.down_rate_formatted == "11.9 Mo/s"
    assert t.up_rate_formatted == "439 Ko/s"
    assert t.eta_formatted == "2m 5s"
    assert t.status_label == "Telechargement"

    # Seeding completion status
    t_done = TorrentInfo(
        id=2, name="Done.mkv", percent=100.0, status="seeding",
        down_rate=0, up_rate=1000, size=500_000, eta=0,
    )
    assert t_done.status_label == "Partage"
    assert t_done.eta_formatted == "Termine"


async def test_remove_with_delete_data():
    rpc = FakeRpcFull()
    await _client_with(rpc).remove(10, delete_data=True)
    assert ("remove", 10, True) in rpc.calls


async def test_list_torrents_maps_extended_fields():
    class ExtendedRpc(FakeRpcFull):
        def get_torrents(self, arguments=None):
            return [
                _fake_torrent(
                    id=3, name="C", progress=75.0, status="downloading",
                    rate_download=500000, rate_upload=10000, total_size=1000000,
                    eta=300, peers_connected=8, peers_sending_to_us=5,
                    hashString="1234567890abcdef", error_string="",
                )
            ]

    infos = await _client_with(ExtendedRpc()).list_torrents()
    assert len(infos) == 1
    c = infos[0]
    assert c.eta == 300
    assert c.peers_connected == 8
    assert c.peers_sending == 5
    assert c.info_hash == "1234567890abcdef"



async def test_list_torrents_reads_added_date_of_transmission_rpc_7():
    from datetime import UTC, datetime

    added = datetime(2026, 10, 29, 10, 50, tzinfo=UTC)
    rpc = FakeRpcFull()
    rpc.torrents = [_fake_torrent(id=1, name="A", added_date=added)]
    infos = await _client_with(rpc).list_torrents()
    assert infos[0].date_added == added


async def test_list_torrents_reads_error_code():
    rpc = FakeRpcFull()
    rpc.torrents = [_fake_torrent(id=1, name="A", error=2, error_string="invalid passkey")]
    infos = await _client_with(rpc).list_torrents()
    assert infos[0].error_code == 2


class SpaceRpc(FakeRpc):
    """Answers ``free_space`` like Transmission: only for folders that exist."""

    existing = {"/downloads/disk2": 638_000_000_000, "/downloads/disk1": 1_900_000_000_000}

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.asked = []

    def free_space(self, path, timeout=None):
        from transmission_rpc import TransmissionError

        self.asked.append(path)
        if not path.startswith("/"):
            raise TransmissionError('Query failed with result "directory path is not absolute".')
        if path not in self.existing:
            raise TransmissionError('Query failed with result "No such file or directory".')
        return self.existing[path]

    def get_session(self, timeout=None):
        return SimpleNamespace(download_dir="/downloads/disk2/")


def _space_client(rpc_cls=SpaceRpc):
    made = {}

    def factory(**kw):
        made["rpc"] = rpc_cls(**kw)
        return made["rpc"]

    return TransmissionClient(TransmissionConfig(), client_factory=factory), made


async def test_free_space_existing_path():
    tc, _ = _space_client()
    assert await tc.free_space("/downloads/disk1") == 1_900_000_000_000


async def test_free_space_walks_up_to_existing_parent():
    # A series/season folder does not exist before its first download.
    tc, made = _space_client()
    assert await tc.free_space("/downloads/disk2/Nouvelle Serie/Saison 01") == 638_000_000_000
    assert made["rpc"].asked == [
        "/downloads/disk2/Nouvelle Serie/Saison 01", "/downloads/disk2/Nouvelle Serie", "/downloads/disk2",
    ]


async def test_free_space_none_uses_session_dir():
    tc, _ = _space_client()
    assert await tc.free_space(None) == 638_000_000_000


async def test_free_space_relative_or_failing_returns_none():
    tc, _ = _space_client()
    assert await tc.free_space("relatif/dossier") is None
    assert await tc.free_space("/nulle/part") is None

    class DownRpc(SpaceRpc):
        def free_space(self, path, timeout=None):
            from transmission_rpc import TransmissionConnectError

            self.asked.append(path)
            raise TransmissionConnectError("down")

    tc2, made = _space_client(DownRpc)
    assert await tc2.free_space("/downloads/disk2/Serie/Saison 01") is None
    assert len(made["rpc"].asked) == 1  # unreachable: no wait per parent folder


async def test_free_space_negative_answer_is_unknown():
    # Some Transmission versions answer success with size-bytes -1 when they cannot measure.
    class MinusOne(SpaceRpc):
        def free_space(self, path, timeout=None):
            return -1

    tc, _ = _space_client(MinusOne)
    assert await tc.free_space("/downloads/disk2") is None


async def test_port_open_answers_true_false_or_none():
    class PortRpc(FakeRpc):
        answer = True

        def port_test(self, timeout=None):
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    for answer, expected in ((True, True), (False, False), (None, None), (ConnectionError("down"), None)):
        PortRpc.answer = answer
        tc = TransmissionClient(TransmissionConfig(), client_factory=lambda **kw: PortRpc(**kw))
        assert await tc.port_open() is expected
