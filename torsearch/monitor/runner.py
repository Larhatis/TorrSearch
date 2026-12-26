from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any

from torsearch.library.episodes import (
    build_movie_download_dir,
    build_tv_download_dir,
    covered_episodes,
    missing_from,
    parse_episodes,
)
from torsearch.library.series_folder import FolderChoice, choose_series_folder, find_release_folder, remember_folder
from torsearch.models import Category, SearchResult, as_utc
from torsearch.monitor.diskspace import DiskBudget, format_bytes, low_folders
from torsearch.monitor.grabs import AUTO, added_hash
from torsearch.monitor.history import MonitorRecord
from torsearch.monitor.retire import retire_replaced_copies
from torsearch.monitor.schedule import (
    SAVED_SEARCH_INTERVAL,
    SearchSchedule,
    movie_interval,
    movie_signature,
    saved_signature,
    series_interval,
    series_signature,
)
from torsearch.monitor.stalled import DailyNotice, PurgeBreaker, handle_stalled_torrents
from torsearch.monitor.verdicts import SearchVerdicts
from torsearch.notifications.notifier import Notifier
from torsearch.parser.release import parse_release
from torsearch.redact import redact
from torsearch.search.decision import (
    ReleaseRules,
    evaluate_release,
    explain_rejections,
    is_better_language,
    replacement_reason,
    select_best_movie_release,
    select_series_releases,
    select_series_replacements,
    wants_better_language,
)
from torsearch.search.filters import ResultFilters, apply, detect_quality
from torsearch.search.matcher import match_media_title, matches_query, normalize_title
from torsearch.search.service import search_all, title_queries

logger = logging.getLogger(__name__)

# How often finished downloads are looked for, to scan Jellyfin (one light Transmission call).
COMPLETION_CHECK_SECONDS = 60


def grab_key(result: SearchResult) -> str:
    k = result.infohash or result.download_url
    return k.lower() if k else ""


@dataclass
class _Sender:
    """The one way the surveillance sends a release: movies, series and saved searches alike."""

    config: Any
    transmission: Any
    history: Any
    notifier: Any
    grabs: Any
    budget: DiskBudget
    created: list[MonitorRecord] = field(default_factory=list)

    async def send(self, pick: SearchResult, download_dir: str | None, *, search: str, target: str,
                   verdicts: SearchVerdicts | None = None) -> MonitorRecord | None:
        """Add ``pick`` to Transmission and record it; ``None`` when it was not sent.

        ``verdicts`` keeps the postponement when the disk is full. The caller marks its work,
        then calls ``announce``: nothing may wait on a notification before that.
        """
        # Room for the release and the profile's margin on the disk of ``download_dir``.
        if not await self.budget.has_room(download_dir, pick.size):
            logger.warning("Espace disque insuffisant pour %s (%s) : envoi reporte", pick.title,
                           download_dir or "dossier par defaut")
            if verdicts is not None:
                verdicts.block(target, "disk", datetime.now(UTC))
            return None
        try:
            added = await self.transmission.add(pick.download_url, download_dir=download_dir)
        except Exception as exc:
            logger.warning("Envoi echoue pour %s (%s) : %s", search, pick.title, exc)
            return None
        self.budget.reserve(download_dir, pick.size)
        if self.grabs is not None:  # only recorded grabs may ever be purged automatically
            self.grabs.record(added_hash(added) or (pick.infohash or ""), pick.title, AUTO, target)
        return self.record(pick, search, "grabbed")

    def record(self, pick: SearchResult, search: str, kind: str) -> MonitorRecord:
        record = MonitorRecord(
            search=search, title=pick.title, source=pick.source, infohash=pick.infohash,
            download_url=pick.download_url, kind=kind, at=datetime.now(UTC),
        )
        self.history.add(record)
        self.created.append(record)
        return record

    async def announce(self, record: MonitorRecord) -> None:
        if self.notifier is None:
            return
        try:
            await self.notifier.notify(self.config.notifications, record)
        except Exception as exc:
            logger.warning("Notification for '%s' failed: %s", record.search, exc)


def _once(fetch: Callable[[], Awaitable[Any]]) -> Callable[[], Awaitable[Any]]:
    """``fetch`` run at the first call only, its answer (``None`` included) kept for the next ones."""
    answer: list[Any] = []

    async def cached() -> Any:
        if not answer:
            answer.append(await fetch())
        return answer[0]

    return cached


def _targeted_due(schedule: SearchSchedule | None, key: str, interval: timedelta, now: datetime,
                  feed: list[SearchResult] | None, force: bool, signature: str = "") -> bool:
    """Whether an item needs a targeted tracker search this cycle.

    Without a schedule, or when the RSS feed brought nothing (trackers without RSS
    support), every item is searched each cycle as before.
    """
    if force or schedule is None or not feed:
        return True
    return schedule.is_due(key, interval, now, signature)


def _mark_searched(schedule: SearchSchedule | None, key: str, now: datetime,
                   signature: str, search_service) -> None:
    # A search that reached no tracker (all paused after HTTP 429) does not count.
    if schedule is not None and search_service.available():
        schedule.mark(key, now, signature)


def rss_less_trackers(search_service, feed: list[SearchResult] | None) -> frozenset[str]:
    """Active trackers absent from a non-empty RSS feed: they keep a per-cycle targeted search."""
    if not feed:
        return frozenset()
    sources = {r.source for r in feed}
    return frozenset(
        ix.name for ix in search_service.indexers if ix.enabled and ix.name not in sources
    )


def select_new(results, filters, seen):
    seen_lower = {k.lower() for k in seen}
    for result in apply(results, filters):
        if grab_key(result) not in seen_lower:
            return result
    return None


