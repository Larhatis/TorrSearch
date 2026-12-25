from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse

from torsearch.library.sending import send_release
from torsearch.models import Category, WantedMovie
from torsearch.search.availability import movie_options, quality_label
from torsearch.search.service import search_all, title_queries
from torsearch.web.authz import require_member
from torsearch.web.quality import choice_context, quality_lines, split_choice, unknown_lines
from torsearch.web.templating import templates
from torsearch.web.watching import start_watching

movie_router = APIRouter()

_TMDB_SILENT = "TMDB ne repond pas : rien n'a change, reessaie plus tard."
_OBTAINED = "Film deja obtenu : « Remplacer » sur sa fiche le remet en recherche."


@movie_router.get("/movies/{tmdb_id}", response_class=HTMLResponse)
@movie_router.get("/movies/{tmdb_id}/detail", response_class=HTMLResponse)
async def movie_detail(request: Request, tmdb_id: int):
    ctx = request.app.state.ctx
    library = request.app.state.library
    movie = library.get(tmdb_id) if library else None

    # Fetch TMDB details
    tmdb_details = await ctx.tmdb.get_details("movie", tmdb_id)
    if movie is None and tmdb_details is None:
        raise HTTPException(status_code=404, detail="Film introuvable")

    title = movie.title if movie else (tmdb_details.title if tmdb_details else "")
    orig_from_lib = movie.original_title if movie else None
    orig_from_tmdb = tmdb_details.original_title if tmdb_details else None
    original_title = orig_from_lib or orig_from_tmdb
    year = (movie.year if movie else None) or (tmdb_details.year if tmdb_details else None)
    poster_path = (movie.poster_path if movie else None) or (tmdb_details.poster_path if tmdb_details else None)
    overview = tmdb_details.overview if tmdb_details else ""
    poster_url = f"https://image.tmdb.org/t/p/w342{poster_path}" if poster_path else None

    # Jellyfin presence
    owned = await ctx.jellyfin.owned()
    jf_item_id = owned.get(f"movie:{tmdb_id}")
    jf_enabled = getattr(ctx.jellyfin, "enabled", False)
    if not jf_item_id and jf_enabled:
        match = await ctx.jellyfin.find_matching(title)
        if match and getattr(match, "media_type", None) == "movie":
            jf_item_id = match.id

    template_data = {
        "movie": {
            "tmdb_id": tmdb_id,
            "title": title,
            "original_title": original_title,
            "year": year,
            "poster_path": poster_path,
            "poster_url": poster_url,
            "overview": overview,
            "in_library": movie is not None,
            "status": movie.status if movie else "wanted",
            "grabbed_title": movie.grabbed_title if movie else None,
            "grabbed_at": movie.grabbed_at if movie else None,
            "quality": movie.quality if movie else None,
        },
        "facts": tmdb_details,
        "owned_jf": jf_item_id,
        "jellyfin_url": ctx.jellyfin.base_url,
    }

    if request.headers.get("HX-Target", "") == "movie-detail-view":
        return templates.TemplateResponse(request, "partials/movie_detail_content.html", template_data)
    is_modal = request.headers.get("HX-Request") == "true" or request.url.path.endswith("/detail")
    template_name = "partials/movie_detail_modal.html" if is_modal else "movie_detail.html"
    return templates.TemplateResponse(request, template_name, template_data)


@movie_router.post("/movies/{tmdb_id}/regrab", response_class=HTMLResponse, dependencies=[Depends(require_member)])
async def movie_regrab(request: Request, tmdb_id: int):
    library = request.app.state.library
    if library:
        library.unmark_grabbed(tmdb_id)

    badge = (
        '<div id="movie-action-btn" '
        'class="flex items-center gap-1.5 rounded-lg border border-sky-500/30 '
        'bg-sky-600/20 px-3.5 py-2 text-xs font-semibold text-sky-300">'
        '<i class="ti ti-check"></i> Remis en recherche active</div>'
    )
    toast = (
        '<div id="toast" hx-swap-oob="innerHTML">'
        '<div class="rounded bg-sky-600 px-3 py-2 text-sm text-white shadow-lg">'
        'Film remis en recherche active pour une meilleure release.'
        '</div></div>'
    )
    return HTMLResponse(content=f"{badge}{toast}")


