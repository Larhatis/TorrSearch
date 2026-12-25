from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta

from torsearch.db.database import Collection
from torsearch.models import as_utc

# The RSS feed catches new releases every cycle; targeted searches only hunt the backlog,
# so they run far less often (tracker-friendly), more often while a gap is fresh.
SAVED_SEARCH_INTERVAL = timedelta(hours=6)
_NEW_MOVIE_DAYS = 7
_FRESH_EPISODE_DAYS = 2
_RECENT_EPISODE_DAYS = 14


class SearchSchedule:
    """When each watched item (``movie:<id>``, ``tv:<id>``, ``saved:<name>``) was last
    searched on the trackers. Persisted when given a collection, in memory otherwise.

    Each mark stores a ``signature`` of the item's state (status, grabbed episodes, query):
    when the item changes (regrab, re-added, episodes unmarked), it is due again at once.
    """

    def __init__(self, collection: Collection | None = None):
        self._c = collection
        self._mem: dict[str, tuple[datetime, str]] = {}

    def _get(self, key: str) -> tuple[datetime, str] | None:
        if self._c is None:
            return self._mem.get(key)
        data = self._c.get(key)
        if not data:
            return None
        at = datetime.fromisoformat(data["at"])
        return as_utc(at), data.get("sig", "")

    def last(self, key: str) -> datetime | None:
        entry = self._get(key)
        return entry[0] if entry else None

    def mark(self, key: str, at: datetime, signature: str = "") -> None:
        if self._c is None:
            self._mem[key] = (at, signature)
        else:
            self._c.upsert(key, {"at": at.isoformat(), "sig": signature})

    def is_due(self, key: str, interval: timedelta, now: datetime, signature: str = "") -> bool:
        entry = self._get(key)
        if entry is None or entry[1] != signature:
            return True
        return now - entry[0] >= interval


def movie_signature(movie) -> str:
    signature = f"{movie.added_at.isoformat()}|{movie.status}|{movie.grabbed_title or ''}"
    return f"{signature}|q={movie.quality}" if movie.quality else signature


def series_signature(series) -> str:
    signature = f"{series.added_at.isoformat()}|{','.join(sorted(series.grabbed))}"
    if series.skipped:
        signature += f"|{','.join(sorted(series.skipped))}"
    return f"{signature}|q={series.quality}" if series.quality else signature


def saved_signature(saved) -> str:
    return f"{saved.query}|{saved.category.value}"


def movie_interval(movie, now: datetime) -> timedelta:
    added = as_utc(movie.added_at)
    if now - added < timedelta(days=_NEW_MOVIE_DAYS):
        return timedelta(hours=6)
    return timedelta(hours=24)


def series_interval(missing_air_dates: Iterable[str | None], today: date) -> timedelta:
    """Search often while a missing episode is fresh, then back off."""
    ages: list[int] = []
    for value in missing_air_dates:
        if not value:
            continue
        try:
            ages.append((today - date.fromisoformat(value)).days)
        except ValueError:
            continue
    if not ages:
        return timedelta(hours=6)
    youngest = min(ages)
    if youngest <= _FRESH_EPISODE_DAYS:
        return timedelta(hours=1)
    if youngest <= _RECENT_EPISODE_DAYS:
        return timedelta(hours=6)
    return timedelta(hours=24)