def select_new_tv(results, filters, seen_keys: set[str], seen_episodes: set[str]) -> list[SearchResult]:
    """Pick at most one release per episode, skipping already grabbed episodes."""
    picks: list[SearchResult] = []
    current_eps = set(seen_episodes)
    seen_lower = {k.lower() for k in seen_keys}
    fallback_non_episodic: SearchResult | None = None

    for result in apply(results, filters):
        if grab_key(result) in seen_lower:
            continue
        rel_eps = parse_episodes(result.title)
        if rel_eps:
            if not missing_from(rel_eps, current_eps):
                continue
            picks.append(result)
            current_eps |= rel_eps
        else:
            if fallback_non_episodic is None:
                fallback_non_episodic = result

    if not picks and fallback_non_episodic is not None:
        picks.append(fallback_non_episodic)
    return picks


def _transmission_series_episodes(torrents, title: str, original_title: str | None = None,
                                  year: str | None = None,
                                  better_than: str | None = None) -> set[str]:
    """Episodes of a series among Transmission's torrents (downloading or completed).

    ``better_than``: only torrents in a better language than this release (VF hunt).
    """
    eps: set[str] = set()
    clean_title = parse_release(title).clean_title or title
    clean_orig = (parse_release(original_title).clean_title or original_title) if original_title else None
    for t in torrents:
        t_eps = parse_episodes(t.name)
        if not t_eps:
            continue
        rel = parse_release(t.name)
        if better_than is not None and not is_better_language(rel, parse_release(better_than)):
            continue
        if match_media_title(rel, target_title=clean_title, target_original_title=clean_orig, target_year=year,
                             is_series=True):
            eps |= t_eps
    return eps


async def run_jellyfin_refresh(transmission, jellyfin, completed_seen: set[int]) -> set[int]:
    """Refresh Jellyfin once when a torrent has newly finished. Returns finished ids."""
    if jellyfin is None or not getattr(jellyfin, "enabled", False):
        return completed_seen
    try:
        torrents = await transmission.list_torrents()
    except Exception as exc:
        logger.warning("Jellyfin refresh: listing torrents failed: %s", exc)
        return completed_seen
    done = {t.id for t in torrents if t.percent >= 100.0}
    if done - completed_seen:
        try:
            await jellyfin.refresh()
        except Exception as exc:
            logger.warning("Jellyfin refresh failed: %s", exc)
    return done


async def run_cycle(
    config, search_service, transmission, history, notifier=None, series_library=None,
    feed: list[SearchResult] | None = None, schedule: SearchSchedule | None = None, force: bool = False,
    fallback: frozenset[str] = frozenset(), grabs=None, budget: DiskBudget | None = None,
    jellyfin=None,
) -> list[MonitorRecord]:
    if not config.monitor.enabled:
        return []
    sender = _Sender(config, transmission, history, notifier, grabs, budget or DiskBudget(transmission, config))
    now = datetime.now(UTC)
    for saved in config.saved_searches:
        if not saved.enabled:
            continue
        key, sig = f"saved:{saved.name}", saved_signature(saved)
        if _targeted_due(schedule, key, SAVED_SEARCH_INTERVAL, now, feed, force, sig):
            logger.info("Recherche ciblee : %s", saved.name)
            try:
                results = await search_service.search(saved.query, saved.category)
            except Exception as exc:
                logger.warning("Monitor search '%s' failed: %s", saved.name, exc)
                continue
            _mark_searched(schedule, key, now, sig, search_service)
        else:
            # Tracker categories are unreliable (custom ids): the query words decide.
            results = [r for r in feed or [] if matches_query(r.title, saved.query)]
            if fallback:
                results += await search_all(search_service, [saved.query], saved.category, only=fallback)
            if not results:
                continue
        filters = ResultFilters(
            min_seeders=saved.min_seeders, min_size=saved.min_size, max_size=saved.max_size,
            qualities=saved.qualities, exclude=saved.exclude, sort="seeders", direction="desc",
        )
        seen_keys = history.seen_keys(saved.name)
        is_tv_search = saved.category == Category.TV or any(parse_episodes(r.title) for r in results)
        matching_series = None
        torrents = None
        if is_tv_search:
            seen_eps = history.seen_episodes(saved.name)
            clean_sname = parse_release(saved.name).clean_title or saved.name
            norm_sname = normalize_title(clean_sname)

            # 1. Sync with series library if available
            if series_library is not None:
                for s in series_library.list():
                    s_clean = normalize_title(s.title)
                    s_orig = normalize_title(s.original_title) if s.original_title else None
                    if norm_sname in (s_clean, s_orig):
                        matching_series = s
                        seen_eps |= set(s.grabbed) | set(s.skipped)
                        # The series' own cycle weighs such packs; here, none may bring back what was left out.
                        results = [r for r in results if not _mostly_skipped(r.title, set(s.skipped), set(), set())]
                        break

            # 2. Check Transmission for active or completed torrents of this show
            torrents = await _list_torrents_or_none(transmission)
            if torrents is None:
                # Unknown is not "nothing downloading": an episode in progress would be sent again.
                logger.warning("Transmission injoignable : recherche %s reportee au prochain cycle", saved.name)
                continue
            seen_eps |= _transmission_series_episodes(torrents, clean_sname)
            seen_keys |= {t.info_hash.lower() for t in torrents if t.info_hash}

            picks = select_new_tv(results, filters, seen_keys, seen_eps)
        else:
            p = select_new(results, filters, seen_keys)
            picks = [p] if p is not None else []

        if not picks:
            continue

        for pick in picks:
            if saved.mode == "auto":
                rel = parse_release(pick.title)
                is_tv = saved.category == Category.TV or (saved.category == Category.ALL and bool(rel.episodes))
                folder_choice = None
                if is_tv and rel.clean_title:
                    base_tv_dir = config.paths.for_category(Category.TV)
                    if matching_series is not None:
                        # A followed show: same folder as its own cycle (TMDB id, remembered folder).
                        folder_choice = await choose_series_folder(matching_series, base_tv_dir, jellyfin,
                                                                   transmission)
                        existing = folder_choice.path if folder_choice else None
                    else:
                        # Join the folder Jellyfin (or Transmission) already has for the show.
                        existing = await find_release_folder(rel, base_tv_dir, jellyfin, transmission,
                                                             torrents=torrents)
                    download_dir = build_tv_download_dir(
                        base_dir=base_tv_dir,
                        series_title=rel.clean_title or saved.name,
                        episodes=rel.episodes,
                        release_title=pick.title,
                        series_dir=existing,
                    )
                else:
                    download_dir = config.paths.for_category(saved.category)
                record = await sender.send(pick, download_dir, search=saved.name, target=f"saved:{saved.name}")
                if record is None:
                    continue
                if matching_series is not None:
                    remember_folder(series_library, matching_series, folder_choice)
                if is_tv and matching_series is not None and series_library is not None:
                    rel_eps = parse_episodes(pick.title)
                    if rel_eps:
                        series_library.mark_grabbed(matching_series.tmdb_id, sorted(rel_eps))
            else:
                record = sender.record(pick, saved.name, "found")
            await sender.announce(record)
    return sender.created


