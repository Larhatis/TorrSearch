from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

from torsearch.library.episodes import parse_episodes
from torsearch.monitor.grabs import AUTO
from torsearch.monitor.history import MonitorRecord
from torsearch.search.decision import wants_better_language

logger = logging.getLogger(__name__)

# More candidates than this in one cycle points at a network or VPN outage, not at dead
# releases: nothing is purged then.
MAX_PURGES_PER_CYCLE = 3
SOURCES_PATIENCE = timedelta(hours=24)  # grace when the tracker announces sources

# Transmission error code for a local failure (disk full, permissions): another release
# would fail the same way, so it never justifies a purge.
_LOCAL_ERROR = 3

# A registry entry vouches for a torrent only if Transmission added it at that moment: adding a
# release that is already there (added by hand) returns the older, existing torrent.
SAME_ADD_TOLERANCE = timedelta(minutes=15)

# What trackers answer for a torrent they do not (or no longer) know.
_FORGOTTEN_MARKERS = (
    "unregistered", "not registered", "torrent not found", "unknown torrent", "does not exist",
    "not exist", "n'existe pas", "introuvable", "info_hash not found", "infohash not found",
)


def tracker_forgot_torrent(error_code: int, error_string: str) -> bool:
    """Whether Transmission's error says the tracker does not know this torrent any more."""
    if error_code == _LOCAL_ERROR or not error_string:
        return False
    message = error_string.lower()
    return any(marker in message for marker in _FORGOTTEN_MARKERS)


class DailyNotice:
    """Lets a recurring warning through once per day (kept in memory, per process)."""

    def __init__(self) -> None:
        self._last: date | None = None

    def due(self, today: date) -> bool:
        """Whether a warning would get through today (without using up the day)."""
        return self._last != today

    def allow(self, today: date) -> bool:
        if self._last == today:
            return False
        self._last = today
        return True


class PurgeBreaker:
    """Keeps the purge off after a mass die-off until a cycle finds no candidate at all.

    The torrents of one outage come back, or cross the grace period, a few at a time:
    without this memory the next cycle would purge the last three of them. Kept in memory,
    per process, like ``DailyNotice``.
    """

    def __init__(self) -> None:
        self.tripped = False


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _sent_by_surveillance(grabs, t) -> bool:
    """Whether the registry records ``t`` as chosen by the surveillance, added at that time."""
    record = grabs.get(t.info_hash) if t.info_hash else None
    if record is None or record.origin != AUTO or t.date_added is None:
        return False
    return abs(_aware(t.date_added) - _aware(record.added_at)) <= SAME_ADD_TOLERANCE


def _purge_reason(t, now: datetime, window: timedelta, patience: bool = True) -> str | None:
    """"stalled" or "error" when ``t`` is certainly dead, else None (never purge on doubt).

    With ``patience=False`` the sources announced by the tracker are ignored: the breaker
    counts those torrents too (an outage leaves the last scrape's sources in place).
    """
    # Only an active download is judged: not a finished, paused, queued or checking one.
    if t.percent >= 100.0 or t.status.lower() != "downloading":
        return None
    # Never judge a torrent whose age is unknown, nor one younger than the grace period: a
    # fresh torrent is at 0 % without peers while it fetches metadata.
    if t.date_added is None or now - _aware(t.date_added) < window:
        return None
    if t.down_rate > 0 or t.peers_sending > 0:
        return None  # still receiving data, whatever the tracker says
    if tracker_forgot_torrent(t.error_code, t.error_string):
        return "error"
    if t.percent == 0.0:
        # The tracker announces sources: nothing reaching us is our side's problem (closed
        # port, unreachable peers), not a dead release. Wait longer, but not forever.
        if patience and t.tracker_seeders and now - _aware(t.date_added) < max(window, SOURCES_PATIENCE):
            logger.debug("Torrent '%s' a 0 %% mais %d source(s) annoncee(s) : on patiente",
                         t.name, t.tracker_seeders)
            return None
        return "stalled"
    return None


async def _report_suspension(notifier, config, notice: DailyNotice | None, today: date, body: str) -> None:
    logger.warning("Purge suspendue : %s", body)
    if notifier is None or (notice is not None and not notice.allow(today)):
        return
    try:
        await notifier.notify_message(config.notifications, "Purge suspendue", body)
    except Exception as exc:
        logger.warning("Notification for suspended purge failed: %s", exc)


