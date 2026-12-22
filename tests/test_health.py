import asyncio

import httpx
import respx
from fakes import CtxBase

from torsearch.config import Config, IndexerConfig, MetadataConfig, NotificationChannel
from torsearch.health import check_all


class _Service:
    def __init__(self, result=(True, "OK"), enabled=True, delay=0.0, error=None):
        self.enabled = enabled
        self._result, self._delay, self._error = result, delay, error

    async def test(self):
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error:
            raise self._error
        return self._result


class _Ctx(CtxBase):
    def __init__(self, config, transmission, jellyfin, tmdb):
        self.config, self.transmission, self.jellyfin, self.tmdb = config, transmission, jellyfin, tmdb


async def test_statuses_in_display_order_with_states():
    cfg = Config(
        metadata=MetadataConfig(tmdb_api_key="k"),
        indexers=[IndexerConfig(name="t1", url="https://t1.example/api", api_key="k"),
                  IndexerConfig(name="t2", url="https://t2.example/api", api_key="k", enabled=False)],
        notifications=[NotificationChannel(name="d", type="discord", url="https://x")],
    )
    ctx = _Ctx(cfg, _Service((True, "v4.0.6 · 3 torrents")), _Service((False, "Clé API refusée (401/403).")),
               _Service((True, "OK")))
    with respx.mock:
        respx.get("https://t1.example/api").mock(return_value=httpx.Response(200, content=b"<caps/>"))
        statuses = await check_all(ctx)
    assert [(s.name, s.state) for s in statuses] == [
        ("Transmission", "ok"), ("Disques", "off"), ("Jellyfin", "error"), ("TMDB", "ok"),
        ("t1", "ok"), ("t2", "off"), ("Notifications", "off"),
    ]
    assert statuses[0].message == "OK · v4.0.6 · 3 torrents"
    assert statuses[3].message == "OK"
    assert "test manuel" in statuses[6].message


async def test_unconfigured_services_are_off():
    ctx = _Ctx(Config(), _Service(), _Service(enabled=False), _Service(enabled=False))
    statuses = await check_all(ctx)
    assert [(s.name, s.state, s.message) for s in statuses[2:]] == [
        ("Jellyfin", "off", "Non configuré"), ("TMDB", "off", "Non configuré"),
    ]


async def test_tmdb_key_from_environment_is_flagged():
    ctx = _Ctx(Config(), _Service(), _Service(enabled=False), _Service((True, "OK")))  # no stored key
    statuses = await check_all(ctx)
    assert statuses[3].message == "OK · via TMDB_API_KEY"


async def test_a_hanging_service_times_out():
    ctx = _Ctx(Config(), _Service(delay=1.0), _Service(enabled=False), _Service(enabled=False))
    statuses = await check_all(ctx, timeout=0.05)
    assert (statuses[0].state, statuses[0].message) == ("error", "Pas de réponse (délai dépassé).")


async def test_an_unexpected_exception_is_masked():
    boom = RuntimeError("Invalid URL 'http://u:TR-SECRET@:9091/transmission/rpc'")
    ctx = _Ctx(Config(), _Service(error=boom), _Service(enabled=False), _Service(enabled=False))
    statuses = await check_all(ctx)
    assert statuses[0].state == "error" and "TR-SECRET" not in statuses[0].message


def test_folder_covered_across_container_mounts():
    from torsearch.health import folder_covered

    libs = ["/media/disk1/Series", "/media/disk2", "/media/disk1/Films"]
    assert folder_covered("/downloads/disk1/Films", libs)
    assert folder_covered("/downloads/disk2", libs)
    assert folder_covered("/downloads/disk1/Films/Nouveaux/", libs)  # inside a library
    assert not folder_covered("/downloads/disk1", libs)  # root of the disk: outside "Films"
    assert not folder_covered("/downloads/disk3", libs)
    # Jellyfin mounting the host path as-is (deeper than Transmission's mount)
    assert folder_covered("/downloads/Films", ["/srv/dev-disk-by-uuid-1234/Films"])


class _Jelly(_Service):
    def __init__(self, folders):
        super().__init__()
        self._folders = folders

    async def library_folders(self):
        return self._folders


async def test_folders_check_flags_paths_outside_jellyfin():
    from torsearch.config import PathsConfig

    folders = [("Movies", None, ["/media/disk1/Films"]), ("Shows", "tvshows", ["/media/disk2"]),
               ("Collections", "boxsets", ["/config/data/collections"])]
    cfg = Config(paths=PathsConfig(by_category={"movies": "/downloads/disk1", "tv": "/downloads/disk2"}))
    statuses = await check_all(_Ctx(cfg, _Service(), _Jelly(folders), _Service(enabled=False)))
    check = next(s for s in statuses if s.name == "Dossiers")
    assert check.state == "error"
    assert "Films (/downloads/disk1)" in check.message

    cfg = Config(paths=PathsConfig(by_category={"movies": "/downloads/disk1/Films", "tv": "/downloads/disk2",
                                                "other": "/downloads/Divers"}))  # "other" is not checked
    statuses = await check_all(_Ctx(cfg, _Service(), _Jelly(folders), _Service(enabled=False)))
    assert next(s for s in statuses if s.name == "Dossiers").state == "ok"


