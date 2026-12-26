"""Chantier 26: the French dub (VFF) comes before the Quebec one (VFQ), and replaces it."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from test_vf_replaces_vostfr import FakeTmdb, FakeTransmission, Search, _cfg, _movie, _reason, _res, _series

from torsearch.models import Category
from torsearch.monitor.history import MonitorHistory, MonitorRecord
from torsearch.monitor.runner import run_movie_cycle, run_series_cycle
from torsearch.monitor.schedule import SearchSchedule
from torsearch.monitor.stalled import _earlier_movie_grab
from torsearch.parser.release import parse_release
from torsearch.search.decision import select_best_movie_release

VFQ = "Digger.2026.MULTi.VFQ.1080p.WEB-GRP"
VFF = "Digger.2026.MULTi.VFF.1080p.WEB-GRP"


@pytest.mark.parametrize(("title", "language", "vff"), [
    (VFQ, "vfq", False),
    ("Paper.Tiger.2026.MULTi.CA.HDR.2160p.WEB.H265-SUPPLY", "vfq", False),
    (VFF, "multi", True),
    ("Digger.2026.MULTI.VF2.1080p.WEB-GRP", "multi", True),  # both dubs
    ("Digger.2026.MULTi.VFF.VFQ.1080p.WEB-GRP", "multi", True),
    ("Digger.2026.TRUEFRENCH.1080p.WEB-GRP", "vff", True),
    ("Digger.2026.MULTi.1080p.WEB-GRP", "multi", False),
    ("Ca.2017.MULTi.1080p.WEB-GRP", "multi", False),
    ("CA.2017.MULTi.1080p.WEB-GRP", "multi", False),
])
def test_dub_read_from_the_name(title, language, vff):
    release = parse_release(title)
    assert (release.language, release.vff) == (language, vff)


def _best(*results):
    return select_best_movie_release(list(results), "Digger", target_year="2026", qualities=["2160p", "1080p"]).title


def test_vff_is_chosen_first_and_vfq_when_alone():
    assert _best(_res(VFQ, seeders=500), _res(VFF, seeders=2)) == VFF
    assert _best(_res(VFQ), _res("Digger.2026.VOSTFR.2160p.WEB-X")) == VFQ


def test_vff_replaces_vfq():
    assert _reason(VFF, VFQ) == "language"
    assert _reason("Digger.2026.MULTi.VF2.2160p.WEB-X", VFQ) == "language"
    assert _reason("Digger.2026.MULTi.1080p.WEB-X", VFQ) is None  # maybe the same dub
    assert _reason("Digger.2026.MULTi.VFQ.2160p.WEB-X", VFQ) is None
    assert _reason(VFF, "Digger.2026.MULTi.VFQ.2160p.WEB-GRP") is None  # not at the cost of the picture
    assert _reason(VFQ, "Digger.2026.VOSTFR.2160p.WEB-X") == "language"


def test_proper_never_brings_a_worse_language():
    from test_replacements import _reason as recent
    assert recent("Digger.2026.PROPER.MULTi.VFQ.1080p.WEB-GRP", VFF) is None
    assert recent("Digger.2026.PROPER.MULTi.VFQ.1080p.WEB-GRP", VFQ) == "repack"


async def _cycle(tmp_path, grabbed, results, names=()):
    db, lib = _movie(tmp_path, grabbed)
    search, tx = Search(results), FakeTransmission(names=names)
    records = await run_movie_cycle(_cfg(), lib, search, tx, MonitorHistory(db), schedule=SearchSchedule())
    return [r.title for r in records], lib.get(1).grabbed_title, search.calls


async def test_movie_in_vfq_gets_its_vff_even_with_the_vfq_in_transmission(tmp_path):
    # A "MULTi" 2160p that does not name its dub must not hide the VFF either.
    results = [_res("Digger.2026.MULTi.2160p.WEB-X"), _res(VFF, seeders=2), _res(VFQ)]
    sent, grabbed, _ = await _cycle(tmp_path, VFQ, results, names=["Digger.2026.MULTi.CA.1080p.WEB-GRP.mkv"])
    assert sent == [VFF] and grabbed == VFF


async def test_movie_in_vfq_waits_for_the_vff(tmp_path):
    sent, grabbed, calls = await _cycle(tmp_path, VFQ, [_res("Digger.2026.MULTi.VFQ.2160p.WEB-X")])
    assert sent == [] and grabbed == VFQ and calls >= 1


async def test_vff_already_in_transmission_ends_the_hunt(tmp_path):
    sent, grabbed, calls = await _cycle(tmp_path, VFQ, [_res(VFF)], names=["Digger.2026.MULTi.VFF.1080p.WEB-X.mkv"])
    assert sent == [] and calls == 0 and grabbed == "Digger.2026.MULTi.VFF.1080p.WEB-X.mkv"


async def test_episode_in_vfq_gets_its_vff_once(tmp_path):
    vfq, vff = "Severance.S01E01.MULTi.VFQ.1080p.WEB-GRP", "Severance.S01E01.MULTi.VFF.1080p.WEB-GRP"
    for held, sent in ((vfq, [vff]), ("Severance.S01E01.MULTi.VFF.2160p.WEB-X", [])):
        lib, history = _series(tmp_path / str(len(sent)), vfq)
        for expected in (sent, []):
            records = await run_series_cycle(_cfg(), lib, Search([_res(vff, Category.TV)]),
                                             FakeTransmission(names=[held + ".mkv"]), history, tmdb=FakeTmdb(),
                                             schedule=SearchSchedule())
            assert [r.title for r in records] == expected


def test_purged_copy_falls_back_only_on_what_it_replaced(tmp_path):
    db, lib = _movie(tmp_path, VFF)
    history, now = MonitorHistory(db), datetime.now(UTC)
    history.add(MonitorRecord(search="Digger (2026)", title=VFQ, source="t", download_url="m", kind="grabbed",
                              at=now - timedelta(days=9)))
    assert _earlier_movie_grab(history, lib.get(1), VFF, now).title == VFQ
    # A second VFQ was sent because the first one had failed: that one is not "there".
    assert _earlier_movie_grab(history, lib.get(1), "Digger.2026.MULTi.VFQ.2160p.WEB-X", now) is None
