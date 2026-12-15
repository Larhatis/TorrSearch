"""Since when each tracker has been failing without a single successful query."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from torsearch.db.database import Collection

# A tracker down for a few hours is often maintenance: only a lasting outage is worth a message.
OUTAGE_ALERT_AFTER = timedelta(hours=24)


class TrackerOutages:
    """Start of the current outage per tracker, stored so a restart does not reset it.

    The NAS restarts every day: kept in memory only, an outage would never reach 24 h.
    Written only when an outage starts or ends, not on every query.
    """

    def __init__(self, collection: Collection | None = None) -> None:
        self._c = collection
        self._down: dict[str, tuple[datetime, str]] = {}
        for name, data in collection.items() if collection is not None else []:
            self._down[name] = (datetime.fromisoformat(data["since"]), data.get("error", ""))

    def failed(self, name: str, error: str, now: datetime) -> None:
        if name in self._down:
            self._down[name] = (self._down[name][0], error)  # latest error, same start
            return
        self._down[name] = (now, error)
        if self._c is not None:
            self._c.upsert(name, {"since": now.isoformat(), "error": error})

    def succeeded(self, name: str) -> None:
        if self._down.pop(name, None) is not None and self._c is not None:
            self._c.delete(name)

    def since(self, name: str) -> datetime | None:
        entry = self._down.get(name)
        return entry[0] if entry else None

    def down(self, names: Iterable[str], now: datetime,
             after: timedelta = OUTAGE_ALERT_AFTER) -> list[tuple[str, datetime, str]]:
        """Trackers among ``names`` failing for at least ``after``: (name, since, last error)."""
        result = []
        for name in names:
            entry = self._down.get(name)
            if entry is not None and now - entry[0] >= after:
                result.append((name, entry[0], entry[1]))
        return result