async def _list_torrents_or_none(transmission) -> list | None:
    """Transmission's torrents: ``[]`` without a client, ``None`` when it cannot answer."""
    if transmission is None:
        return []
    try:
        return list(await transmission.list_torrents())
    except Exception as exc:
        logger.warning("Transmission list failed: %s", exc)
        return None


async def _jellyfin_owned(jellyfin) -> dict[str, str] | None:
    """Jellyfin ownership map: ``{}`` without Jellyfin, ``None`` when it cannot answer.

    ``None`` means unknown, never "nothing owned": read as empty, a Jellyfin restart made
    every show look missing and a second copy of an owned season was sent.
    """
    if jellyfin is None or not getattr(jellyfin, "enabled", False):
        return {}
    return await jellyfin.owned_or_none()


async def _jellyfin_series_items(jellyfin, tmdb_id: int) -> list[str] | None:
    """Every Jellyfin item of a series: spread over two folders, it is two items there and the
    ownership map only keeps one. ``None`` when Jellyfin cannot answer."""
    items = await jellyfin.items_or_none()
    if items is None:
        return None
    return [i.id for i in items if i.media_type == "tv" and i.tmdb_id == str(tmdb_id)]


def _movie_needs_grab(movie, jellyfin, owned_map, now, window) -> bool:
    """Whether a movie should be (re)hunted this cycle.

    Never grabbed -> yes. Grabbed: with Jellyfin as truth, an absent movie past the
    cooldown window means the download failed -> re-hunt; present or still in cooldown ->
    skip. Without Jellyfin we keep ``grabbed`` permanent (no truth source), and while
    Jellyfin cannot answer (``owned_map`` is ``None``) we wait for the next cycle.
    """
    if movie.status != "grabbed":
        return True
    if jellyfin is None or not getattr(jellyfin, "enabled", False) or owned_map is None:
        return False
    if f"movie:{movie.tmdb_id}" in owned_map:
        return False
    if movie.grabbed_at is not None:
        at = as_utc(movie.grabbed_at)
        if now - at <= window:
            return False
    return True


async def _grab_movie(sender: _Sender, movie, pick: SearchResult, library,
                      verdicts: SearchVerdicts | None = None) -> bool:
    download_dir = build_movie_download_dir(
        sender.config.paths.for_category(Category.MOVIES), movie.title, movie.year, movie.tmdb_id,
    )
    record = await sender.send(pick, download_dir, search=f"{movie.title} ({movie.year})",
                               target=f"movie:{movie.tmdb_id}", verdicts=verdicts)
    if record is None:
        return False
    library.mark_grabbed(movie.tmdb_id, pick.title, record.at)
    await sender.announce(record)
    return True


def _torrent_matches_movie(name: str, movie) -> bool:
    if parse_episodes(name):
        return False
    return match_media_title(
        parse_release(name), target_title=movie.title,
        target_original_title=movie.original_title, target_year=movie.year,
    )


def _movie_repack(movie, feed: list[SearchResult], profile, blacklist, now: datetime) -> SearchResult | None:
    """A PROPER/REPACK of the release grabbed for ``movie``, found in the RSS feed."""
    if movie.status != "grabbed" or not movie.grabbed_title or movie.grabbed_at is None:
        return None
    grabbed_at = as_utc(movie.grabbed_at)
    for r in feed:
        if r.title == movie.grabbed_title or parse_episodes(r.title):
            continue
        ev = evaluate_release(
            r, target_title=movie.title, target_original_title=movie.original_title,
            target_year=movie.year, qualities=profile.qualities, min_seeders=profile.min_seeders,
            blacklist=blacklist, max_size=profile.max_movie_size, rules=ReleaseRules.from_profile(profile),
        )
        if not ev.acceptable or ev.parsed is None:
            continue
        reason = replacement_reason(ev.parsed, movie.grabbed_title, grabbed_at, now,
                                    profile.qualities, upgrades=False)
        if reason == "repack":
            return r
    return None


def _french_movie_copy(torrents: list, movie) -> str | None:
    """A live torrent of ``movie`` (its year in the name) in a better language than the grab, if any."""
    grabbed = parse_release(movie.grabbed_title)
    for t in torrents:
        release = parse_release(t.name)
        if (not is_better_language(release, grabbed) or parse_episodes(t.name) or not movie.year
                or str(release.year or "") != str(movie.year)[:4]
                or t.percent <= 0.0 or t.error_code in (2, 3)):
            continue
        if match_media_title(release, target_title=movie.title, target_original_title=movie.original_title,
                             target_year=movie.year):
            return t.name
    return None


