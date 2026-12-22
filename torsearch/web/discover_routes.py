from __future__ import annotations

import asyncio
from datetime import date
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse

from torsearch.models import MediaResult
from torsearch.web.templating import templates

discover_router = APIRouter()


def _state(request: Request) -> tuple[set[str], set[str]]:
    """Keys (``movie:<id>`` / ``tv:<id>``) already tracked or pending a request."""
    in_library: set[str] = set()
    library = request.app.state.library
    series_library = request.app.state.series_library
    if library is not None:
        in_library |= {f"movie:{m.tmdb_id}" for m in library.list()}
    if series_library is not None:
        in_library |= {f"tv:{s.tmdb_id}" for s in series_library.list()}
    store = request.app.state.requests
    requested = {f"{r.media_type}:{r.tmdb_id}" for r in store.pending()} if store else set()
    return in_library, requested


_PAGE_SIZE, _LAST_PAGE = 20, 500  # TMDB's own limits
Source = Literal["trending", "search", "browse", "upcoming"]
Kind = Literal["movie", "tv"]


async def _fetch(tmdb, source: Source, kind: Kind, page: int = 1, q: str = "", genre: str = "",
                 year: str = "") -> tuple[list[MediaResult], str | None]:
    """A page of a list, and the address of the next one (``None`` on the last page)."""
    if source == "trending":
        items = await tmdb.trending(kind, page=page)
    elif source == "search":
        items = await tmdb.search_type(kind, q, page=page)
    elif source == "upcoming":
        items = await tmdb.upcoming(page=page)
    else:
        items = await tmdb.discover(kind, genre_id=_genre(genre), year=_year(year), page=page)
    if len(items) < _PAGE_SIZE or page >= _LAST_PAGE:
        return items, None
    params = {"source": source, "type": kind, "page": page + 1, "q": q, "genre": genre, "year": year}
    return items, _more_url(params)


def _more_url(params: dict) -> str:
    return "/discover/more?" + urlencode({k: v for k, v in params.items() if v})


def _genre(value: str) -> int | None:
    return int(value) if value.isdecimal() else None


def _year(value: str) -> int | None:
    return int(value) if value.isdecimal() and len(value) == 4 else None


@discover_router.get("/discover", response_class=HTMLResponse)
async def discover_page(request: Request):
    ctx = request.app.state.ctx
    this_year = date.today().year
    return templates.TemplateResponse(request, "discover.html", {
        "has_tmdb": ctx.tmdb.enabled,
        "years": list(range(this_year + 1, 1949, -1)),
    })


async def _sections(request: Request, sections, empty: str, notice: str | None = None):
    ctx = request.app.state.ctx
    in_library, requested = _state(request)
    return templates.TemplateResponse(request, "partials/discover_sections.html", {
        "sections": [s for s in sections if s[2]],
        "empty": empty,
        "notice": notice,
        "owned": await ctx.jellyfin.owned(),
        "jellyfin_url": ctx.jellyfin.base_url,
        "in_library": in_library,
        "requested": requested,
    })


@discover_router.get("/discover/genre-options", response_class=HTMLResponse)
async def discover_genre_options(request: Request, type: str = "movie"):
    genres = await request.app.state.ctx.tmdb.genres("tv" if type == "tv" else "movie")
    return templates.TemplateResponse(request, "partials/genre_options.html", {"genres": genres})


@discover_router.get("/discover/browse", response_class=HTMLResponse)
async def discover_browse(request: Request, type: str = "movie", genre: str = "", year: str = ""):
    kind: Kind = "tv" if type == "tv" else "movie"
    genre_id, year_val = _genre(genre), _year(year)
    tmdb = request.app.state.ctx.tmdb
    items, more = await _fetch(tmdb, "browse", kind, genre=genre, year=year)
    names = dict(await tmdb.genres(kind)) if genre_id else {}
    label = "Series" if kind == "tv" else "Films"
    parts = [label]
    if genre_id:
        parts.append(names.get(genre_id, "genre choisi"))
    if year_val:
        parts.append(str(year_val))
    icon = "ti-device-tv" if kind == "tv" else "ti-movie"
    return await _sections(request, [(" · ".join(parts), icon, items, more)], "Rien ne correspond a ces filtres.")


@discover_router.get("/discover/upcoming", response_class=HTMLResponse)
async def discover_upcoming(request: Request):
    items, more = await _fetch(request.app.state.ctx.tmdb, "upcoming", "movie")
    return await _sections(request, [("Bientot au cinema en France", "ti-calendar-event", items, more)],
                           "Aucune sortie annoncee pour le moment.")


_FOR_YOU_SEEDS = 3
_FOR_YOU_PER_SEED = 10


