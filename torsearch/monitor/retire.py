"""Remove an old VOSTFR copy once the French release that replaced it is done (chantier 17).

Deletes data, so every condition must hold: both copies sent by the surveillance (registry
``auto`` and added to Transmission at that time), the French one sent later, complete without
error for ``RETIRE_AFTER`` (Jellyfin scanned it meanwhile), covering every episode of the
VOSTFR, not sharing its name. More than ``MAX_RETIRES_PER_CYCLE`` candidates looks like a
matching bug: nothing is removed and the owner is told once a day.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from torsearch.library.episodes import parse_episodes
from torsearch.monitor.grabs import GrabRecord
from torsearch.monitor.stalled import DailyNotice, _sent_by_surveillance
from torsearch.parser.release import parse_release
from torsearch.search.decision import FRENCH_LANGUAGES
from torsearch.search.matcher import match_media_title
from torsearch.transmission.client import TorrentInfo

logger = logging.getLogger(__name__)

RETIRE_AFTER = timedelta(hours=2)
MAX_RETIRES_PER_CYCLE = 5


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _episodes(title: str) -> set[str]:
    return {ep for ep in parse_episodes(title) if "E" in ep}


def _year(value) -> int | None:
    try:
        return int(str(value)[:4])
    except (TypeError, ValueError):
        return None


def _target_by_title(record: GrabRecord, library, series_library) -> str:
    """The only watched work an entry without target (registry before v0.12.0) can be.

    Strict, as a match deletes data: a movie needs a release without episodes and with its
    year; a series a release with episodes, and the same year (±1) when the release has one.
    """
    release = parse_release(record.title)
    has_episodes = bool(parse_episodes(record.title))
    year = _year(release.year)
    found: list[str] = []
    if not has_episodes and year is not None:
        for movie in library.list() if library is not None else []:
            if _year(movie.year) == year and match_media_title(
                release, target_title=movie.title, target_original_title=movie.original_title,
                target_year=movie.year,
            ):
                found.append(f"movie:{movie.tmdb_id}")
    if has_episodes:
        for series in series_library.list() if series_library is not None else []:
            series_year = _year(series.year)
            if year is not None and (series_year is None or abs(series_year - year) > 1):
                continue
            if match_media_title(release, target_title=series.title,
                                 target_original_title=series.original_title, is_series=True):
                found.append(f"tv:{series.tmdb_id}")
    return found[0] if len(found) == 1 else ""


def _done(t: TorrentInfo, now: datetime) -> bool:
    return (t.percent >= 100.0 and t.error_code in (0, 1)  # 1 = tracker warning: the data is fine
            and t.done_date is not None and now - t.done_date >= RETIRE_AFTER)


def _candidates(torrents: dict[str, TorrentInfo], grabs, now: datetime, library,
                series_library) -> list[tuple[GrabRecord, TorrentInfo, TorrentInfo]]:
    """(old VOSTFR record, its torrent, the French torrent replacing it)."""
    by_target: dict[str, list[tuple[GrabRecord, TorrentInfo]]] = {}
    for record in grabs.all():
        t = torrents.get(record.info_hash)
        if t is None or not _sent_by_surveillance(grabs, t):
            continue  # added by hand (even if the registry later wrote it "auto")
        target = record.target or _target_by_title(record, library, series_library)
        if target.startswith(("movie:", "tv:")):
            by_target.setdefault(target, []).append((record, t))

    found = []
    for target, copies in by_target.items():
        is_series = target.startswith("tv:")
        french = [(r, t) for r, t in copies
                  if parse_release(r.title).language in FRENCH_LANGUAGES and _done(t, now)
                  and bool(_episodes(r.title)) == is_series]
        for old, old_t in copies:
            if parse_release(old.title).language != "vostfr" or bool(parse_episodes(old.title)) != is_series:
                continue
            newer = [(r, t) for r, t in french
                     if _aware(r.added_at) > _aware(old.added_at)
                     and t.name.strip().lower() != old_t.name.strip().lower()]
            if not newer:
                continue
            if is_series:
                needed = _episodes(old.title)
                covered = set().union(*(_episodes(r.title) for r, _t in newer))
                if not needed or not needed <= covered:
                    continue
            found.append((old, old_t, newer[0][1]))
    return found


async def retire_replaced_copies(transmission, grabs, config, now: datetime, library=None, series_library=None,
                                 notifier=None, notice: DailyNotice | None = None) -> list[str]:
    """Delete the VOSTFR copies a finished French release replaced; returns their names."""
    if not config.monitor.enabled or grabs is None:
        return []
    try:
        torrents = {t.info_hash.lower(): t for t in await transmission.list_torrents() if t.info_hash}
    except Exception as exc:
        logger.warning("Retrait des VOSTFR : liste Transmission indisponible (%s)", exc)
        return []

    candidates = _candidates(torrents, grabs, now, library, series_library)
    if len(candidates) > MAX_RETIRES_PER_CYCLE:
        body = (f"{len(candidates)} anciennes copies VOSTFR a retirer d'un coup : retrait suspendu "
                "(verifiez la page Menage).")
        logger.warning("Retrait des VOSTFR suspendu : %s", body)
        if notifier is not None and (notice is None or notice.allow(now.date())):
            try:
                await notifier.notify_message(config.notifications, "Retrait des VOSTFR suspendu", body)
            except Exception as exc:
                logger.warning("Notification du retrait suspendu echouee : %s", exc)
        return []

    removed: list[str] = []
    for old, old_t, french_t in candidates:
        try:
            await transmission.remove(old_t.id, delete_data=True)
        except Exception as exc:
            logger.warning("Retrait de l'ancienne VOSTFR %s echoue : %s", old_t.name, exc)
            continue
        grabs.forget(old.info_hash)
        removed.append(old_t.name)
        logger.info("Ancienne copie VOSTFR retiree (fichiers compris) : %s, remplacee par %s",
                    old_t.name, french_t.name)
    return removed