async def handle_stalled_torrents(
    transmission,
    library=None,
    series_library=None,
    blacklist=None,
    notifier=None,
    config=None,
    now: datetime | None = None,
    history=None,
    grabs=None,
    notice: DailyNotice | None = None,
    breaker: PurgeBreaker | None = None,
) -> list[str]:
    """Purge the surveillance's own dead torrents, blacklist them, and reset library status.

    Purging deletes data, so it only happens when the surveillance is on, for torrents the
    grab registry records as chosen by the surveillance (never one added by hand), dead for
    sure (0 % without peers past the grace period, or forgotten by the tracker), and when
    few of them die at once. A 0 % torrent whose tracker announces sources gets
    ``max(stalled_hours, 24 h)`` instead: the problem is then on our side. After a mass
    die-off, ``breaker`` keeps the purge off until a cycle finds no suspect (patience ignored).

    The purged grab is also removed from the monitor history: otherwise it would still
    count as "downloading" during the ``regrab_hours`` cooldown and delay the next try.
    """
    if transmission is None or config is None or not config.monitor.enabled or grabs is None:
        return []
    try:
        torrents = await transmission.list_torrents()
    except Exception as exc:
        logger.warning("Stalled check: listing torrents failed: %s", exc)
        return []

    window = timedelta(hours=config.monitor.stalled_hours)
    current_time = now or datetime.now(UTC)
    ours = [t for t in torrents if _sent_by_surveillance(grabs, t)]
    # Suspects ignore the patience granted to torrents with announced sources: the breaker
    # decides on them, so an outage cannot slip through 24 h later, three at a time.
    suspects = [t for t in ours if _purge_reason(t, current_time, window, patience=False)]
    candidates = [(t, reason) for t in ours if (reason := _purge_reason(t, current_time, window))]
    if breaker is not None and not suspects:
        breaker.tripped = False  # nothing left of the outage: the purge is armed again
    if len(suspects) > MAX_PURGES_PER_CYCLE:
        if breaker is not None:
            breaker.tripped = True
        body = (f"{len(suspects)} torrents semblent bloques en meme temps (panne reseau ou VPN ?). "
                "Aucun n'a ete supprime.")
        await _report_suspension(notifier, config, notice, current_time.date(), body)
        return []
    if candidates and breaker is not None and breaker.tripped:
        body = (f"{len(candidates)} torrent(s) encore bloque(s) depuis la panne. La purge reprendra quand plus "
                "aucun ne le sera ; supprime-les a la main s'ils sont morts.")
        await _report_suspension(notifier, config, notice, current_time.date(), body)
        return []

    handled: list[str] = []
    for t, reason in candidates:
        logger.info("Purging %s torrent '%s' (id=%s)", reason, t.name, t.id)

        # 1. Remove from Transmission: if it stays there, nothing else changes (no second copy)
        try:
            await transmission.remove(t.id, delete_data=True)
        except Exception as exc:
            logger.warning("Failed to remove stalled torrent %s: %s", t.id, exc)
            continue

        record = grabs.get(t.info_hash)

        # 2. Blacklist, under the tracker title too: a tracker without infohash is checked by
        # its own title, which usually differs from the Transmission name.
        if blacklist is not None:
            blacklist.add(t.info_hash or None, t.name, reason=f"torrent_{reason}")
            if record is not None and record.title and record.title.strip().lower() != t.name.strip().lower():
                blacklist.add(None, record.title, reason=f"torrent_{reason}")

        # 3-4. Hunt the work again at once: the registry target says which one it was (the
        # tracker title and the Transmission name usually differ); titles are the fallback.
        _unmark_purged(t, record, library, series_library, history, now)

        # 5. Forget the grab in the history (no cooldown for a dead download)
        if history is not None and hasattr(history, "remove_where"):
            history.remove_where(lambda r, t=t: r.kind == "grabbed" and _same_release(r, t))

        # 6. Forget it in the registry
        grabs.forget(t.info_hash)

        # 7. Notify if configured
        if notifier is not None:
            record = MonitorRecord(
                search="Torrent purge",
                title=t.name,
                source="Transmission",
                download_url="",
                kind="failed",
                at=current_time,
            )
            try:
                await notifier.notify(config.notifications, record)
            except Exception as exc:
                logger.warning("Notification for purged torrent failed: %s", exc)

        handled.append(t.name)

    return handled