async def test_folders_check_absent_without_jellyfin():
    statuses = await check_all(_Ctx(Config(), _Service(), _Service(enabled=False), _Service(enabled=False)))
    assert all(s.name != "Dossiers" for s in statuses)


class _SpaceService(_Service):
    def __init__(self, free, **kw):
        super().__init__(**kw)
        self._free = free

    async def free_space(self, path):
        return self._free.get(path)


async def test_disks_line_shows_free_space():
    from torsearch.config import PathsConfig

    cfg = Config(paths=PathsConfig(by_category={"movies": "/d/disk1/Films", "tv": "/d/disk2"}))
    tr = _SpaceService({"/d/disk1/Films": 1_869_000_000_000, "/d/disk2": 638_000_000_000}, result=(True, "v4"))
    statuses = await check_all(_Ctx(cfg, tr, _Service(enabled=False), _Service(enabled=False)))
    disks = next(s for s in statuses if s.name == "Disques")
    assert disks.state == "ok"
    assert disks.message == "OK · Films 1,9 To · Series 638 Go libres"


async def test_disks_line_errors_under_the_threshold():
    from torsearch.config import PathsConfig

    cfg = Config(paths=PathsConfig(by_category={"movies": "/d/disk1/Films", "tv": "/d/disk2"}))
    tr = _SpaceService({"/d/disk1/Films": 1_869_000_000_000, "/d/disk2": 40_000_000_000}, result=(True, "v4"))
    statuses = await check_all(_Ctx(cfg, tr, _Service(enabled=False), _Service(enabled=False)))
    disks = next(s for s in statuses if s.name == "Disques")
    assert disks.state == "error"
    assert "Series 40 Go" in disks.message and "seuil 50 Go" in disks.message


async def test_disks_line_absent_when_transmission_is_down():
    tr = _SpaceService({}, result=(False, "Injoignable"))
    statuses = await check_all(_Ctx(Config(), tr, _Service(enabled=False), _Service(enabled=False)))
    assert "Disques" not in [s.name for s in statuses]


async def test_disks_line_off_when_space_is_unknown():
    from torsearch.config import PathsConfig

    cfg = Config(paths=PathsConfig(by_category={"movies": "/d/disk1/Films", "tv": "/d/disk2"}))
    statuses = await check_all(_Ctx(cfg, _SpaceService({}, result=(True, "v4")), _Service(enabled=False),
                                    _Service(enabled=False)))
    disks = next(s for s in statuses if s.name == "Disques")
    assert disks.state == "off"


class _PortService(_Service):
    def __init__(self, port, **kw):
        super().__init__(**kw)
        self._port = port

    async def port_open(self):
        return self._port


async def test_port_line_ok_when_open():
    statuses = await check_all(_Ctx(Config(), _PortService(True, result=(True, "v4")), _Service(enabled=False),
                                    _Service(enabled=False)))
    port = next(s for s in statuses if s.name == "Port entrant")
    assert port.state == "ok"


async def test_port_line_explains_a_closed_port():
    statuses = await check_all(_Ctx(Config(), _PortService(False, result=(True, "v4")), _Service(enabled=False),
                                    _Service(enabled=False)))
    port = next(s for s in statuses if s.name == "Port entrant")
    assert port.state == "error"
    assert "ferme" in port.message.lower() and "VPN" in port.message


async def test_port_line_absent_when_unknown_or_transmission_down():
    for tr in (_PortService(None, result=(True, "v4")), _PortService(True, result=(False, "Injoignable"))):
        statuses = await check_all(_Ctx(Config(), tr, _Service(enabled=False), _Service(enabled=False)))
        assert "Port entrant" not in [s.name for s in statuses]


class _SlowPortSpaceService(_SpaceService):
    async def port_open(self):
        await asyncio.sleep(0.3)
        return True

    async def free_space(self, path):
        await asyncio.sleep(0.3)
        return self._free.get(path)


async def test_port_and_disks_measured_in_parallel_in_a_fixed_order():
    import time

    from torsearch.config import PathsConfig

    cfg = Config(paths=PathsConfig(by_category={"movies": "/d/disk1/Films"}))
    tr = _SlowPortSpaceService({"/d/disk1/Films": 1_000_000_000_000}, result=(True, "v4"))
    start = time.monotonic()
    statuses = await check_all(_Ctx(cfg, tr, _Service(enabled=False), _Service(enabled=False)))
    assert time.monotonic() - start < 0.55
    names = [s.name for s in statuses]
    assert names[:3] == ["Transmission", "Port entrant", "Disques"]


async def test_port_line_absent_when_the_test_times_out():
    class Hanging(_PortService):
        async def port_open(self):
            await asyncio.sleep(5)

    statuses = await check_all(_Ctx(Config(), Hanging(True, result=(True, "v4")), _Service(enabled=False),
                                    _Service(enabled=False)), timeout=0.1)
    assert "Port entrant" not in [s.name for s in statuses]