async def _grab_movie_in_french(sender: _Sender, movie, results, profile, blacklist, now, library) -> bool:
    """Send the best release in a better language than the movie's grab (old copy kept)."""
    better = [r for r in results if replacement_reason(
        parse_release(r.title), movie.grabbed_title, as_utc(movie.grabbed_at), now,
        profile.qualities, upgrades=False) == "language"]
    best = select_best_movie_release(
        better, target_title=movie.title, target_original_title=movie.original_title,
        target_year=movie.year, qualities=profile.qualities, min_seeders=profile.min_seeders,
        blacklist=blacklist, max_size=profile.max_movie_size, rules=ReleaseRules.from_profile(profile),
    )
    if best is None or best.title == movie.grabbed_title:
        return False
    logger.info("VF trouvee pour %s : %s (l'ancienne copie reste, voir Menage)", movie.title, best.title)
    return await _grab_movie(sender, movie, best, library)


async def run_movie_cycle(config, library, search_service, transmission, history,
                          notifier=None, jellyfin=None, blacklist=None,
                          feed: list[SearchResult] | None = None, schedule: SearchSchedule | None = None,
                          force: bool = False, fallback: frozenset[str] = frozenset(),
                          grabs=None, budget: DiskBudget | None = None,
                          verdicts: SearchVerdicts | None = None) -> list[MonitorRecord]:
    if not config.monitor.enabled or library is None:
        return []
    sender = _Sender(config, transmission, history, notifier, grabs, budget or DiskBudget(transmission, config))
    owned_map = await _jellyfin_owned(jellyfin)
    if owned_map is None:
        logger.warning("Jellyfin injoignable : films deja envoyes non relances a ce cycle")
    now = datetime.now(UTC)
    window = timedelta(hours=config.monitor.regrab_hours)
    list_once = _once(lambda: _list_torrents_or_none(transmission))
    for listed in library.list():
        movie = library.get(listed.tmdb_id)  # a cycle is long: sent or changed by hand since
        if movie is None:
            continue
        profile = config.library.for_quality(movie.quality)
        needs = _movie_needs_grab(movie, jellyfin, owned_map, now, window)
        if needs and movie.status == "grabbed":
            # Absent from Jellyfin is not proof of failure: a big download can outlast the
            # window, or the file may sit outside Jellyfin's libraries. Still in Transmission
            # (downloading or done) => not failed, never re-download it.
            torrents = await list_once()
            if torrents is None:
                needs = False  # cannot tell: wait for the next cycle rather than risk a duplicate
            elif any(_torrent_matches_movie(t.name, movie) for t in torrents):
                logger.info("Film %s : deja dans Transmission, pas de nouvelle recherche", movie.title)
                needs = False
        if not needs and feed:
            repack = _movie_repack(movie, feed, profile, blacklist, now)
            if repack is not None:
                logger.info("Remplacement (PROPER/REPACK) : %s", repack.title)
                await _grab_movie(sender, movie, repack, library)
                continue
        better_language = (not needs and movie.status == "grabbed" and movie.grabbed_title is not None
                           and movie.grabbed_at is not None
                           and wants_better_language(movie.grabbed_title, as_utc(movie.grabbed_at), now))
        if better_language:
            torrents = await list_once()
            french_copy = _french_movie_copy(torrents, movie) if torrents is not None else None
            if torrents is None:
                better_language = False  # unknown is not "no French copy": never download a duplicate
            elif french_copy is not None:
                # Added outside TorrSearch: that copy is the one we have (no more hunting).
                logger.info("Film %s : copie francaise deja dans Transmission (%s)", movie.title, french_copy)
                library.mark_grabbed(movie.tmdb_id, french_copy, as_utc(movie.grabbed_at))
                better_language = False
        upgrade = not needs and movie.status == "grabbed" and (profile.upgrades or better_language)
        if not needs and not upgrade:
            continue

        if needs and movie.status == "grabbed" and movie.grabbed_title and blacklist is not None:
            # Re-hunt after timeout means the previous grab failed; blacklist it.
            blacklist.add(None, movie.grabbed_title, reason="failed_download")

        queries = title_queries(movie.title, movie.original_title, movie.year)

        key, sig = f"movie:{movie.tmdb_id}", movie_signature(movie)
        searched = _targeted_due(schedule, key, movie_interval(movie, now), now, feed, force, sig)
        if searched:
            logger.info("Recherche ciblee : film %s", queries[0])
            all_results = await search_all(search_service, queries, Category.MOVIES)
            _mark_searched(schedule, key, now, sig, search_service)
        else:
            all_results = [r for r in feed or [] if not parse_episodes(r.title)]
            if fallback and (needs or profile.upgrades):  # the French hunt keeps to its daily search
                all_results += await search_all(search_service, queries, Category.MOVIES, only=fallback)

        if needs and library.get(movie.tmdb_id) != movie:
            continue  # sent, or given another quality, by hand during the search
        if needs:
            if verdicts is not None:
                verdicts.unblock(key)  # handled again: an old postponement no longer holds
            criteria = {
                "target_title": movie.title, "target_original_title": movie.original_title,
                "target_year": movie.year, "qualities": profile.qualities, "min_seeders": profile.min_seeders,
                "blacklist": blacklist, "max_size": profile.max_movie_size,
                "rules": ReleaseRules.from_profile(profile),
            }
            pick = select_best_movie_release(all_results, **criteria)
            sent = pick is not None and await _grab_movie(sender, movie, pick, library, verdicts)
            if verdicts is not None and (searched or sent):
                verdicts.record(key, now, len(all_results), explain_rejections(all_results, **criteria),
                                chosen=[pick.title] if pick else [], sent=[pick.title] if pick and sent else [],
                                targeted=searched,
                                trackers_down=searched and not all_results and search_service.all_down())
            if pick is None and searched:
                cap = profile.max_movie_size
                too_big = sum(1 for r in all_results if cap and r.size > cap)
                logger.info("Film %s : %d resultat(s), aucun acceptable%s", queries[0], len(all_results),
                            f" ({too_big} au-dessus de la taille max)" if too_big else "")
        else:
            if better_language and await _grab_movie_in_french(sender, movie, all_results, profile, blacklist,
                                                               now, library):
                continue
            if not profile.upgrades:
                continue
            # Upgrade: strictly better quality
            curr_q = detect_quality(movie.grabbed_title or "")
            best = select_best_movie_release(
                all_results,
                target_title=movie.title,
                target_original_title=movie.original_title,
                target_year=movie.year,
                qualities=profile.qualities,
                min_seeders=profile.min_seeders,
                blacklist=blacklist,
                current_quality=curr_q,
                max_size=profile.max_movie_size,
                rules=ReleaseRules.from_profile(profile),
            )
            if best is not None:
                await _grab_movie(sender, movie, best, library)
    return sender.created


