"""What is missing from the Jellyfin library: movies of a started saga, episodes of a series."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection as AnyCollection
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta

from pydantic import BaseModel, Field

from torsearch.db.database import Collection
from torsearch.models import MediaResult
from torsearch.redact import redact
from torsearch.search.matcher import normalize_title

logger = logging.getLogger(__name__)

STALE_AFTER = timedelta(hours=24)
_SAGA_ID_TTL = timedelta(days=30)
_PARALLEL = 5


class ScanFailed(Exception):
    """Nothing could be learned: the previous result stays. The message is shown."""


class SagaGap(BaseModel):
    id: int
    name: str
    owned: int
    total: int  # released movies only
    missing: list[MediaResult]
    last_owned: str | None = None  # release date of the newest owned one

    @property
    def sequels(self) -> list[MediaResult]:
        return [m for m in self.missing if self.last_owned and m.released and m.released > self.last_owned]

    @property
    def newest(self) -> str | None:
        return max((m.released for m in self.sequels if m.released), default=None)


class SeriesGap(BaseModel):
    show: MediaResult
    holes: list[str]  # missing before the last owned episode
    following: list[str]  # missing after it
    newest: str | None = None  # air date of the last of ``following``


class CompletionReport(BaseModel):
    at: datetime
    sagas: list[SagaGap] = Field(default_factory=list)
    series: list[SeriesGap] = Field(default_factory=list)
    renumbered: list[str] = Field(default_factory=list)  # series that cannot be compared with TMDB
    failed: int = 0  # works TMDB or Jellyfin did not answer for: unknown, not missing


def _position(code: str) -> tuple[int, int]:
    season, _, episode = code[1:].partition("E")
    return int(season), int(episode)


def describe_episodes(codes: Iterable[str]) -> str:
    """``S02E03, saison 3 (8 episodes)``."""
    seasons: dict[int, list[str]] = {}
    for code in sorted(codes, key=_position):
        seasons.setdefault(_position(code)[0], []).append(code)
    return ", ".join(found[0] if len(found) == 1 else f"saison {n} ({len(found)} episodes)"
                     for n, found in seasons.items())


def _is_owned(movie: MediaResult, owned_ids: set[int], unidentified: AnyCollection[tuple[str, int | None]]) -> bool:
    if movie.tmdb_id in owned_ids:
        return True
    names = {normalize_title(t) for t in (movie.title, movie.original_title) if t}
    year = int(movie.year) if movie.year else None
    return any(name in names and (year is None or have is None or abs(have - year) <= 1)
               for name, have in unidentified)


async def scan(jellyfin, tmdb, followed: AnyCollection[int] = (), saga_id=None,
               now: datetime | None = None) -> CompletionReport:
    """Compare the Jellyfin library with TMDB. ``followed`` series belong to the surveillance."""
    items = await jellyfin.items_or_none()
    if items is None:
        raise ScanFailed("Jellyfin ne repond pas.")
    saga_id = saga_id or tmdb.saga_id
    report = CompletionReport(at=now or datetime.now(UTC))
    limit = asyncio.Semaphore(_PARALLEL)

    async def limited(call, *args):
        async with limit:
            return await call(*args)

    # -- sagas
    movies = [i for i in items if i.media_type == "movie"]
    owned_ids = {int(m.tmdb_id) for m in movies if m.tmdb_id and m.tmdb_id.isdigit()}
    unidentified = {(normalize_title(t), m.year) for m in movies if not m.tmdb_id
                    for t in (m.name, m.original_title) if t}
    found = await asyncio.gather(*(limited(saga_id, i) for i in sorted(owned_ids)))
    report.failed += sum(1 for s in found if s is None)
    saga_ids = sorted({s for s in found if s})
    for sid, saga in zip(saga_ids, await asyncio.gather(*(limited(tmdb.saga, s) for s in saga_ids)), strict=True):
        if saga is None:
            report.failed += 1
            continue
        name, parts = saga
        missing = [m for m in parts if not _is_owned(m, owned_ids, unidentified)]
        if missing:
            report.sagas.append(SagaGap(
                id=sid, name=name, owned=len(parts) - len(missing), total=len(parts), missing=missing,
                last_owned=max((m.released for m in parts if m.released and m not in missing), default=None)))
    report.sagas.sort(key=lambda s: (-s.owned / s.total, s.name))
    report.sagas.sort(key=lambda s: s.newest or "", reverse=True)  # stable: the order above settles ties

    # -- series (the same show may live in two folders)
    shows: dict[int, list] = {}
    for item in items:
        if item.media_type == "tv" and item.tmdb_id and item.tmdb_id.isdigit() and int(item.tmdb_id) not in followed:
            shows.setdefault(int(item.tmdb_id), []).append(item)
    gaps = await asyncio.gather(*(limited(series_gap, jellyfin, tmdb, i, items) for i in shows))
    for folders, gap in zip(shows.values(), gaps, strict=True):
        if gap == "unknown":
            report.failed += 1
        elif gap == "renumbered":
            report.renumbered.append(folders[0].name)
        elif isinstance(gap, SeriesGap):
            report.series.append(gap)
    report.series.sort(key=lambda g: normalize_title(g.show.title))
    report.series.sort(key=lambda g: g.newest or "", reverse=True)
    report.renumbered.sort()

    # Saga ids come from the cache: in an outage, the sagas fail, not each of their movies.
    if report.failed and report.failed >= found.count(None) + len(saga_ids) + len(shows):
        raise ScanFailed("TMDB ou Jellyfin ne repond pas.")
    return report


def _same_show(item, folder) -> bool:
    names = {normalize_title(t) for t in (folder.name, folder.original_title) if t}
    return bool(names & {normalize_title(t) for t in (item.name, item.original_title) if t}) and (
        item.year is None or folder.year is None or abs(item.year - folder.year) <= 1)


async def series_gap(jellyfin, tmdb, tmdb_id: int, items: list) -> SeriesGap | str | None:
    """What a series lacks, given every Jellyfin item: ``None`` when nothing, ``unknown`` when a
    service did not answer, ``renumbered`` when its episodes cannot be compared with TMDB's."""
    shows = [i for i in items if i.media_type == "tv"]
    folders = [i for i in shows if i.tmdb_id == str(tmdb_id)]
    if any(not i.tmdb_id and _same_show(i, f) for i in shows for f in folders):
        return "renumbered"  # the surveillance cannot see the episodes of an unidentified folder
    have: set[str] = set()
    for item in folders:
        episodes = await jellyfin.episodes_or_none(item.id)
        if episodes is None:
            return "unknown"
        have |= {e for e in episodes if _position(e)[0] >= 1}
    if not have:
        return None  # an empty folder says nothing about what is wanted
    seasons = await tmdb.seasons(tmdb_id)
    if not seasons or any(s.episode_count and not s.episodes for s in seasons):
        return "unknown"  # TMDB, or one of its seasons, did not load
    episodes_known = [e for s in seasons for e in s.episodes]
    if have - {e.code for e in episodes_known}:
        # Numbered another way (anime mostly): everything would read as missing.
        return "renumbered"
    today = date.today().isoformat()
    aired = {e.code: e.air_date for e in episodes_known if e.air_date and e.air_date <= today}
    missing = sorted(aired.keys() - have, key=_position)
    if not missing:
        return None
    show = await tmdb.get_details("tv", tmdb_id)
    if show is None:
        return "unknown"
    last = max(map(_position, have))
    following = [e for e in missing if _position(e) > last]
    return SeriesGap(show=show, holes=[e for e in missing if _position(e) < last], following=following,
                     newest=max((aired[e] for e in following), default=None))


