from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

import httpx

from torsearch.config import JellyfinConfig
from torsearch.parser.release import parse_release
from torsearch.redact import redact
from torsearch.search.matcher import match_media_title, normalize_title, strip_articles

logger = logging.getLogger(__name__)

# Jellyfin also returns its collections (BoxSet), whatever IncludeItemTypes asks for.
_MEDIA_TYPES = {"Movie": "movie", "Series": "tv"}
# Every listing of works. Without the second one Jellyfin answers with a collection *instead of*
# the movies it holds, which then look missing.
_LISTING = {"Recursive": "true", "CollapseBoxSetItems": "false"}


@dataclass(frozen=True)
class JellyfinItem:
    id: str
    name: str
    media_type: str  # "movie" | "tv"
    year: int | None = None
    tmdb_id: str | None = None
    original_title: str | None = None


@dataclass(frozen=True)
class JellyfinSeries:
    """A series folder of a Jellyfin TV library (one folder = one series for Jellyfin)."""
    tmdb_id: str  # "" when unknown
    name: str
    original_title: str | None
    year: int | None
    path: str
    episodes: int  # 0 when unknown


@dataclass(frozen=True)
class LibraryFile:
    """A movie or an episode present on disk."""
    id: str
    kind: str  # "movie" | "episode"
    name: str  # an episode carries its series' name, year and TMDB id
    paths: tuple[str, ...]  # one per version
    size: int = 0
    year: int | None = None
    tmdb_id: str = ""
    series_id: str = ""
    season: int | None = None
    episode: int | None = None
    episode_end: int | None = None  # a double episode is one file


@dataclass(frozen=True)
class WatchReport:
    """What every Jellyfin account has watched, keyed by account name then item id."""
    files: list[LibraryFile]
    played: dict[str, dict[str, str]] = field(default_factory=dict)  # item id -> last played (ISO, or "")
    started: dict[str, set[str]] = field(default_factory=dict)  # stopped in the middle


def _parse_files(items: list[dict]) -> list[LibraryFile]:
    shows = {it.get("Id"): it for it in items if it.get("Type") == "Series"}
    files: list[LibraryFile] = []
    for it in items:
        kind = {"Movie": "movie", "Episode": "episode"}.get(it.get("Type", ""))
        if kind is None or it.get("LocationType") == "Virtual":
            continue
        sources = it.get("MediaSources") or []
        paths = {p for p in [it.get("Path"), *(s.get("Path") for s in sources)] if p}
        work = shows.get(it.get("SeriesId"), {}) if kind == "episode" else it
        files.append(LibraryFile(
            id=it["Id"], kind=kind, name=(it.get("SeriesName") if kind == "episode" else it.get("Name")) or "?",
            paths=tuple(sorted(paths)), size=sum(int(s.get("Size") or 0) for s in sources),
            year=work.get("ProductionYear"), tmdb_id=str((work.get("ProviderIds") or {}).get("Tmdb") or ""),
            series_id=it.get("SeriesId") or "", season=it.get("ParentIndexNumber"),
            episode=it.get("IndexNumber"), episode_end=it.get("IndexNumberEnd"),
        ))
    return files


def _parse_items(payload: dict) -> list[JellyfinItem]:
    items: list[JellyfinItem] = []
    for item in payload.get("Items", []):
        media_type = _MEDIA_TYPES.get(item.get("Type"))
        if media_type is None:
            continue
        tmdb = (item.get("ProviderIds") or {}).get("Tmdb")
        year = item.get("ProductionYear")
        original = item.get("OriginalTitle")
        items.append(JellyfinItem(
            id=item.get("Id", ""),
            name=item.get("Name", ""),
            media_type=media_type,
            year=int(year) if year else None,
            tmdb_id=str(tmdb) if tmdb else None,
            original_title=str(original) if original else None,
        ))
    return items