def _record_matches_series(record: MonitorRecord, series) -> bool:
    return record.search == series.title or match_media_title(
        parse_release(record.title), target_title=series.title, target_original_title=series.original_title,
        target_year=series.year, is_series=True,
    )


def _taken_keys(records: list[MonitorRecord]) -> set[str]:
    """Lowercased titles and keys of every grabbed release (never grab one twice)."""
    taken: set[str] = set()
    for r in records:
        if r.kind == "grabbed":
            taken.add(r.title.lower())
            key = (r.infohash or r.download_url or "").lower()
            if key:
                taken.add(key)
    return taken


def _series_previous(series, records: list[MonitorRecord]) -> dict[str, tuple[str, datetime]]:
    """Latest grabbed release per episode of a series: ``{"S01E02": (title, at)}``."""
    previous: dict[str, tuple[str, datetime]] = {}
    for r in records:
        if r.kind != "grabbed" or not _record_matches_series(r, series):
            continue
        at = as_utc(r.at)
        for ep in parse_episodes(r.title):
            if "E" in ep and (ep not in previous or at > previous[ep][1]):
                previous[ep] = (r.title, at)
    return previous


def _history_episodes(series, records, now, window):
    """(recent, historic) grabbed episodes for a series from the monitor history.

    ``recent`` = grabbed within the cooldown window (download likely still running);
    ``historic`` = every episode ever recorded as grabbed for this series.
    """
    recent: set[str] = set()
    historic: set[str] = set()
    for r in records:
        if r.kind != "grabbed" or not _record_matches_series(r, series):
            continue
        keys = parse_episodes(r.title)
        historic |= keys
        at = as_utc(r.at)
        if now - at <= window:
            recent |= keys
    return recent, historic


async def _series_have(
    series, jellyfin, owned_map, records, now, window, torrents=(), moved: dict[str, str] | None = None,
) -> set[str] | None:
    """Episodes considered already on hand, ``None`` when Jellyfin cannot tell.

    With Jellyfin as source of truth: present-on-disk + recently-grabbed (cooldown) +
    legacy grabs (recorded before timestamps existed) + transmission downloads.
    Without Jellyfin we combine series.grabbed, historic and transmission.
    (TorrSearch does not mount the disks: Jellyfin and Transmission are what sees the files.)

    ``moved``: TMDB's own codes of renumbered episodes, for files named that way. Not applied to
    ``series.grabbed``, where a "S01" pack once counted for the seasons TMDB had merged into it.
    """
    def renumbered(keys: set[str]) -> set[str]:
        return {(moved or {}).get(k, k) for k in keys}

    recent, historic = _history_episodes(series, records, now, window)
    tr_eps = _transmission_series_episodes(torrents, series.title, series.original_title, series.year)

    if jellyfin is None or not getattr(jellyfin, "enabled", False):
        return set(series.grabbed) | historic | renumbered(set(series.skipped) | recent | tr_eps)

    present: set[str] = set()
    item_ids = await _jellyfin_series_items(jellyfin, series.tmdb_id)
    if item_ids is None:
        return None
    for item_id in item_ids:
        found = await jellyfin.episodes_or_none(item_id)
        if found is None:
            return None
        present |= found
    legacy = set(series.grabbed) - historic
    return legacy | renumbered(present | recent | tr_eps | set(series.skipped))


def _mostly_skipped(title: str, skipped: set[str], wanted: set[str], aired: set[str]) -> bool:
    """A pack holding more episodes the user left out than wanted ones: "S01-S15" for season 15."""
    keys = set(parse_episodes(title))
    left_out = skipped | {ep for ep in aired if ep.split("E")[0] in skipped}
    # A season left out by its tag alone, whose episodes are not known: counts for one.
    unknown = sum(1 for k in keys & skipped if "E" not in k and not covered_episodes({k}, left_out))
    return len(covered_episodes(keys, left_out)) + unknown > len(covered_episodes(keys, wanted))


async def _series_air_dates(series, tmdb) -> dict[str, str | None]:
    """Aired episodes per TMDB with their air date, or empty when TMDB is unavailable."""
    if tmdb is None or not getattr(tmdb, "enabled", False):
        return {}
    try:
        return dict(await tmdb.air_dates(series.tmdb_id))
    except Exception as exc:
        logger.warning("TMDB episodes for '%s' failed: %s", series.title, exc)
        return {}


async def _moved_episodes(series, tmdb) -> dict[str, str]:
    """TMDB's own code of the episodes counted in another season (``TmdbClient.seasons``)."""
    if tmdb is None or not getattr(tmdb, "enabled", False):
        return {}
    try:
        return await tmdb.moved_episodes(series.tmdb_id)
    except Exception as exc:
        logger.warning("TMDB numbering for '%s' failed: %s", series.title, exc)
        return {}


