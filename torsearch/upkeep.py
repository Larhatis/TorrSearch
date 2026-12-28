"""What the app does by itself, whether or not the surveillance is on (chantier 27).

The daily copy of the database, and the weekly look at what the library lacks. Apart from the
surveillance cycles: pausing them must not stop the backups.
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
from datetime import UTC, datetime, timedelta

from torsearch.library.completion import LibraryCompletion
from torsearch.monitor.stalled import DailyNotice
from torsearch.notifications.notifier import Notifier
from torsearch.settings.autobackup import AutoBackup
from torsearch.settings.backup import BackupError

logger = logging.getLogger(__name__)

CHECK_SECONDS = 600.0
SCAN_EVERY = timedelta(days=7)
SCAN_AGAIN = timedelta(days=1)  # when some works could not be checked
SCAN_RETRY = timedelta(hours=6)  # a failed scan may have asked TMDB about every movie


class Upkeep:
    def __init__(self, ctx, series_library, completion: LibraryCompletion, backup: AutoBackup,
                 notifier: Notifier | None = None):
        self._ctx = ctx
        self._series_library = series_library
        self._completion = completion
        self.backup = backup
        self._notifier = notifier or Notifier()
        self._backup_notice = DailyNotice()  # "backup failed" told at most once a day
        self._scan_tried_at: datetime | None = None
        self._task: asyncio.Task | None = None

    async def tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now(UTC)
        await self._back_up(now.astimezone())  # the days of the server's time zone
        self._scan_library(now)

    async def _back_up(self, now: datetime) -> None:
        # In a thread, like the copy: the folder may be on a disk slow to answer.
        if not await asyncio.to_thread(self.backup.due, now.date()):
            return
        try:
            path = await asyncio.to_thread(self.backup.run, now)
        except (OSError, sqlite3.Error, BackupError) as exc:
            self.backup.error = str(exc) or type(exc).__name__
            logger.warning("Sauvegarde automatique impossible dans %s : %s", self.backup.folder, self.backup.error)
            advice = "" if isinstance(exc, BackupError) else (
                f" Verifie le dossier {self.backup.folder} : place libre et droits d'ecriture.")
            if self._backup_notice.allow(now.date()):
                await self._notifier.notify_message(
                    self._ctx.config.notifications, "TorrSearch - sauvegarde impossible",
                    f"La sauvegarde automatique a echoue : {self.backup.error.rstrip('.')}.{advice}")
            return
        self.backup.error = ""
        logger.info("Sauvegarde automatique : %s", path)

    def _scan_library(self, now: datetime) -> None:
        jellyfin, tmdb = self._ctx.jellyfin, self._ctx.tmdb
        if not (jellyfin.enabled and tmdb.enabled):
            return
        report = self._completion.report()
        if report is not None and now - report.at < (SCAN_AGAIN if report.failed else SCAN_EVERY):
            return
        if self._scan_tried_at is not None and now - self._scan_tried_at < SCAN_RETRY:
            return
        self._scan_tried_at = now
        self._completion.start(jellyfin, tmdb, {s.tmdb_id for s in self._series_library.list()})

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _loop(self) -> None:
        while True:
            # Waits first: after a reboot of the machine, Jellyfin starts later than the app.
            await asyncio.sleep(CHECK_SECONDS)
            try:
                await self.tick()
            except Exception:
                logger.exception("Upkeep failed")
