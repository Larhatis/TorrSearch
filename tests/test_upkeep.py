"""What the app does by itself: the copy of the day, the weekly look at the library."""
from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from fakes import CtxBase, JellyfinBase, TmdbBase

from torsearch import upkeep as upkeep_module
from torsearch.config import Config
from torsearch.db.database import Database
from torsearch.library.completion import CompletionReport, LibraryCompletion
from torsearch.settings.autobackup import AutoBackup
from torsearch.upkeep import Upkeep

NOW = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)


class Notifier:
    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    async def notify_message(self, channels, title, body):
        self.sent.append((title, body))


class Ctx(CtxBase):
    def __init__(self):
        self.config, self.jellyfin, self.tmdb = Config(), JellyfinBase(), TmdbBase()


def _setup(tmp_path, report_age: timedelta | None = None, failed: int = 0):
    db = Database(tmp_path / "t.db")
    db.collection("settings").upsert("config", {})
    completion = LibraryCompletion(db.collection("completion"), db.collection("movie_sagas"))
    if report_age is not None:
        report = CompletionReport(at=NOW - report_age, failed=failed)
        db.collection("completion").upsert("report", report.model_dump(mode="json"))
    scans: list[set] = []
    completion.start = lambda j, t, followed=(), now=None: scans.append(set(followed)) or True  # type: ignore
    ctx, notifier = Ctx(), Notifier()
    series = SimpleNamespace(list=lambda: [SimpleNamespace(tmdb_id=8)])
    backup = AutoBackup(db, tmp_path / "copies")
    return Upkeep(ctx, series, completion, backup, notifier=notifier), backup, scans, ctx, notifier


async def test_copy_of_the_day_is_made_once_even_without_surveillance(tmp_path):
    upkeep, backup, _, ctx, notifier = _setup(tmp_path)
    assert not ctx.config.monitor.enabled
    await upkeep.tick(NOW)
    [copy] = backup.copies()
    before = backup.path(copy.name).stat().st_mtime_ns
    await upkeep.tick(NOW + timedelta(minutes=10))
    assert backup.path(copy.name).stat().st_mtime_ns == before
    await upkeep.tick(NOW + timedelta(days=1))
    assert len(backup.copies()) == 2 and notifier.sent == []


async def test_a_failed_copy_is_told_once_a_day_and_tried_again(tmp_path):
    upkeep, backup, _, _, notifier = _setup(tmp_path)
    (tmp_path / "copies").write_text("a file where the folder should be")
    await upkeep.tick(NOW)
    await upkeep.tick(NOW + timedelta(minutes=10))
    assert len(notifier.sent) == 1 and "sauvegarde" in notifier.sent[0][0]
    assert backup.error
    (tmp_path / "copies").unlink()
    await upkeep.tick(NOW + timedelta(minutes=20))
    assert len(backup.copies()) == 1 and backup.error == ""


async def test_library_is_looked_at_every_week(tmp_path):
    upkeep, _, scans, *_ = _setup(tmp_path, report_age=timedelta(days=6, hours=23))
    await upkeep.tick(NOW)
    assert scans == []
    await upkeep.tick(NOW + timedelta(hours=1))
    assert scans == [{8}]  # followed series belong to the surveillance


async def test_a_failed_scan_waits_before_the_next_try(tmp_path):
    upkeep, _, scans, *_ = _setup(tmp_path)  # the fake scan never writes a result, like a failed one
    await upkeep.tick(NOW)
    await upkeep.tick(NOW + timedelta(hours=5))
    assert len(scans) == 1
    await upkeep.tick(NOW + timedelta(hours=6))
    assert len(scans) == 2


async def test_no_scan_without_jellyfin_or_tmdb(tmp_path):
    upkeep, _, scans, ctx, _ = _setup(tmp_path)
    ctx.jellyfin.enabled = False
    await upkeep.tick(NOW)
    ctx.jellyfin.enabled = True  # configured since: no need to wait
    await upkeep.tick(NOW)
    assert len(scans) == 1


async def test_the_loop_survives_an_error_and_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(upkeep_module, "CHECK_SECONDS", 0.001)
    upkeep, *_ = _setup(tmp_path)
    ticks = 0

    async def broken(now=None):
        nonlocal ticks
        ticks += 1
        raise RuntimeError("boum")

    upkeep.tick = broken  # type: ignore[method-assign]
    await upkeep.start()
    for _ in range(200):
        await asyncio.sleep(0.005)
        if ticks > 1:
            break
    await upkeep.stop()
    seen = ticks
    await asyncio.sleep(0.01)
    assert seen > 1 and ticks == seen


async def test_a_partial_result_is_completed_the_next_day(tmp_path):
    upkeep, _, scans, *_ = _setup(tmp_path, report_age=timedelta(hours=23), failed=3)
    await upkeep.tick(NOW)
    assert scans == []
    await upkeep.tick(NOW + timedelta(hours=1))
    assert len(scans) == 1


async def test_unreadable_data_is_not_blamed_on_the_disk(tmp_path):
    upkeep, backup, _, _, notifier = _setup(tmp_path)
    backup._db.collection("movies").upsert("1", {"title": "sans id"})
    await upkeep.tick(NOW)
    [(_, body)] = notifier.sent
    assert "movies" in body and "droits" not in body


async def test_a_slow_disk_does_not_freeze_the_app(tmp_path, monkeypatch):
    upkeep, backup, *_ = _setup(tmp_path)
    monkeypatch.setattr(backup, "due", lambda today: time.sleep(0.3) or False)
    tick = asyncio.create_task(upkeep.tick(NOW))
    await asyncio.sleep(0.01)
    assert not tick.done()  # the loop runs while the folder is read
    await tick
