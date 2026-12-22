"""Episodes the user chose not to fetch stay out of the surveillance, whatever happened before."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from fakes import JellyfinBase

from torsearch.jellyfin.client import JellyfinItem
from torsearch.library.series import SeriesLibrary
from torsearch.models import WantedSeries
from torsearch.monitor.runner import _series_have
from torsearch.monitor.schedule import series_signature
from torsearch.monitor.stalled import _unmark_series_episodes

NOW = datetime.now(UTC)


def _series(**kw):
    return WantedSeries(tmdb_id=7, title="Lost", added_at=NOW, **kw)


def _item(item_id, tmdb="7"):
    return JellyfinItem(id=item_id, name="Lost", media_type="tv", tmdb_id=tmdb)


class Jelly(JellyfinBase):
    enabled = True

    def __init__(self, items, episodes):
        self.items, self.eps = items, episodes

    async def items_or_none(self):
        return self.items

    async def episodes_or_none(self, item_id):
        return self.eps.get(item_id)


async def _have(series, jelly, records=()):
    return await _series_have(series, jelly, {"tv:7": "b"}, list(records), NOW, timedelta(hours=48))


async def test_skipped_episode_grabbed_long_ago_is_not_fetched_again():
    old = SimpleNamespace(kind="grabbed", title="Lost.S01E01.MULTi.1080p", search="Lost", at=NOW - timedelta(days=60),
                          source="t")
    jelly = Jelly([_item("b")], {"b": {"S02E01"}})
    assert "S01E01" not in await _have(_series(grabbed=["S01E01"]), jelly, [old])
    assert "S01E01" in await _have(_series(skipped=["S01E01"]), jelly, [old])
    assert "S01E01" in await _have(_series(skipped=["S01E01"]), None, [])


async def test_series_split_over_two_jellyfin_folders():
    jelly = Jelly([_item("a"), _item("b"), _item("z", "8")], {"a": {"S01E01"}, "b": {"S02E01"}, "z": {"S09E09"}})
    assert await _have(_series(), jelly) == {"S01E01", "S02E01"}
    jelly.eps.pop("a")  # one folder does not answer: unknown
    assert await _have(_series(), jelly) is None
    jelly.items = None
    assert await _have(_series(), jelly) is None


def test_purged_pack_does_not_bring_skipped_episodes_back(tmp_path):
    library = SeriesLibrary(tmp_path / "s.json")
    library.add(_series(grabbed=["S02E06"], skipped=["S02E01"]))
    _unmark_series_episodes(library, library.get(7), "Lost.S02.MULTi.1080p")
    assert library.get(7).grabbed == [] and library.get(7).skipped == ["S02E01"]


def test_user_can_ask_for_a_skipped_episode_again(tmp_path):
    library = SeriesLibrary(tmp_path / "s.json")
    library.add(_series(skipped=["S01E01", "S01E02"]))
    before = series_signature(library.get(7))
    library.unmark_grabbed(7, ["S01E01"], skipped=True)
    assert library.get(7).skipped == ["S01E02"]
    assert series_signature(library.get(7)) != before  # searched at once
    assert series_signature(_series()).endswith("|")  # unchanged without skipped episodes
