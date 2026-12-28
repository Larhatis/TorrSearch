import asyncio
import logging
import re
import time
from datetime import date

import httpx

from torsearch.config import MetadataConfig
from torsearch.models import EpisodeInfo, MediaResult, SeasonInfo
from torsearch.redact import redact

logger = logging.getLogger(__name__)

_SEARCH_URL = "https://api.themoviedb.org/3/search/multi"
_TRENDING_URL = "https://api.themoviedb.org/3/trending/all/week"
_TV_URL = "https://api.themoviedb.org/3/tv"
_CONFIG_URL = "https://api.themoviedb.org/3/configuration"
_API = "https://api.themoviedb.org/3"
_MOVIE_URL = "https://api.themoviedb.org/3/movie"
_DIGITAL, _THEATRICAL_LIMITED, _THEATRICAL = 4, 2, 3


def pick_release_date(payload: dict) -> tuple[str, str] | None:
    """Best release date from a TMDB ``/movie/{id}/release_dates`` payload."""
    by_country: dict[str, list[tuple[int, str]]] = {}
    for country in payload.get("results", []):
        code = country.get("iso_3166_1") or ""
        for rd in country.get("release_dates", []):
            when = (rd.get("release_date") or "")[:10]
            if when and isinstance(rd.get("type"), int):
                by_country.setdefault(code, []).append((rd["type"], when))

    def earliest(types: tuple[int, ...], country: str | None = None) -> str | None:
        dates = [
            when for code, items in by_country.items() if country is None or code == country
            for kind, when in items if kind in types
        ]
        return min(dates) if dates else None

    for types, country, label in (
        ((_DIGITAL,), "FR", "numerique"),
        ((_DIGITAL,), None, "numerique"),
        ((_THEATRICAL, _THEATRICAL_LIMITED), "FR", "cinema"),
        ((_THEATRICAL, _THEATRICAL_LIMITED), None, "cinema"),
    ):
        when = earliest(types, country)
        if when:
            return when, label
    return None


_SEASONS_GROUP = 6  # TMDB episode group type "production": the seasons as they were made
_SEASON_BREAK_DAYS = 60


def _breaks(episodes: list[EpisodeInfo]) -> list[int]:
    """Indexes of the episodes aired long after the one before: where a new season may start."""
    return [
        i for i in range(1, len(episodes))
        if (before := episodes[i - 1].air_date) and (after := episodes[i].air_date)
        and (date.fromisoformat(after) - date.fromisoformat(before)).days >= _SEASON_BREAK_DAYS
    ]


def _season_starts(episodes: list[EpisodeInfo], group: dict) -> list[int]:
    """Where a published group cuts ``episodes`` (indexes), empty unless it fully agrees with them.

    Its parts must follow one another from the first episode, each starting after a break in the
    airing. A break after its last episode is one more season: groups are updated late.
    """
    numbers = [e.episode_number for e in episodes]
    parts = []
    for part in sorted(group.get("groups") or [], key=lambda g: g.get("order") or 0):
        eps = part.get("episodes") or []
        if eps and all(e.get("season_number") == 1 for e in eps):  # specials are listed too
            parts.append(sorted(e.get("episode_number") or 0 for e in eps))
    listed = [n for part in parts for n in part]
    if len(parts) < 2 or listed != numbers[:len(listed)]:
        return []
    starts, position = [], 0
    for part in parts[:-1]:
        position += len(part)
        starts.append(position)
    breaks = _breaks(episodes)
    if not set(starts) <= set(breaks):
        return []
    return starts + [i for i in breaks if i >= len(listed)]


def _split(season: SeasonInfo, starts: list[int]) -> tuple[list[SeasonInfo], dict[str, str]]:
    """``season`` cut at ``starts``, and the new code of each renumbered episode."""
    seasons: list[SeasonInfo] = []
    moved: dict[str, str] = {}
    bounds = [0, *starts, len(season.episodes)]
    for number, (start, end) in enumerate(zip(bounds, bounds[1:], strict=False), 1):
        episodes = []
        for position, ep in enumerate(season.episodes[start:end], 1):
            code = ep.code if number == 1 else f"S{number:02d}E{position:02d}"
            if number > 1:
                moved[ep.code] = code
                ep = ep.model_copy(update={"season_number": number, "episode_number": position, "code": code})
            episodes.append(ep)
        seasons.append(season.model_copy(update={
            "season_number": number, "name": f"Saison {number}", "episode_count": len(episodes),
            "episodes": episodes,
        }))
    return seasons, moved


