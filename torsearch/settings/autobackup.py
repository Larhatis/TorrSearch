"""A copy of the database every day: nobody thinks of the download button.

The folder may hold other files (copies made by hand before an update): only names written here
are ever listed or deleted.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from torsearch.db.database import Database
from torsearch.settings.backup import read_backup

KEEP = 7
_NAME = re.compile(r"torsearch-auto-(\d{8})\.db")


@dataclass(frozen=True)
class BackupCopy:
    name: str
    day: date
    size: int

    @property
    def label(self) -> str:
        return f"{self.day:%d/%m/%Y}"


class AutoBackup:
    def __init__(self, db: Database, folder: str | Path):
        self._db = db
        self.folder = Path(folder)
        self.error = ""  # why the last try failed, shown in the settings page

    def copies(self) -> list[BackupCopy]:
        """The copies made by the app, newest first."""
        found = []
        try:
            files = list(self.folder.iterdir())
        except OSError:  # not created yet, or its disk is gone
            return []
        for file in files:
            match = _NAME.fullmatch(file.name)
            if match is None:
                continue
            try:
                found.append(BackupCopy(file.name, datetime.strptime(match[1], "%Y%m%d").date(), file.stat().st_size))
            except (ValueError, OSError):
                continue
        return sorted(found, key=lambda c: c.day, reverse=True)

    def path(self, name: str) -> Path | None:
        """The file of a listed copy; None for any other name (it may come from a URL)."""
        return next((self.folder / c.name for c in self.copies() if c.name == name), None)

    def due(self, today: date) -> bool:
        """Whether today's copy is missing (an app never configured has nothing to save)."""
        return all(c.day != today for c in self.copies()) and not self._db.collection("settings").is_empty()

    def run(self, now: datetime) -> Path:
        """Make today's copy, then drop the oldest ones. Raises without having deleted any."""
        self.folder.mkdir(parents=True, exist_ok=True)
        target = self.folder / f"torsearch-auto-{now:%Y%m%d}.db"
        partial = target.with_suffix(".tmp")
        partial.unlink(missing_ok=True)
        try:
            partial.touch(mode=0o600)  # it holds the API keys
            self._db.backup_to(partial)
            read_backup(partial)  # what "Restaurer" would refuse is not a backup
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
        for old in self.copies()[KEEP:]:
            if old.name != target.name:  # the clock may be wrong after a reboot
                (self.folder / old.name).unlink(missing_ok=True)
        return target