async def run_series_cycle(config, series_library, search_service, transmission, history,
                           notifier=None, jellyfin=None, tmdb=None, blacklist=None,
                           feed: list[SearchResult] | None = None, schedule: SearchSchedule | None = None,
                           force: bool = False, fallback: frozenset[str] = frozenset(),
                           grabs=None, budget: DiskBudget | None = None,
                           verdicts: SearchVerdicts | None = None) -> list[MonitorRecord]:
    if not config.monitor.enabled or series_library is None:
        return []
    sender = _Sender(config, transmission, history, notifier, grabs, budget or DiskBudget(transmission, config))
    # Fetched once per cycle (not once per series): Jellyfin ownership map + grab log.
    owned_map = await _jellyfin_owned(jellyfin)
    if owned_map is None:
        # Unknown is not "absent": an owned season would be sent a second time.
        logger.warning("Jellyfin injoignable : series reportees au prochain cycle")
        _block_all(verdicts, series_library, "jellyfin")
        return []
    # Listed once per cycle; unknown is not "nothing downloading" either.
    torrents = await _list_torrents_or_none(transmission)
    if torrents is None:
        logger.warning("Transmission injoignable : series reportees au prochain cycle")
        _block_all(verdicts, series_library, "transmission")
        return []
    records = history.records()
    now = datetime.now(UTC)
    window = timedelta(hours=config.monitor.regrab_hours)
    base_tv_dir = config.paths.for_category(Category.TV)
    taken = _taken_keys(records)
    for listed in series_library.list():
        series = series_library.get(listed.tmdb_id)  # a cycle is long: the choice may have changed
        if series is None:
            continue
        profile = config.library.for_quality(series.quality)
        have = await _series_have(
            series, jellyfin, owned_map, records, now, window, torrents=torrents,
            moved=await _moved_episodes(series, tmdb),
        )
        key = f"tv:{series.tmdb_id}"
        if have is None:
            logger.warning("Jellyfin injoignable pour %s : serie reportee au prochain cycle", series.title)
            if verdicts is not None:
                verdicts.block(key, "jellyfin", now)
            continue
        if verdicts is not None:
            verdicts.unblock(key)  # handled again: an old postponement no longer holds
        air_dates = await _series_air_dates(series, tmdb)
        aired = set(air_dates)
        have = have | covered_episodes(have, aired)  # a season key holds all its episodes
        # Targeted mode: we know what aired -> only chase the real gaps.
        remaining = (aired - have) if aired else None
        complete = remaining is not None and not remaining

        queries = title_queries(series.title, series.original_title)

        # Left out by the user (deleted once watched, say): never replaced by a better copy either.
        left_out = set(series.skipped)
        previous = {ep: grab for ep, grab in _series_previous(series, records).items()
                    if missing_from({ep}, left_out)}
        # A French copy already in Transmission (added outside TorrSearch) ends the VF hunt.
        better_eps = {title: _transmission_series_episodes(torrents, series.title, series.original_title,
                                                           series.year, better_than=title)
                      for title in {title for title, at in previous.values() if wants_better_language(title, at, now)}}
        previous = {ep: grab for ep, grab in previous.items() if ep not in better_eps.get(grab[0], ())}
        # Episodes grabbed in VOSTFR or VFQ: keep looking for a better French version.
        in_poor_language = any(wants_better_language(title, at, now) for title, at in previous.values())
        hunting = not complete or in_poor_language
        sig = series_signature(series)
        interval = (series_interval([air_dates.get(ep) for ep in remaining or ()], date.today())
                    if not complete else timedelta(hours=24))
        searched = hunting and _targeted_due(schedule, key, interval, now, feed, force, sig)
        if searched:
            logger.info("Recherche ciblee : serie %s", series.title)
            all_results = await search_all(search_service, queries, Category.TV)
            _mark_searched(schedule, key, now, sig, search_service)
        else:
            # Complete series only watch the feed (PROPER/REPACK, upgrades).
            all_results = [r for r in feed or [] if parse_episodes(r.title)]
            if fallback and not complete:  # the French hunt keeps to its daily search
                all_results += await search_all(search_service, queries, Category.TV, only=fallback)

        current = series_library.get(series.tmdb_id)
        if current is None or (current.quality, current.skipped) != (series.quality, series.skipped):
            continue  # the choice changed during the search: the next cycle applies the new one

        if series.skipped:
            all_results = [r for r in all_results
                           if not _mostly_skipped(r.title, set(series.skipped), remaining or set(), aired)]

        # Looked up only when a release is about to be sent.
        folder = _once(partial(choose_series_folder, series, base_tv_dir, jellyfin, transmission))
        newly: list[str] = []
        if complete:
            if verdicts is not None:
                verdicts.forget(key)  # nothing missing: nothing to explain
        else:
            missing = set(remaining) if remaining is not None else None
            criteria = {
                "target_title": series.title, "target_original_title": series.original_title,
                "target_year": series.year, "missing_episodes": missing,
                "have_episodes": frozenset(have), "qualities": profile.qualities,
                "min_seeders": profile.min_seeders, "blacklist": blacklist,
                "max_episode_size": profile.max_episode_size, "rules": ReleaseRules.from_profile(profile),
            }
            picks = select_series_releases(all_results, **criteria)
            chosen: list[str] = []
            sent: list[str] = []
            for r, covered in picks:
                if remaining is not None and not (covered & remaining):
                    continue
                chosen.append(r.title)
                if not await _grab_series_release(sender, series, r, covered, series_library, await folder(),
                                                  verdicts):
                    continue
                sent.append(r.title)
                if remaining is not None:
                    remaining -= covered
                have |= covered
                newly.extend(covered)
            if verdicts is not None and (searched or sent):
                verdicts.record(key, now, len(all_results),
                                explain_rejections(all_results, is_series=True, **criteria),
                                chosen=chosen, sent=sent, targeted=searched,
                                trackers_down=searched and not all_results and search_service.all_down())

        replacements = select_series_replacements(
            all_results,
            target_title=series.title,
            target_original_title=series.original_title,
            target_year=series.year,
            previous=previous,
            taken=taken,
            now=now,
            qualities=profile.qualities,
            min_seeders=profile.min_seeders,
            blacklist=blacklist,
            upgrades=profile.upgrades,
            max_episode_size=profile.max_episode_size,
            rules=ReleaseRules.from_profile(profile),
        )
        for r, covered in replacements:
            if covered & set(newly):
                continue
            logger.info("Remplacement (VF, PROPER/REPACK ou upgrade) : %s", r.title)
            await _grab_series_release(sender, series, r, covered, series_library, await folder())
        if newly:
            series_library.mark_grabbed(series.tmdb_id, sorted(set(newly)))
    return sender.created