@discover_router.get("/discover/for-you", response_class=HTMLResponse)
async def discover_for_you(request: Request):
    """TMDB recommendations for the latest titles added to the watch list, minus what is
    already watched, requested or in Jellyfin."""
    ctx = request.app.state.ctx
    library, series_library = request.app.state.library, request.app.state.series_library
    added = [("movie", m) for m in (library.list() if library is not None else [])]
    added += [("tv", s) for s in (series_library.list() if series_library is not None else [])]
    added.sort(key=lambda item: item[1].added_at, reverse=True)
    seeds = added[:_FOR_YOU_SEEDS]
    if not seeds:
        return await _sections(
            request, [], "Ajoute des films ou des series a la surveillance pour recevoir des suggestions.",
        )
    recos = await asyncio.gather(*(ctx.tmdb.recommendations(kind, item.tmdb_id) for kind, item in seeds))
    in_library, requested = _state(request)
    owned = await ctx.jellyfin.owned()
    seen = set(in_library) | set(requested) | set(owned)
    sections = []
    for (_kind, item), items in zip(seeds, recos, strict=True):
        fresh = []
        for m in items:
            key = f"{m.media_type}:{m.tmdb_id}"
            if key not in seen:
                seen.add(key)
                fresh.append(m)
        sections.append((f"Parce que tu as ajoute « {item.title} »", "ti-sparkles", fresh[:_FOR_YOU_PER_SEED], None))
    return await _sections(request, sections, "Pas de nouvelle suggestion : tu as deja tout !")


async def _by_kind(request: Request, source: Source, tab: str, q: str = ""):
    """Movies and series of a list, each with its own next page."""
    ctx = request.app.state.ctx
    wanted: list[Kind] = ["movie"] if tab == "movie" else ["tv"] if tab in ("tv", "series") else ["movie", "tv"]
    if source == "search" and not q:
        wanted = []
    pages = await asyncio.gather(*(_fetch(ctx.tmdb, source, kind, q=q) for kind in wanted))
    groups = [(kind, items, more) for kind, (items, more) in zip(wanted, pages, strict=True) if items]
    if source == "search":  # "Breaking Bad" is a series: do not bury it under namesake movies
        groups.sort(key=lambda g: g[1][0].votes, reverse=True)
    in_library, requested = _state(request)
    return templates.TemplateResponse(
        request, "partials/media_results.html",
        {
            "groups": groups,
            "query": q,
            "tab": tab,
            "owned": await ctx.jellyfin.owned(),
            "jellyfin_url": ctx.jellyfin.base_url,
            "in_library": in_library,
            "requested": requested,
        },
    )


@discover_router.get("/discover/search", response_class=HTMLResponse)
async def discover_search(request: Request, q: str = "", tab: str = "all"):
    return await _by_kind(request, "search", tab, q.strip())


@discover_router.get("/discover/trending", response_class=HTMLResponse)
async def discover_trending(request: Request, tab: str = "all"):
    return await _by_kind(request, "trending", tab)


@discover_router.get("/discover/more", response_class=HTMLResponse)
async def discover_more(request: Request, source: Source, type: Kind = "movie",
                        page: int = Query(ge=2, le=_LAST_PAGE), q: str = "", genre: str = "", year: str = ""):
    """The next cards of a list, in place of its « Voir plus » button."""
    ctx = request.app.state.ctx
    items, more = await _fetch(ctx.tmdb, source, type, page, q, genre, year)
    if not items:  # the end, or TMDB failing: the same page can be asked again
        params = {"source": source, "type": type, "page": page, "q": q, "genre": genre, "year": year}
        more = _more_url(params)
    in_library, requested = _state(request)
    return templates.TemplateResponse(request, "partials/media_more.html", {
        "items": items, "more": more, "owned": await ctx.jellyfin.owned(), "jellyfin_url": ctx.jellyfin.base_url,
        "in_library": in_library, "requested": requested,
    })


async def _get_details(tmdb, media_type: str, tmdb_id: int) -> MediaResult | None:
    if hasattr(tmdb, "get_details"):
        res = await tmdb.get_details(media_type, tmdb_id)
        if res is not None:
            return res
    if hasattr(tmdb, "search"):
        try:
            results = await tmdb.search("")
            for m in results:
                if m.tmdb_id == tmdb_id:
                    return m
        except Exception:
            pass
    return None


@discover_router.get("/discover/{media_type}/{tmdb_id}/modal", response_class=HTMLResponse)
async def discover_modal(request: Request, media_type: str, tmdb_id: int):
    ctx = request.app.state.ctx
    m = await _get_details(ctx.tmdb, media_type, tmdb_id)
    if m is None:
        m = MediaResult(
            tmdb_id=tmdb_id,
            media_type=media_type,
            title=f"{media_type.capitalize()} #{tmdb_id}",
        )
    in_library, _ = _state(request)
    key = f"{media_type}:{tmdb_id}"
    owned = await ctx.jellyfin.owned()
    return templates.TemplateResponse(
        request,
        "partials/media_detail_modal.html",
        {
            "m": m,
            "facts": m,
            "in_library": key in in_library,
            "owned_jf": owned.get(key),
            "jellyfin_url": ctx.jellyfin.base_url,
        },
    )