def _target(record) -> tuple[str, int] | None:
    """``("movie", 42)`` from a registry target ``movie:42`` (None when absent or malformed)."""
    kind, _, ident = (getattr(record, "target", "") or "").partition(":")
    if kind in ("movie", "tv") and ident.isdigit():
        return kind, int(ident)
    return None


def _unmark_purged(t, record, library, series_library, history=None, now: datetime | None = None) -> None:
    """Put the purged torrent's movie or episodes back to "wanted".

    A movie with an earlier grab still in the history (a VOSTFR replaced by a French release)
    goes back to that copy instead: it is still on disk, and "wanted" would send another one.
    """
    target = _target(record)
    if target and target[0] == "movie" and library is not None:
        movie = library.get(target[1])
        # Only when this torrent still owns the movie: an upgrade, a PROPER or a manual
        # download may have replaced it meanwhile.
        if movie is not None and movie.status == "grabbed" and _same_title(movie.grabbed_title, record.title):
            earlier = _earlier_movie_grab(history, movie, record.title, now or datetime.now(UTC))
            if earlier is not None:
                library.mark_grabbed(target[1], earlier.title, earlier.at)
            else:
                library.unmark_grabbed(target[1])
        return
    if target and target[0] == "tv" and series_library is not None:
        series = series_library.get(target[1])
        if series is not None:
            _unmark_series_episodes(series_library, series, t.name, record.title)
        return
    if library is not None:
        for m in library.list():
            if m.status == "grabbed" and m.grabbed_title and m.grabbed_title.strip().lower() == t.name.strip().lower():
                library.unmark_grabbed(m.tmdb_id)
                break
    if series_library is not None:
        from torsearch.parser.release import parse_release
        from torsearch.search.matcher import match_media_title

        rel = parse_release(t.name)
        for s in series_library.list():
            if match_media_title(rel, target_title=s.title, target_original_title=s.original_title,
                                 target_year=s.year, is_series=True):
                _unmark_series_episodes(series_library, s, t.name)


def _earlier_movie_grab(history, movie, purged_title: str, now: datetime) -> MonitorRecord | None:
    """The VOSTFR copy a purged French replacement of ``movie`` was meant to supersede, if any."""
    if history is None or not hasattr(history, "records"):
        return None
    search = f"{movie.title} ({movie.year})"
    others = [r for r in history.records()
              if r.kind == "grabbed" and r.search == search and not _same_title(r.title, purged_title)]
    latest = max(others, key=lambda r: r.at if r.at.tzinfo else r.at.replace(tzinfo=UTC), default=None)
    if latest is None:
        return None
    at = latest.at if latest.at.tzinfo else latest.at.replace(tzinfo=UTC)
    # Only the copy a French replacement was meant to supersede: an older failed grab is not "there".
    return latest if wants_better_language(latest.title, at, now) else None


def _same_title(a: str | None, b: str | None) -> bool:
    return a is not None and b is not None and a.strip().lower() == b.strip().lower() != ""


def _unmark_series_episodes(series_library, series, *names: str) -> None:
    """Unmark the episodes any of ``names`` covers (Transmission name, tracker title)."""
    parsed_keys: set[str] = set()
    for name in names:
        parsed_keys |= set(parse_episodes(name))
    seasons = {k for k in parsed_keys if len(k) == 3}  # season pack tags ("S01")
    keys = [k for k in series.grabbed if k in parsed_keys or k[:3] in seasons]
    if keys:
        series_library.unmark_grabbed(series.tmdb_id, keys)


def _same_release(record: MonitorRecord, torrent) -> bool:
    """Whether a history record is the grab of ``torrent`` (tracker title and torrent name differ)."""
    from torsearch.parser.release import parse_release
    from torsearch.search.matcher import normalize_title

    if record.infohash and torrent.info_hash:
        return record.infohash.lower() == torrent.info_hash.lower()
    if record.title.strip().lower() == torrent.name.strip().lower():
        return True
    rec, tor = parse_release(record.title), parse_release(torrent.name)
    if not rec.clean_title or normalize_title(rec.clean_title) != normalize_title(tor.clean_title):
        return False
    if rec.episodes or tor.episodes:
        return rec.episodes == tor.episodes
    return rec.year == tor.year