def _block_all(verdicts: SearchVerdicts | None, series_library, reason: str) -> None:
    if verdicts is not None:
        now = datetime.now(UTC)
        for series in series_library.list():
            verdicts.block(f"tv:{series.tmdb_id}", reason, now)


async def _grab_series_release(sender: _Sender, series, r: SearchResult, covered: set[str], series_library,
                               folder: FolderChoice | None, verdicts: SearchVerdicts | None = None) -> bool:
    download_dir = build_tv_download_dir(
        base_dir=sender.config.paths.for_category(Category.TV),
        series_title=series.title,
        episodes=covered,
        release_title=r.title,
        series_dir=folder.path if folder else None,
    )
    record = await sender.send(r, download_dir, search=series.title, target=f"tv:{series.tmdb_id}",
                               verdicts=verdicts)
    if record is None:
        return False
    remember_folder(series_library, series, folder)
    await sender.announce(record)
    return True


async def run_request_availability(requests_store, jellyfin, notifier, config) -> list:
    """Approved requests now present in Jellyfin become "available"; the channels are told."""
    if requests_store is None or jellyfin is None or not getattr(jellyfin, "enabled", False):
        return []
    from torsearch.requests.store import RequestStatus

    approved = [r for r in requests_store.list() if r.status == RequestStatus.APPROVED]
    if not approved:
        return []
    try:
        owned = await jellyfin.owned()
    except Exception as exc:
        logger.warning("Jellyfin owned() for requests failed: %s", exc)
        return []
    done = []
    for r in approved:
        if f"{r.media_type}:{r.tmdb_id}" not in owned:
            continue
        updated = requests_store.mark_available(r.id)
        if updated is None:
            continue
        done.append(updated)
        logger.info("Demande disponible dans Jellyfin : %s (demande de %s)", r.title, r.username)
        if notifier is not None:
            try:
                await notifier.notify_message(
                    config.notifications, "TorrSearch - demandes",
                    f"Disponible : {r.title} (demande de {r.username})",
                )
            except Exception as exc:
                logger.warning("Request notification for '%s' failed: %s", r.title, exc)
    return done


async def fetch_feed(config, search_service, library=None, series_library=None) -> list[SearchResult] | None:
    """Latest releases of every tracker, fetched once per cycle (None = nothing to watch)."""
    if not config.monitor.enabled:
        return None
    watching = (
        any(s.enabled for s in config.saved_searches)
        or (library is not None and bool(library.list()))
        or (series_library is not None and bool(series_library.list()))
    )
    if not watching:
        return None
    try:
        feed = await search_service.recent()
    except Exception as exc:
        logger.warning("RSS feed failed: %s", exc)
        return None
    logger.info("Flux RSS : %d release(s) recente(s) sur les trackers", len(feed))
    return feed