class JellyfinClient:
    def __init__(self, config: JellyfinConfig, client: httpx.AsyncClient | None = None, timeout: float = 10.0):
        self._url = config.url.rstrip("/")
        self._api_key = config.api_key
        # Kept open: a page can take ten calls, and a new connection each time costs more than the call.
        self._client = client or httpx.AsyncClient(timeout=timeout)
        self._items_cache: tuple[float, list[JellyfinItem]] | None = None
        self._series_cache: tuple[float, list[JellyfinSeries]] | None = None
        self._user_id: str | None = None  # "" = no user found

    @property
    def enabled(self) -> bool:
        return bool(self._url and self._api_key)

    @property
    def base_url(self) -> str:
        return self._url

    def _auth(self) -> dict[str, str]:
        # Jellyfin 12 dropped the legacy ``api_key`` query parameter: the key goes in the
        # MediaBrowser Authorization header (supported by 10.x too, and kept out of URLs/logs).
        return {"Authorization": f'MediaBrowser Token="{self._api_key}"'}

    async def get_items(self) -> list[JellyfinItem]:
        try:
            return await self._fetch_items()
        except Exception as exc:  # resilience: never raise to the web layer
            logger.warning("Jellyfin get_items() failed: %s", exc)
            return []

    async def items_or_none(self) -> list[JellyfinItem] | None:
        """Like :meth:`get_items`, but ``None`` when Jellyfin cannot answer."""
        try:
            return await self._fetch_items()
        except Exception as exc:
            logger.warning("Jellyfin items unavailable: %s", redact(str(exc)))
            return None

    async def _fetch_items(self) -> list[JellyfinItem]:
        """Movies and series of every library; raises when Jellyfin cannot answer."""
        if not self.enabled:
            return []
        now = time.monotonic()
        if self._items_cache is not None:
            ts, cached_items = self._items_cache
            if now - ts < 30.0:
                return cached_items
        response = await self._client.get(
            f"{self._url}/Items",
            params={
                **_LISTING,
                "IncludeItemTypes": "Movie,Series",
                "Fields": "ProviderIds,ProductionYear,OriginalTitle",
                "Limit": "10000",
            },
            headers=self._auth(),
        )
        response.raise_for_status()
        items = _parse_items(response.json())
        self._items_cache = (now, items)
        return items

    async def _counting_user(self) -> str | None:
        """A Jellyfin user whose view carries episode counts (an admin first); None if unknown."""
        if self._user_id is None:
            try:
                response = await self._client.get(f"{self._url}/Users", headers=self._auth())
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, list):
                    raise ValueError("unexpected /Users answer")
            except Exception as exc:
                logger.warning("Jellyfin users unavailable, episode counts unknown: %s", redact(str(exc)))
                return None
            # Only a user who sees every library: a show missing from their view would read
            # as "no folder" and a made-up folder would be remembered (a duplicate for good).
            users = [u for u in data if isinstance(u, dict) and u.get("Id")
                     and (u.get("Policy") or {}).get("EnableAllFolders", True)
                     and not (u.get("Policy") or {}).get("IsDisabled", False)]
            users.sort(key=lambda u: not (u.get("Policy") or {}).get("IsAdministrator", False))
            self._user_id = str(users[0]["Id"]) if users else ""
            if not users:
                logger.warning("No Jellyfin user sees every library: episode counts unknown")
        return self._user_id or None

    async def series_list(self) -> list[JellyfinSeries] | None:
        """Every series folder with its name, year and episode count; None if unreachable.

        A request of its own (not ``get_items``, used on every search): episode counts cost
        Jellyfin a count per folder. "No folder" ([]) and "Jellyfin did not answer" (None)
        must stay apart: callers remember a new folder only on a real answer.
        Counts come from the view of a user who sees every library; without one, ``/Items``
        is used and every count is 0.
        """
        if not self.enabled:
            return None
        now = time.monotonic()
        if self._series_cache is None or now - self._series_cache[0] >= 30.0:
            try:
                # Jellyfin fills RecursiveItemCount only in a user's view: without one every
                # folder counts 0 and the fuller copy of a duplicated show cannot be told.
                user_id = await self._counting_user()
                response = await self._client.get(
                    f"{self._url}/Users/{user_id}/Items" if user_id else f"{self._url}/Items",
                    params={**_LISTING, "IncludeItemTypes": "Series", "Limit": "10000",
                            "Fields": "ProviderIds,Path,RecursiveItemCount,OriginalTitle,ProductionYear"},
                    headers=self._auth(),
                )
                response.raise_for_status()
                rows = [
                    JellyfinSeries(
                        tmdb_id=str((it.get("ProviderIds") or {}).get("Tmdb") or ""),
                        name=str(it.get("Name") or ""),
                        original_title=it.get("OriginalTitle") or None,
                        year=it.get("ProductionYear") if isinstance(it.get("ProductionYear"), int) else None,
                        path=it.get("Path") or "",
                        episodes=int(it.get("RecursiveItemCount") or 0),
                    )
                    for it in response.json().get("Items", []) if it.get("Type", "Series") == "Series"
                ]
                self._series_cache = (now, rows)
            except Exception as exc:
                logger.warning("Jellyfin series_list() failed: %s", redact(str(exc)))
                self._user_id = None  # deleted or recreated user: read /Users again next time
                return None
        return list(self._series_cache[1])

    async def series_paths(self, tmdb_id: int) -> list[tuple[str, int]] | None:
        """Folders of the series with this TMDB id and their episode count; None if unreachable."""
        shows = await self.series_list()
        if shows is None:
            return None
        wanted = str(tmdb_id)
        return [(s.path, s.episodes) for s in shows if s.tmdb_id == wanted and s.path]

    async def search_items(self, term: str, limit: int = 50) -> list[JellyfinItem]:
        """Search Jellyfin server directly with searchTerm across the entire library."""
        if not self.enabled or not term.strip():
            return []
        try:
            response = await self._client.get(
                f"{self._url}/Items",
                params={
                    **_LISTING,
                    "IncludeItemTypes": "Movie,Series",
                    "searchTerm": term.strip(),
                    "Fields": "ProviderIds,ProductionYear,OriginalTitle",
                    "Limit": str(limit),
                },
                headers=self._auth(),
            )
            response.raise_for_status()
            return _parse_items(response.json())
        except Exception as exc:  # resilience: never raise
            logger.warning("Jellyfin search_items(%s) failed: %s", term, exc)
            return []

    async def owned(self) -> dict[str, str]:
        items = await self.get_items()
        return {f"{item.media_type}:{item.tmdb_id}": item.id for item in items if item.tmdb_id}

    async def owned_or_none(self) -> dict[str, str] | None:
        """Like :meth:`owned`, but ``None`` when Jellyfin cannot answer (unknown, not empty).

        Automatic downloads must tell the two apart: an empty map would read every show
        as missing and send a second copy of it.
        """
        try:
            items = await self._fetch_items()
        except Exception as exc:
            logger.warning("Jellyfin owned() failed: %s", exc)
            return None
        return {f"{item.media_type}:{item.tmdb_id}": item.id for item in items if item.tmdb_id}

    async def find_matches(self, query: str, limit: int = 6) -> list[JellyfinItem]:
        if not self.enabled or not query.strip():
            return []

        parsed = parse_release(query)
        target = parsed.clean_title if parsed.clean_title else query.strip()
        target_norm = normalize_title(target)
        if not target_norm:
            return []

        # 1. Search server-side directly with searchTerm (bypasses any 100-item pagination limit)
        server_items = await self.search_items(target, limit=50)
        # 2. Also retrieve items from local cache/library
        cached_items = await self.get_items()

        combined: dict[str, JellyfinItem] = {it.id: it for it in cached_items}
        for it in server_items:
            combined[it.id] = it
        items = list(combined.values())
        if not items:
            return []

        _STOP_WORDS = {"the", "le", "la", "les", "un", "une", "des", "of", "du", "de", "and", "et"}
        tokens = [w for w in target_norm.split() if w]
        sig_tokens = [w for w in tokens if w not in _STOP_WORDS] or tokens

        scored_items: list[tuple[int, int, str, JellyfinItem]] = []
        target_no_art = strip_articles(target_norm)

        for item in items:
            item_norm = normalize_title(item.name)
            item_orig_norm = normalize_title(item.original_title) if item.original_title else ""
            if not item_norm and not item_orig_norm:
                continue

            item_no_art = strip_articles(item_norm) if item_norm else ""
            item_orig_no_art = strip_articles(item_orig_norm) if item_orig_norm else ""
            item_words = set(item_norm.split()) | (set(item_orig_norm.split()) if item_orig_norm else set())

            year_matches = False
            if parsed.year is not None and item.year is not None:
                year_matches = abs(parsed.year - item.year) <= 1

            priority = 0

            # Tier 1: Exact title match (on name or original title)
            if item_norm == target_norm or item_orig_norm == target_norm:
                if parsed.year is not None:
                    priority = 100 if year_matches else 85
                else:
                    priority = 95
            elif item_no_art == target_no_art or (bool(item_orig_no_art) and item_orig_no_art == target_no_art):
                if parsed.year is not None:
                    priority = 92 if year_matches else 82
                else:
                    priority = 88
            # Tier 2: match_media_title
            elif match_media_title(
                parsed,
                target_title=item.name,
                target_original_title=item.original_title,
                target_year=item.year,
                is_series=(item.media_type == "tv"),
            ):
                priority = 80
            # Tier 3: Keyword / franchise containment (only if search is at least 3 chars)
            elif len(target_norm) >= 3 and all(t in item_words for t in sig_tokens):
                if parsed.year is not None and year_matches:
                    priority = 70
                else:
                    priority = 50

            if priority > 0:
                item_year = item.year or 0
                scored_items.append((priority, item_year, item.name, item))

        # Sort: highest priority first, then newest year first, then title
        scored_items.sort(key=lambda x: (-x[0], -x[1], x[2]))

        # Deduplicate by item ID preserving order
        seen_ids: set[str] = set()
        results: list[JellyfinItem] = []
        for _, _, _, item in scored_items:
            if item.id not in seen_ids:
                seen_ids.add(item.id)
                results.append(item)
                if len(results) >= limit:
                    break

        return results

    async def find_matching(self, query: str) -> JellyfinItem | None:
        matches = await self.find_matches(query, limit=1)
        return matches[0] if matches else None

    async def refresh(self) -> bool:
        """Trigger a full Jellyfin library scan. Best-effort: never raises."""
        if not self.enabled:
            return False
        try:
            response = await self._client.post(f"{self._url}/Library/Refresh", headers=self._auth())
            response.raise_for_status()
            return True
        except Exception as exc:  # resilience: never raise
            logger.warning("Jellyfin refresh() failed: %s", exc)
            return False

    async def episodes(self, item_id: str) -> set[str]:
        """Episode keys (e.g. ``S01E02``) physically present for a series item."""
        found = await self.episodes_or_none(item_id)
        return found if found is not None else set()

    async def episodes_or_none(self, item_id: str) -> set[str] | None:
        """Like :meth:`episodes`, but ``None`` when Jellyfin cannot answer."""
        if not self.enabled or not item_id:
            return set()
        try:
            response = await self._client.get(f"{self._url}/Shows/{item_id}/Episodes", headers=self._auth())
            response.raise_for_status()
            keys: set[str] = set()
            for item in response.json().get("Items", []):
                season = item.get("ParentIndexNumber")
                episode = item.get("IndexNumber")
                if season is None or episode is None:
                    continue
                # A double episode is one file: IndexNumber to IndexNumberEnd.
                last = max(int(episode), int(item.get("IndexNumberEnd") or 0))
                keys |= {f"S{int(season):02d}E{n:02d}" for n in range(int(episode), last + 1)}
            return keys
        except Exception as exc:  # resilience: never raise
            logger.warning("Jellyfin episodes() failed: %s", exc)
            return None

    async def watched(self) -> WatchReport:
        """Every movie and episode on disk, and what each account saw or stopped in the middle.

        Raises when anything is missing: files get deleted on the strength of this answer.
        """
        reader = await self._counting_user()
        if reader is None:
            raise RuntimeError("no account sees every library")
        response = await self._client.get(f"{self._url}/Users", headers=self._auth())
        response.raise_for_status()
        accounts = [(str(u["Id"]), str(u.get("Name") or "?")) for u in response.json()]
        slots = asyncio.Semaphore(4)  # two calls per account: spare the server

        async def items(user_id: str, kinds: str, **params: str) -> list[dict]:
            async with slots:
                answer = await self._client.get(
                    f"{self._url}/Users/{user_id}/Items",
                    params={**_LISTING, "IncludeItemTypes": kinds, "EnableImages": "false",
                            "Limit": "100000", **params},
                    headers=self._auth(), timeout=60.0,  # the whole library takes several seconds
                )
                answer.raise_for_status()
                return answer.json()["Items"]

        library, *seen = await asyncio.gather(
            items(reader, "Movie,Series,Episode", Fields="Path,MediaSources,ProviderIds"),
            *(items(user_id, "Movie,Episode", Filters=state)
              for user_id, _name in accounts for state in ("IsPlayed", "IsResumable")),
        )
        names = [name for _id, name in accounts]
        return WatchReport(
            files=_parse_files(library),
            played={name: {it["Id"]: (it.get("UserData") or {}).get("LastPlayedDate") or "" for it in rows}
                    for name, rows in zip(names, seen[::2], strict=True)},
            started={name: {it["Id"] for it in rows} for name, rows in zip(names, seen[1::2], strict=True)},
        )

    async def movie_files(self) -> list[LibraryFile] | None:
        """Every movie file with its TMDB id, or ``None`` when Jellyfin cannot answer."""
        if not self.enabled:
            return []
        try:
            response = await self._client.get(
                f"{self._url}/Items",
                params={**_LISTING, "IncludeItemTypes": "Movie", "EnableImages": "false", "EnableUserData": "false",
                        "Fields": "Path,MediaSources,ProviderIds", "Limit": "10000"},
                headers=self._auth(),
            )
            response.raise_for_status()
            return _parse_files(response.json()["Items"])
        except Exception as exc:
            logger.warning("Jellyfin movie files unavailable: %s", redact(str(exc)))
            return None

    async def library_folders(self) -> list[tuple[str, str | None, list[str]]]:
        """Libraries as ``(name, collection type, folder paths seen by Jellyfin)``."""
        response = await self._client.get(f"{self._url}/Library/VirtualFolders", headers=self._auth())
        response.raise_for_status()
        return [
            (f.get("Name") or "?", f.get("CollectionType"), list(f.get("Locations") or []))
            for f in response.json()
        ]

    async def test(self) -> tuple[bool, str]:
        """Connection check for the status panel: never raises, never echoes the key."""
        try:
            response = await self._client.get(f"{self._url}/System/Info", headers=self._auth())
            if response.status_code in (401, 403):
                return False, "Clé API refusée (401/403)."
            response.raise_for_status()
            info = response.json()
            return True, f"{info.get('ServerName', '?')} · Jellyfin {info.get('Version', '?')}"
        except httpx.TimeoutException:
            return False, "Pas de réponse (timeout)."
        except httpx.ConnectError:
            return False, "Serveur injoignable (adresse introuvable ou connexion refusée)."
        except httpx.HTTPStatusError as exc:
            return False, f"Erreur HTTP {exc.response.status_code}."
        except httpx.HTTPError as exc:
            return False, f"Erreur réseau : {redact(str(exc))}."
        except ValueError:
            return False, "Réponse inattendue (pas un serveur Jellyfin ?)."
