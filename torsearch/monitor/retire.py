"""Remove an old VOSTFR copy once the French release that replaced it is done (chantier 17).

Deletes data, so every condition must hold: both copies chosen by the surveillance (registry
``auto``), the French one sent later, complete without error for ``RETIRE_AFTER`` (Jellyfin
scanned it meanwhile), covering every episode of the VOSTFR, and not sharing its name.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from torsearch.library.episodes import parse_episodes
from torsearch.monitor.grabs import AUTO, GrabRecord
from torsearch.parser.release import parse_release
from torsearch.search.decision import FRENCH_LANGUAGES
from torsearch.search.matcher import match_media_title
from torsearch.transmission.client import TorrentInfo

logger = logging.getLogger(__name__)

RETIRE_AFTER = timedelta(hours=2)
MAX_RETIRES_PER_CYCLE = 5


def _episodes(title: str) -> set[str]:
    return {ep for ep in parse_episodes(title) if "E" in ep}


def _target_by_title(record: GrabRecord, library, series_library) -> str:
    """The only watched work whose title matches an entry without target (registry before v0.12.0)."""
    release = parse_release(record.title)
    found: list[str] = []
    for movie in library.list() if library is not None else []:
        if match_media_title(release, target_title=movie.title, target_original_title=movie.original_title,
                             target_year=movie.year):
            found.append(f"movie:{movie.tmdb_id}")
    for series in series_library.list() if series_library is not None else []:
        if match_media_title(release, target_title=series.title, target_original_title=series.original_title,
                             is_series=True):
            found.append(f"tv:{series.tmdb_id}")
    return found[0] if len(found) == 1 else ""


def _done(t: TorrentInfo, now: datetime) -> bool:
    return (t.percent >= 100.0 and t.error_code in (0, 1)  # 1 = tracker warning: the data is fine
            and t.done_date is not None and now - t.done_date >= RETIRE_AFTER)


async def retire_replaced_copies(transmission, grabs, config, now: datetime, library=None,
                                 series_library=None) -> list[str]:
    """Delete the VOSTFR copies a finished French release replaced; returns their names."""
    if not config.monitor.enabled or grabs is None:
        return []
    try:
        torrents = {t.info_hash.lower(): t for t in await transmission.list_torrents() if t.info_hash}
    except Exception as exc:
        logger.warning("Retrait des VOSTFR : liste Transmission indisponible (%s)", exc)
        return []

    by_target: dict[str, list[tuple[GrabRecord, TorrentInfo]]] = {}
    for record in grabs.all():
        t = torrents.get(record.info_hash)
        if record.origin != AUTO or t is None:
            continue
        target = record.target or _target_by_title(record, library, series_library)
        if target.startswith(("movie:", "tv:")):
            by_target.setdefault(target, []).append((record, t))

    removed: list[str] = []
    for target, copies in by_target.items():
        french = [(r, t) for r, t in copies if parse_release(r.title).language in FRENCH_LANGUAGES and _done(t, now)]
        for old, old_t in copies:
            if len(removed) >= MAX_RETIRES_PER_CYCLE:
                return removed
            if parse_release(old.title).language != "vostfr":
                continue
            newer = [(r, t) for r, t in french
                     if r.added_at > old.added_at and t.name.strip().lower() != old_t.name.strip().lower()]
            if not newer:
                continue
            if target.startswith("tv:"):
                needed = _episodes(old.title)
                covered = set().union(*(_episodes(r.title) for r, _t in newer))
                if not needed or not needed <= covered:
                    continue
            try:
                await transmission.remove(old_t.id, delete_data=True)
            except Exception as exc:
                logger.warning("Retrait de l'ancienne VOSTFR %s echoue : %s", old_t.name, exc)
                continue
            grabs.forget(old.info_hash)
            removed.append(old_t.name)
            logger.info("Ancienne copie VOSTFR retiree (fichiers compris) : %s, remplacee par %s",
                        old_t.name, newer[0][1].name)
    return removed
