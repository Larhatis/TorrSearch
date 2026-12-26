"""The surveillance of a show TMDB keeps in one season (see test_season_numbering.py)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fakes import TmdbBase
from test_monitor_runner import FakeJellyfin, FakeSearch, FakeTransmission, _grab_record, _r, _slib

from torsearch.config import Config, MonitorConfig
from torsearch.monitor.history import MonitorHistory
from torsearch.monitor.runner import run_series_cycle

FIRST = {f"S01E{n:02d}" for n in range(1, 13)}
SECOND = {f"S02E{n:02d}" for n in range(1, 13)}
TMDB_SECOND = {f"S01E{n:02d}" for n in range(13, 25)}
S02 = "Show.S02.MULTi.1080p.WEB-AAA"


class SplitTmdb(TmdbBase):
    async def episodes(self, tv_id):
        return FIRST | SECOND

    async def moved_episodes(self, tv_id):
        return {f"S01E{n + 12:02d}": f"S02E{n:02d}" for n in range(1, 13)}


class Torrent:
    info_hash = "x"

    def __init__(self, name):
        self.name = name


async def _run(tmp_path, *, owned=FIRST, grabbed=(), skipped=(), torrents=(), records=()):
    lib = _slib(tmp_path, grabbed=list(grabbed))
    if skipped:
        lib.set_skipped(1, list(skipped))
    history = MonitorHistory(tmp_path / "m.json")
    for record in records:
        history.add(record)
    tr = FakeTransmission(torrents=[Torrent(n) for n in torrents])
    created = await run_series_cycle(
        Config(monitor=MonitorConfig(enabled=True)), lib, FakeSearch([_r(S02, seeders=9, infohash="B")]), tr,
        history, jellyfin=FakeJellyfin(owned={"tv:1": "jf"}, episodes={"jf": set(owned)}), tmdb=SplitTmdb())
    return [r.title for r in created]


async def test_the_second_season_is_fetched_though_wrongly_marked_as_obtained(tmp_path):
    """Dan Da Dan: the "S01" pack had been taken for the 24 episodes TMDB knew."""
    pack = "Show.S01.MULTi.1080p.WEB-AAA"
    now = datetime.now(UTC)
    assert await _run(tmp_path, grabbed=FIRST | TMDB_SECOND, torrents=[pack],
                      records=[_grab_record(pack, now - timedelta(hours=1))]) == [S02]


async def test_files_numbered_like_tmdb_are_not_downloaded_again(tmp_path):
    assert await _run(tmp_path, owned=FIRST | TMDB_SECOND) == []


async def test_a_torrent_numbered_like_tmdb_is_not_downloaded_again(tmp_path):
    assert await _run(tmp_path, torrents=["Show.S01E13-E24.MULTi.1080p.WEB-AAA"]) == []


async def test_episodes_left_out_before_the_split_stay_out(tmp_path):
    assert await _run(tmp_path, skipped=TMDB_SECOND) == []