def _outage_age(age: timedelta) -> str:
    hours = int(age.total_seconds() // 3600)
    return f"{hours} h" if hours < 48 else f"{hours // 24} j"


class MonitorRunner:
    def __init__(self, ctx, history, notifier=None, library=None, series_library=None, blacklist=None,
                 schedule: SearchSchedule | None = None, requests_store=None, grabs=None,
                 verdicts: SearchVerdicts | None = None):
        self._ctx = ctx
        self._history = history
        self._notifier = notifier or Notifier()
        self._library = library
        self._series_library = series_library
        self._blacklist = blacklist
        self._schedule = schedule if schedule is not None else SearchSchedule()
        self._requests = requests_store
        self._grabs = grabs
        self._verdicts = verdicts
        self._purge_notice = DailyNotice()  # "purge suspended" told at most once a day
        self._retire_notice = DailyNotice()  # "VOSTFR removal suspended" told at most once a day
        self._purge_breaker = PurgeBreaker()  # stays off from one cycle to the next
        self._disk_notice = DailyNotice()  # "disk nearly full" told at most once a day
        self._tracker_notice = DailyNotice()  # "tracker unreachable" told at most once a day
        self._completed_seen: set[int] = set()
        self._task: asyncio.Task | None = None
        self._completion_task: asyncio.Task | None = None
        self._wake_event = asyncio.Event()
        self._force_next = False
        self._lock = asyncio.Lock()
        self.last_run_at: datetime | None = None
        self.last_run_count: int = 0

    def wake(self) -> None:
        """Wake the monitor loop immediately (e.g. settings changed or manual run)."""
        self._wake_event.set()

    @property
    def busy(self) -> bool:
        """Whether a surveillance cycle is running right now."""
        return self._lock.locked()

    @asynccontextmanager
    async def hold(self) -> AsyncIterator[None]:
        """Keep any cycle from running meanwhile (the current one is waited for)."""
        async with self._lock:
            yield

    def run_soon(self, force: bool = False) -> None:
        """Ask the background loop for a cycle now (after the current one, if any).

        The "Verifier maintenant" button uses it instead of awaiting ``run_once``: a full
        forced cycle can take minutes, and the page must answer at once.
        """
        self._force_next = self._force_next or force
        self.wake()

    async def run_once(self, force: bool = False) -> list[MonitorRecord]:
        """Execute all surveillance checks once and return any newly grabbed records.

        ``force`` runs a targeted tracker search for every item, regardless of the schedule
        (the "Verifier maintenant" button).
        """
        async with self._lock:
            records: list[MonitorRecord] = []
            await handle_stalled_torrents(
                self._ctx.transmission,
                library=self._library,
                series_library=self._series_library,
                blacklist=self._blacklist,
                notifier=self._notifier,
                config=self._ctx.config,
                history=self._history,
                grabs=self._grabs,
                notice=self._purge_notice,
                breaker=self._purge_breaker,
            )
            try:
                await retire_replaced_copies(
                    self._ctx.transmission, self._grabs, self._ctx.config, datetime.now(UTC),
                    library=self._library, series_library=self._series_library,
                    notifier=self._notifier, notice=self._retire_notice,
                )
            except Exception as exc:  # never lose the whole cycle to the clean-up
                logger.warning("Retrait des anciennes VOSTFR echoue : %s", exc)
            feed = await fetch_feed(
                self._ctx.config, self._ctx.search_service, self._library, self._series_library,
            )
            fallback = rss_less_trackers(self._ctx.search_service, feed)
            # One disk budget for the whole cycle: sends of one kind count against the others.
            budget = DiskBudget(self._ctx.transmission, self._ctx.config)
            if fallback:
                logger.info("Trackers sans flux RSS (recherche ciblee a chaque cycle) : %s",
                            ", ".join(sorted(fallback)))
            records.extend(await run_cycle(
                self._ctx.config, self._ctx.search_service, self._ctx.transmission,
                self._history, self._notifier,
                series_library=self._series_library,
                feed=feed, schedule=self._schedule, force=force, fallback=fallback, grabs=self._grabs,
                budget=budget, jellyfin=getattr(self._ctx, "jellyfin", None),
            ))
            records.extend(await run_movie_cycle(
                self._ctx.config, self._library, self._ctx.search_service,
                self._ctx.transmission, self._history, self._notifier,
                jellyfin=getattr(self._ctx, "jellyfin", None),
                blacklist=self._blacklist,
                feed=feed, schedule=self._schedule, force=force, fallback=fallback, grabs=self._grabs,
                budget=budget, verdicts=self._verdicts,
            ))
            records.extend(await run_series_cycle(
                self._ctx.config, self._series_library, self._ctx.search_service,
                self._ctx.transmission, self._history, self._notifier,
                jellyfin=getattr(self._ctx, "jellyfin", None),
                tmdb=getattr(self._ctx, "tmdb", None),
                blacklist=self._blacklist,
                feed=feed, schedule=self._schedule, force=force, fallback=fallback, grabs=self._grabs,
                budget=budget, verdicts=self._verdicts,
            ))
            for record in records:
                logger.info("Envoye a Transmission : %s (%s)", record.title, record.search)
            await run_request_availability(
                self._requests, getattr(self._ctx, "jellyfin", None), self._notifier, self._ctx.config,
            )
            await self._report_low_disks()
            await self._report_tracker_outages()
            self.last_run_at = datetime.now(UTC)
            self.last_run_count = len(records)
            return records

    async def _report_low_disks(self) -> None:
        """Tell the channels, once a day, which download disks are under the profile's margin."""
        config = self._ctx.config
        today = datetime.now(UTC).date()
        if not config.monitor.enabled or not self._disk_notice.due(today):
            return  # no automatic send to hold back, or already told today: no RPC
        try:
            low = await low_folders(self._ctx.transmission, config)
        except Exception as exc:
            logger.debug("Free space check failed: %s", exc)
            return
        if not low or not self._disk_notice.allow(today):
            return
        margin = format_bytes(config.library.min_free_bytes)
        lines = [f"{label} : {format_bytes(free)} libres" for label, _path, free in low]
        body = (" · ".join(lines) + f" (seuil {margin}). Les envois automatiques vers ces disques "
                "sont reportes : libere de la place puis clique sur Verifier maintenant.")
        logger.warning("Disque presque plein : %s", body)
        try:
            await self._notifier.notify_message(config.notifications, "TorrSearch - disque presque plein", body)
        except Exception as exc:
            logger.warning("Low disk notification failed: %s", exc)

    async def _report_tracker_outages(self) -> None:
        """Tell the channels, once a day, which trackers have been failing for a day or more."""
        config = self._ctx.config
        outages = getattr(self._ctx, "tracker_outages", None)
        now = datetime.now(UTC)
        # Without surveillance no cycle queries the trackers: an old failure may be long over.
        if outages is None or not config.monitor.enabled or not self._tracker_notice.due(now.date()):
            return
        down = outages.down([ix.name for ix in config.indexers if ix.enabled], now)
        if not down or not self._tracker_notice.allow(now.date()):
            return
        lines = [f"{name} : injoignable depuis {_outage_age(now - since)} ({redact(error)[:150]})"
                 for name, since, error in down]
        body = (" · ".join(lines) + ". Verifie son adresse et sa cle API dans Reglages > Trackers "
                "(bouton Tester), ou desactive-le.")
        logger.warning("Tracker injoignable : %s", body)
        try:
            await self._notifier.notify_message(config.notifications, "TorrSearch - tracker injoignable", body)
        except Exception as exc:
            logger.warning("Tracker outage notification failed: %s", exc)

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())
        if self._completion_task is None:
            self._completion_task = asyncio.create_task(self._completion_loop())

    async def stop(self) -> None:
        tasks = [t for t in (self._task, self._completion_task) if t is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._task = self._completion_task = None

    async def _completion_loop(self) -> None:
        """Scan Jellyfin soon after a download ends, whatever the surveillance interval.

        The only place that triggers these scans: a cycle doing it too would scan twice.
        """
        while True:
            try:
                self._completed_seen = await run_jellyfin_refresh(
                    self._ctx.transmission, getattr(self._ctx, "jellyfin", None), self._completed_seen,
                )
            except Exception:
                logger.exception("Completion check failed")
            await asyncio.sleep(COMPLETION_CHECK_SECONDS)

    async def _loop(self) -> None:
        while True:
            # Cleared before the cycle: a wake() arriving during it triggers the next one.
            self._wake_event.clear()
            force, self._force_next = self._force_next, False
            try:
                await self.run_once(force=force)
            except Exception:
                logger.exception("Monitor cycle failed")
            interval = max(self._ctx.config.monitor.interval_minutes, 1) * 60
            try:
                await asyncio.wait_for(self._wake_event.wait(), timeout=interval)
            except TimeoutError:
                pass