class LibraryCompletion:
    """Runs the scan in the background and keeps its last result, plus what the user ignores."""

    def __init__(self, store: Collection, saga_ids: Collection):
        self._store = store
        self._saga_ids = saga_ids
        self._task: asyncio.Task | None = None
        self.error = ""

    def report(self) -> CompletionReport | None:
        data = self._store.get("report")
        return CompletionReport.model_validate(data) if data else None

    def is_stale(self, now: datetime | None = None) -> bool:
        report = self.report()
        return report is None or (now or datetime.now(UTC)) - report.at >= STALE_AFTER

    def ignored(self) -> dict[str, str]:
        """``{"saga:86": name, "tv:7": name}``."""
        return self._store.get("ignored") or {}

    def ignore(self, key: str, name: str) -> None:
        self._store.upsert("ignored", {**self.ignored(), key: name})

    def restore(self, key: str) -> None:
        self._store.upsert("ignored", {k: v for k, v in self.ignored().items() if k != key})

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self, jellyfin, tmdb, followed: AnyCollection[int] = (), now: datetime | None = None) -> bool:
        if self.running:
            return False
        self._task = asyncio.create_task(self._scan(jellyfin, tmdb, followed, now or datetime.now(UTC)))
        return True

    async def wait(self) -> None:
        if self._task is not None:
            await self._task

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _scan(self, jellyfin, tmdb, followed: AnyCollection[int], now: datetime) -> None:
        async def saga_id(movie_id: int) -> int | None:
            known = self._saga_ids.get(str(movie_id))
            if known and now - datetime.fromisoformat(known["at"]) < _SAGA_ID_TTL:
                return known["saga"]
            found = await tmdb.saga_id(movie_id)
            if found is not None:
                self._saga_ids.upsert(str(movie_id), {"saga": found, "at": now.isoformat()})
            return found

        try:
            report = await scan(jellyfin, tmdb, followed, saga_id=saga_id, now=now)
            self._store.upsert("report", report.model_dump(mode="json"))
            self.error = ""
            logger.info("Bibliotheque analysee : %d saga(s) et %d serie(s) incompletes, %d non verifiee(s)",
                        len(report.sagas), len(report.series), report.failed)
        except ScanFailed as exc:
            self.error = str(exc)
            logger.warning("Analyse de la bibliotheque impossible : %s", exc)
        except Exception as exc:  # a background task: nobody else would report it
            self.error = "Erreur inattendue, voir le journal."
            logger.warning("Analyse de la bibliotheque interrompue : %s", redact(repr(exc)))