async def _wanted_movie(request: Request, tmdb_id: int) -> WantedMovie | None:
    """The watched movie, or the one TMDB describes (not added yet); ``None`` when TMDB is silent."""
    movie = request.app.state.library.get(tmdb_id)
    if movie is not None:
        return movie
    details = await request.app.state.ctx.tmdb.get_details("movie", tmdb_id)
    if details is None:
        return None
    return WantedMovie(tmdb_id=tmdb_id, title=details.title, original_title=details.original_title,
                       year=details.year, poster_path=details.poster_path, added_at=datetime.now(UTC))


async def _follow_window(request: Request, tmdb_id: int, error: str = ""):
    movie = await _wanted_movie(request, tmdb_id)
    data: dict = {"tmdb_id": tmdb_id, "error": error or ("" if movie else _TMDB_SILENT)}
    if movie is not None:
        data |= {"title": movie.title, "year": movie.year}
        if movie.status == "grabbed":
            data["error"] = _OBTAINED
        else:
            data |= choice_context(request, f"/movies/{tmdb_id}/availability", movie.quality, movie.quality)
            data["followed"] = request.app.state.library.get(tmdb_id) is not None
    return templates.TemplateResponse(request, "partials/movie_follow_modal.html", data)


@movie_router.get("/movies/{tmdb_id}/follow", response_class=HTMLResponse, dependencies=[Depends(require_member)])
async def movie_follow_window(request: Request, tmdb_id: int):
    return await _follow_window(request, tmdb_id)


@movie_router.get("/movies/{tmdb_id}/availability", response_class=HTMLResponse,
                  dependencies=[Depends(require_member)])
async def movie_availability(request: Request, tmdb_id: int):
    """What the trackers have, one line per quality (loaded once the window is open)."""
    state = request.app.state
    movie = await _wanted_movie(request, tmdb_id)
    if movie is None:
        return unknown_lines(request)
    results = await search_all(state.ctx.search_service,
                               title_queries(movie.title, movie.original_title, movie.year), Category.MOVIES)
    profile = state.ctx.config.library
    options = movie_options(results, movie.title, movie.original_title, movie.year, profile, state.blacklist)
    return quality_lines(request, options, bool(results), profile.max_movie_gb)


@movie_router.post("/movies/{tmdb_id}/follow", response_class=HTMLResponse, dependencies=[Depends(require_member)])
async def movie_follow(request: Request, tmdb_id: int, choice: str = Form("")):
    """Watch a movie in the chosen quality and, when a release was shown for it, send that release."""
    library = request.app.state.library
    try:
        quality, result_id = split_choice(choice)
    except ValueError as exc:
        return await _follow_window(request, tmdb_id, str(exc))
    movie = await _wanted_movie(request, tmdb_id)
    if movie is None or movie.status == "grabbed":
        return await _follow_window(request, tmdb_id)
    movie = movie.model_copy(update={"quality": quality})
    if not library.add(movie):
        library.set_quality(tmdb_id, quality)

    wanted = f" en {quality_label(quality)}" if quality else ""
    message, failed = f"« {movie.title} » sera telecharge{wanted} des qu'il est disponible.", False
    if result_id:
        sent, detail = await _send_choice(request, movie, result_id)
        failed = not sent
        message = (f"« {movie.title} »{wanted} : {detail}" if sent
                   else f"{detail}. « {movie.title} » reste surveille{wanted}.")
    start_watching(request)
    # Closes the window (empty answer); the page behind redraws itself on the event.
    return templates.TemplateResponse(
        request, "partials/followed.html",
        {"media_type": "movie", "tmdb_id": tmdb_id, "message": message, "failed": failed},
        headers={"HX-Trigger": "movie-followed"})


async def _send_choice(request: Request, movie: WantedMovie, result_id: str) -> tuple[bool, str]:
    """Send the release picked in the window: whether it was sent, and what to say about it."""
    state = request.app.state
    release = state.result_cache.get(result_id)
    if release is None:
        return False, "Resultat expire"
    # Marked first: adding takes up to a minute, and a cycle running meanwhile would send it too.
    state.library.mark_grabbed(movie.tmdb_id, release.title, datetime.now(UTC))
    outcome = await send_release(state, release.download_url, release.title, Category.MOVIES,
                                 fallback_hash=release.infohash, movie=movie)
    if not outcome.ok:
        state.library.unmark_grabbed(movie.tmdb_id)
    return outcome.ok, outcome.message