_MIN_VOTES = 10  # below, an average says nothing
_AD_PLAN = re.compile(r"( Standard| Basic)? with Ads$", re.IGNORECASE)
_YOUTUBE_KEY = re.compile(r"[\w-]{6,20}", re.ASCII)


def _rating(item: dict) -> dict:
    votes = int(item.get("vote_count") or 0)
    return {"votes": votes, "rating": float(item.get("vote_average") or 0) or None if votes >= _MIN_VOTES else None}


def pick_trailer(payload: dict) -> str | None:
    """YouTube address of the best trailer: a trailer rather than a teaser, then French, then official."""
    videos = [v for v in payload.get("results") or []
              if v.get("site") == "YouTube" and v.get("type") in ("Trailer", "Teaser")
              and _YOUTUBE_KEY.fullmatch(v.get("key") or "")]
    if not videos:
        return None
    best = max(videos, key=lambda v: (v["type"] == "Trailer", v.get("iso_639_1") == "fr", bool(v.get("official"))))
    return f"https://www.youtube.com/watch?v={best['key']}"


def pick_platforms(payload: dict) -> list[str]:
    """Services showing it in France at no extra cost, best known first."""
    country = (payload.get("results") or {}).get("FR") or {}
    offers = [o for kind in ("flatrate", "free", "ads") for o in country.get(kind) or [] if o.get("provider_name")]
    offers.sort(key=lambda o: 999 if o.get("display_priority") is None else o["display_priority"])
    # "Netflix Standard with Ads" is Netflix.
    names = list(dict.fromkeys(_AD_PLAN.sub("", o["provider_name"].strip()) for o in offers))
    # "AB1 Amazon Channel" is one more subscription: shown only when there is nothing else.
    return ([n for n in names if not n.endswith(" Channel")] or names)[:6]


def parse_multi(payload: dict, default_type: str | None = None) -> list[MediaResult]:
    out: list[MediaResult] = []
    for item in payload.get("results", []):
        media_type = item.get("media_type") or default_type
        if media_type not in ("movie", "tv"):
            continue
        if item.get("id") is None:
            continue
        title = item.get("title") or item.get("name") or ""
        original_title = item.get("original_title") or item.get("original_name") or None
        date = item.get("release_date") or item.get("first_air_date") or ""
        out.append(
            MediaResult(
                tmdb_id=int(item["id"]),
                media_type=media_type,
                title=title,
                original_title=original_title,
                year=date[:4] if date else None,
                released=date or None,
                overview=item.get("overview") or "",
                poster_path=item.get("poster_path"),
                **_rating(item),
            )
        )
    return out


class TmdbClient:
    def __init__(
        self,
        config: MetadataConfig,
        client: httpx.AsyncClient | None = None,
        timeout: float = 10.0,
        episode_cache_seconds: float = 6 * 3600,
        clock=time.monotonic,
    ):
        self._api_key = config.tmdb_api_key
        # Kept open: a page can take ten calls, and a new connection each time costs more than the call.
        self._client = client or httpx.AsyncClient(timeout=timeout)
        self._episode_cache_seconds = episode_cache_seconds
        self._clock = clock
        self._episode_cache: dict[int, tuple[float, set[str]]] = {}
        self._seasons_cache: dict[int, tuple[float, list[SeasonInfo]]] = {}
        self._moved: dict[int, dict[str, str]] = {}
        self._release_cache: dict[int, tuple[float, tuple[str, str] | None]] = {}
        self._genre_cache: dict[str, list[tuple[int, str]]] = {}

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    async def search(self, query: str) -> list[MediaResult]:
        if not self.enabled or not query.strip():
            return []
        try:
            response = await self._client.get(
                _SEARCH_URL,
                params={
                    "api_key": self._api_key,
                    "query": query,
                    "language": "fr-FR",
                    "include_adult": "false",
                },
            )
            response.raise_for_status()
            return parse_multi(response.json())
        except Exception as exc:  # resilience: never raise to the web layer
            logger.warning("TMDB search failed: %s", exc)
            return []

    async def trending(self, media_type: str = "all", page: int = 1) -> list[MediaResult]:
        if not self.enabled:
            return []
        target = "movie" if media_type == "movie" else ("tv" if media_type in ("tv", "series") else "all")
        url = f"https://api.themoviedb.org/3/trending/{target}/week"
        try:
            response = await self._client.get(
                url, params={"api_key": self._api_key, "language": "fr-FR", "page": str(page)}
            )
            response.raise_for_status()
            default_type = "movie" if target == "movie" else ("tv" if target == "tv" else None)
            return parse_multi(response.json(), default_type=default_type)
        except Exception as exc:  # resilience
            logger.warning("TMDB trending failed: %s", exc)
            return []

    async def _list(self, path: str, default_type: str, **params) -> list[MediaResult]:
        """A TMDB list endpoint (discover, upcoming, recommendations), in French."""
        if not self.enabled:
            return []
        query = {"api_key": self._api_key, "language": "fr-FR", "include_adult": "false"}
        query.update({k: str(v) for k, v in params.items() if v not in (None, "")})
        try:
            response = await self._client.get(f"{_API}{path}", params=query)
            response.raise_for_status()
            return parse_multi(response.json(), default_type=default_type)
        except Exception as exc:  # resilience
            logger.warning("TMDB %s failed: %s", path, exc)
            return []

    async def genres(self, media_type: str) -> list[tuple[int, str]]:
        """``(id, name)`` genres of movies or series (French names), cached for the session."""
        kind = "tv" if media_type == "tv" else "movie"
        if not self.enabled:
            return []
        if kind in self._genre_cache:
            return self._genre_cache[kind]
        try:
            response = await self._client.get(f"{_API}/genre/{kind}/list",
                                        params={"api_key": self._api_key, "language": "fr-FR"})
            response.raise_for_status()
            genres = [(int(g["id"]), str(g["name"])) for g in response.json().get("genres", [])
                      if g.get("id") is not None and g.get("name")]
        except Exception as exc:  # resilience
            logger.warning("TMDB genres failed: %s", exc)
            return []
        if genres:
            self._genre_cache[kind] = genres
        return genres

    async def discover(self, media_type: str, genre_id: int | None = None,
                       year: int | None = None, page: int = 1) -> list[MediaResult]:
        """Popular titles, optionally filtered by genre and year (French region for movies)."""
        if media_type == "tv":
            return await self._list("/discover/tv", "tv", sort_by="popularity.desc",
                                    with_genres=genre_id, first_air_date_year=year, page=page)
        return await self._list("/discover/movie", "movie", sort_by="popularity.desc", region="FR",
                                with_genres=genre_id, primary_release_year=year, page=page)

    async def search_type(self, media_type: str, query: str, page: int = 1) -> list[MediaResult]:
        """Movies or series by title; unlike ``search``, each kind has its own pages."""
        kind = "tv" if media_type == "tv" else "movie"
        return await self._list(f"/search/{kind}", kind, query=query, page=page) if query.strip() else []

    async def upcoming(self, page: int = 1) -> list[MediaResult]:
        """Movies coming soon to French theatres."""
        return await self._list("/movie/upcoming", "movie", region="FR", page=page)

    async def recommendations(self, media_type: str, tmdb_id: int) -> list[MediaResult]:
        kind = "tv" if media_type == "tv" else "movie"
        return await self._list(f"/{kind}/{int(tmdb_id)}/recommendations", kind)

    async def saga_id(self, movie_id: int) -> int | None:
        """TMDB collection of a movie: 0 when it has none, ``None`` when TMDB cannot answer."""
        payload = await self._get_json(f"/movie/{int(movie_id)}")
        if payload is None:
            return None
        return int((payload.get("belongs_to_collection") or {}).get("id") or 0)

    async def saga(self, saga_id: int) -> tuple[str, list[MediaResult]] | None:
        """Name and released movies (oldest first) of a collection; ``None`` when unavailable."""
        payload = await self._get_json(f"/collection/{int(saga_id)}")
        if payload is None:
            return None
        today = date.today().isoformat()
        parts = sorted((p for p in payload.get("parts", []) if p.get("release_date") and p["release_date"] <= today),
                       key=lambda p: p["release_date"])
        return payload.get("name") or "Saga", parse_multi({"results": parts}, default_type="movie")

    async def _get_json(self, path: str) -> dict | None:
        """A TMDB object in French; ``{}`` when it no longer exists, ``None`` on failure."""
        if not self.enabled:
            return None
        try:
            response = await self._client.get(f"{_API}{path}", params={"api_key": self._api_key, "language": "fr-FR"})
            if response.status_code == 404:
                return {}
            response.raise_for_status()
            return response.json()
        except Exception as exc:  # resilience
            logger.warning("TMDB %s failed: %s", path, redact(str(exc)))
            return None

    async def get_details(self, media_type: str, tmdb_id: int) -> MediaResult | None:
        if not self.enabled:
            return None
        target = "movie" if media_type == "movie" else "tv"
        url = f"https://api.themoviedb.org/3/{target}/{tmdb_id}"
        try:
            response = await self._client.get(
                url, params={"api_key": self._api_key, "language": "fr-FR",
                             "append_to_response": "videos,watch/providers",
                             "include_video_language": "fr,en,null"}
            )
            response.raise_for_status()
            item = response.json()
            title = item.get("title") or item.get("name") or ""
            original_title = item.get("original_title") or item.get("original_name")
            date = item.get("release_date") or item.get("first_air_date") or ""
            episode = next(iter(item.get("episode_run_time") or []), None)
            episode = episode or (item.get("last_episode_to_air") or {}).get("runtime")
            providers = item.get("watch/providers")
            return MediaResult(
                tmdb_id=tmdb_id,
                media_type=target,
                title=title,
                original_title=original_title,
                year=date[:4] if date else None,
                overview=item.get("overview") or "",
                poster_path=item.get("poster_path"),
                runtime=item.get("runtime") or episode or None,
                trailer_url=pick_trailer(item.get("videos") or {}),
                platforms=None if providers is None else pick_platforms(providers),
                **_rating(item),
            )
        except Exception as exc:
            logger.warning("TMDB get_details(%s, %s) failed: %s", media_type, tmdb_id, exc)
            return None

    async def test(self) -> tuple[bool, str]:
        """Key check for the status panel: never raises, never echoes the key."""
        try:
            response = await self._client.get(_CONFIG_URL, params={"api_key": self._api_key})
            if response.status_code == 401:
                return False, "Clé API refusée (401)."
            response.raise_for_status()
            return True, "OK"
        except httpx.TimeoutException:
            return False, "Pas de réponse (timeout)."
        except httpx.ConnectError:
            return False, "Serveur injoignable (adresse introuvable ou connexion refusée)."
        except httpx.HTTPStatusError as exc:
            return False, f"Erreur HTTP {exc.response.status_code}."
        except httpx.HTTPError as exc:
            return False, f"Erreur réseau : {redact(str(exc))}."

    async def seasons(self, tv_id: int) -> list[SeasonInfo]:
        """Seasons and episodes of a series, numbered as the trackers do.

        TMDB keeps some shows (anime mostly) in one season where everyone else counts several:
        "S01" would then stand for the whole show. Those are split (``_season_starts``).
        """
        if not self.enabled:
            return []
        cached = self._seasons_cache.get(tv_id)
        if cached is not None and cached[0] > self._clock():
            return cached[1]
        result, complete = await self._fetch_seasons(tv_id)
        if complete and len(result) == 1 and result[0].season_number == 1 and _breaks(result[0].episodes):
            starts = await self._published_starts(tv_id, result[0].episodes)
            if starts is None:
                # Back to one season, the second would be hidden and its files unknown: keep the last answer.
                return cached[1] if cached is not None else []
            self._moved.pop(tv_id, None)
            if starts:
                result, self._moved[tv_id] = _split(result[0], starts)
        # A season that failed to load must not hide its episodes for hours (surveillance).
        if result and complete:
            self._seasons_cache[tv_id] = (self._clock() + self._episode_cache_seconds, result)
        return result

    async def moved_episodes(self, tv_id: int) -> dict[str, str]:
        """TMDB's own code of each episode ``seasons`` renumbers (``{"S01E13": "S02E01"}``)."""
        await self.seasons(tv_id)
        return dict(self._moved.get(tv_id, {}))

    async def _published_starts(self, tv_id: int, episodes: list[EpisodeInfo]) -> list[int] | None:
        """Where TMDB's "seasons" episode group cuts the only season; ``None`` when unreadable."""
        params = {"api_key": self._api_key}
        try:
            listing = await self._client.get(f"{_TV_URL}/{tv_id}/episode_groups", params=params)
            listing.raise_for_status()
            for found in listing.json().get("results") or []:
                if found.get("type") != _SEASONS_GROUP or (found.get("group_count") or 0) < 2:
                    continue
                response = await self._client.get(f"{_TV_URL}/episode_group/{found['id']}", params=params)
                response.raise_for_status()
                starts = _season_starts(episodes, response.json())
                if starts:
                    return starts
            return []
        except Exception as exc:  # resilience
            logger.warning("TMDB episode groups for %s failed: %s", tv_id, redact(str(exc)))
            return None

    async def _fetch_seasons(self, tv_id: int) -> tuple[list[SeasonInfo], bool]:
        """Seasons with their episodes, and whether every season loaded."""
        params = {"api_key": self._api_key, "language": "fr-FR"}
        try:
            detail = await self._client.get(f"{_TV_URL}/{tv_id}", params=params)
            detail.raise_for_status()
            season_data = [
                s for s in detail.json().get("seasons", [])
                if isinstance(s.get("season_number"), int) and s.get("season_number") >= 1
            ]
            season_data.sort(key=lambda s: s.get("season_number", 0))

            async def _fetch_season_episodes(number: int) -> list[EpisodeInfo] | None:
                try:
                    resp = await self._client.get(f"{_TV_URL}/{tv_id}/season/{number}", params=params)
                    resp.raise_for_status()
                    episodes: list[EpisodeInfo] = []
                    for ep in resp.json().get("episodes", []):
                        s_num = ep.get("season_number")
                        e_num = ep.get("episode_number")
                        if s_num is None or e_num is None:
                            continue
                        episodes.append(
                            EpisodeInfo(
                                season_number=int(s_num),
                                episode_number=int(e_num),
                                code=f"S{int(s_num):02d}E{int(e_num):02d}",
                                name=ep.get("name") or f"Episode {e_num}",
                                air_date=ep.get("air_date") or None,
                                overview=ep.get("overview") or "",
                            )
                        )
                    return episodes
                except Exception as exc:
                    logger.warning("TMDB season %s/%s failed: %s", tv_id, number, exc)
                    return None

            fetched_seasons = await asyncio.gather(
                *[_fetch_season_episodes(s["season_number"]) for s in season_data]
            )

            result: list[SeasonInfo] = []
            for s, fetched in zip(season_data, fetched_seasons, strict=False):
                s_num = int(s["season_number"])
                eps = fetched or []
                result.append(
                    SeasonInfo(
                        season_number=s_num,
                        name=s.get("name") or f"Saison {s_num}",
                        overview=s.get("overview") or "",
                        poster_path=s.get("poster_path"),
                        episode_count=len(eps) or s.get("episode_count", 0),
                        episodes=eps,
                    )
                )
            return result, all(f is not None for f in fetched_seasons)
        except Exception as exc:  # resilience
            logger.warning("TMDB seasons failed: %s", exc)
            return [], False

    async def episodes(self, tv_id: int) -> set[str]:
        """Aired episode keys (e.g. ``S01E02``) for a series, cached with a TTL.

        Empty results (network failure or no aired episode) are never cached so a
        brand-new or transiently-failing series is re-checked next cycle.
        """
        if not self.enabled:
            return set()
        cached = self._episode_cache.get(tv_id)
        if cached is not None and cached[0] > self._clock():
            return set(cached[1])
        all_seasons = await self.seasons(tv_id)
        today = date.today().isoformat()
        keys: set[str] = set()
        for s in all_seasons:
            for ep in s.episodes:
                if not ep.air_date or ep.air_date > today:
                    continue
                keys.add(ep.code)
        if keys:
            self._episode_cache[tv_id] = (self._clock() + self._episode_cache_seconds, keys)
        return keys

    async def release_date(self, movie_id: int) -> tuple[str, str] | None:
        """When a movie becomes watchable: ``(YYYY-MM-DD, kind)``, kind ``numerique`` or ``cinema``.

        Digital release in France first, then any digital release, then the French (or
        earliest) theatrical release. Cached 12 h, failures included (calendar only).
        """
        if not self.enabled:
            return None
        cached = self._release_cache.get(movie_id)
        if cached is not None and cached[0] > self._clock():
            return cached[1]
        result: tuple[str, str] | None = None
        try:
            response = await self._client.get(
                f"{_MOVIE_URL}/{movie_id}/release_dates", params={"api_key": self._api_key}
            )
            response.raise_for_status()
            result = pick_release_date(response.json())
        except Exception as exc:  # resilience
            logger.warning("TMDB release dates for %s failed: %s", movie_id, exc)
        self._release_cache[movie_id] = (self._clock() + 12 * 3600, result)
        return result

    async def air_dates(self, tv_id: int) -> dict[str, str]:
        """Aired episodes with their air date (``{"S01E02": "2026-01-15"}``)."""
        if not self.enabled:
            return {}
        today = date.today().isoformat()
        return {
            ep.code: ep.air_date
            for s in await self.seasons(tv_id)
            for ep in s.episodes
            if ep.air_date and ep.air_date <= today
        }
