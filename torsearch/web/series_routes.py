from __future__ import annotations

from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse

from torsearch.library.following import skipped_for
from torsearch.models import Category, WantedSeries
from torsearch.search.availability import series_options
from torsearch.search.service import search_all, title_queries
from torsearch.web.authz import require_member
from torsearch.web.quality import choice_context, quality_lines, split_choice, unknown_lines
from torsearch.web.templating import templates
from torsearch.web.watching import start_watching

series_router = APIRouter()

_TMDB_SILENT = "TMDB ne donne pas la liste des saisons : rien n'a change, reessaie plus tard."


@series_router.post("/series/{tmdb_id}/remove", response_class=HTMLResponse, dependencies=[Depends(require_member)])
async def series_remove(request: Request, tmdb_id: int):
    series_library = request.app.state.series_library
    if series_library:
        series_library.remove(tmdb_id)
    return await _render_series_detail_response(
        request, tmdb_id, template_name="partials/series_detail_content.html"
    )


async def _build_series_detail_data(request: Request, tmdb_id: int) -> dict:
    ctx = request.app.state.ctx
    series_library = request.app.state.series_library
    series = series_library.get(tmdb_id) if series_library else None

    # Fetch TMDB details & seasons
    tmdb_details = await ctx.tmdb.get_details("tv", tmdb_id)
    if series is None and tmdb_details is None:
        raise HTTPException(status_code=404, detail="Serie introuvable")

    title = series.title if series else (tmdb_details.title if tmdb_details else "")
    orig_from_lib = series.original_title if series else None
    orig_from_tmdb = tmdb_details.original_title if tmdb_details else None
    original_title = orig_from_lib or orig_from_tmdb
    year = (series.year if series else None) or (tmdb_details.year if tmdb_details else None)
    poster_path = (series.poster_path if series else None) or (tmdb_details.poster_path if tmdb_details else None)
    overview = tmdb_details.overview if tmdb_details else ""
    poster_url = f"https://image.tmdb.org/t/p/w342{poster_path}" if poster_path else None

    seasons_data = await ctx.tmdb.seasons(tmdb_id)

    # Jellyfin presence & episodes
    owned = await ctx.jellyfin.owned()
    jf_item_id = owned.get(f"tv:{tmdb_id}")
    jf_enabled = getattr(ctx.jellyfin, "enabled", False)
    if not jf_item_id and jf_enabled:
        match = await ctx.jellyfin.find_matching(title)
        if match and getattr(match, "media_type", None) == "tv":
            jf_item_id = match.id

    if jf_item_id:
        jellyfin_episodes = await ctx.jellyfin.episodes(jf_item_id)
    else:
        jellyfin_episodes = set()

    grabbed_set = set(series.grabbed) if series else set()
    skipped_set = set(series.skipped) if series else set()
    today = date.today().isoformat()

    enriched_seasons = []
    for s in seasons_data:
        s_tag = s.season_tag
        season_grabbed = s_tag in grabbed_set
        enriched_episodes = []
        for ep in s.episodes:
            in_jf = ep.code in jellyfin_episodes
            is_grabbed = ep.code in grabbed_set or season_grabbed
            is_skipped = (ep.code in skipped_set or s_tag in skipped_set) and not is_grabbed
            is_unaired = bool(ep.air_date and ep.air_date > today)

            if in_jf:
                status = "jellyfin"
                label = "Dans Jellyfin"
                badge_class = "bg-green-500/15 text-green-300 border-green-500/20"
            elif is_grabbed:
                status = "grabbed"
                label = "Telecharge"
                badge_class = "bg-violet-500/15 text-violet-300 border-violet-500/20"
            elif is_skipped:
                status = "grabbed"  # acquired as far as the surveillance goes
                label = "Ignore"
                badge_class = "bg-slate-800 text-slate-400 border-slate-700"
            elif is_unaired:
                status = "unaired"
                label = "A venir"
                badge_class = "bg-sky-500/15 text-sky-300 border-sky-500/20"
            else:
                status = "missing"
                label = "Manquant"
                badge_class = "bg-slate-700/40 text-slate-400 border-slate-700/50"

            enriched_episodes.append({
                "episode_number": ep.episode_number,
                "season_number": ep.season_number,
                "code": ep.code,
                "name": ep.name,
                "air_date": ep.air_date,
                "overview": ep.overview,
                "status": status,
                "status_label": label,
                "badge_class": badge_class,
                "in_jf": in_jf,
                "is_grabbed": is_grabbed or is_skipped,
                "is_skipped": is_skipped,
                "search_query": f"{title} {ep.code}",
            })

        total_episodes = len(s.episodes)
        left = [ep for ep in enriched_episodes if not (ep["in_jf"] or ep["is_grabbed"])]
        ignored = [ep for ep in enriched_episodes if ep["is_skipped"] and not ep["in_jf"]]
        acquired_count = total_episodes - len(left) - len(ignored)
        is_complete = not left and total_episodes > 0  # nothing left to hunt
        is_skipped = s_tag in skipped_set or (bool(ignored) and not acquired_count and not left)

        if is_skipped or (ignored and not left):
            season_badge = "bg-slate-800 text-slate-400 border-slate-700"
        elif is_complete:
            season_badge = "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
        elif acquired_count > 0:
            season_badge = "bg-amber-500/15 text-amber-300 border-amber-500/30"
        else:
            season_badge = "bg-slate-800 text-slate-400 border-slate-700"

        enriched_seasons.append({
            "season_number": s.season_number,
            "season_tag": s_tag,
            "name": s.name,
            "overview": s.overview,
            "poster_path": s.poster_path,
            "total_episodes": total_episodes,
            "acquired_count": acquired_count,
            "is_complete": is_complete,
            # A season partly left out is never ticked for the user: saving would bring it all back.
            "ignored_count": len(ignored),
            "is_skipped": is_skipped,
            "badge_class": season_badge,
            "search_query": f"{title} {s_tag}",
            "episodes": enriched_episodes,
        })

    total_series_episodes = sum(s["total_episodes"] for s in enriched_seasons)
    total_series_acquired = sum(s["acquired_count"] for s in enriched_seasons)

    return {
        "series": {
            "tmdb_id": tmdb_id,
            "title": title,
            "original_title": original_title,
            "year": year,
            "poster_path": poster_path,
            "poster_url": poster_url,
            "overview": overview,
            "in_library": series is not None,
            "grabbed": series.grabbed if series else [],
            "quality": series.quality if series else None,
        },
        "seasons": enriched_seasons,
        "total_series_episodes": total_series_episodes,
        "total_series_acquired": total_series_acquired,
        "facts": tmdb_details,
        "owned_jf": jf_item_id,
        "jellyfin_url": ctx.jellyfin.base_url,
    }


async def _render_series_detail_response(
    request: Request, tmdb_id: int, template_name: str | None = None
) -> HTMLResponse:
    data = await _build_series_detail_data(request, tmdb_id)
    if template_name is None:
        target = request.headers.get("HX-Target", "")
        if target == "series-detail-view":
            template_name = "partials/series_detail_content.html"
        else:
            is_modal = request.headers.get("HX-Request") == "true" or request.url.path.endswith("/detail")
            template_name = "partials/series_detail_modal.html" if is_modal else "series_detail.html"
    return templates.TemplateResponse(request, template_name, data)


async def _ensure_series_in_library(request: Request, tmdb_id: int) -> WantedSeries:
    ctx = request.app.state.ctx
    series_library = request.app.state.series_library
    series = series_library.get(tmdb_id) if series_library else None
    if series is None:
        tmdb_details = await ctx.tmdb.get_details("tv", tmdb_id)
        series = WantedSeries(
            tmdb_id=tmdb_id,
            title=tmdb_details.title if tmdb_details else f"Serie {tmdb_id}",
            original_title=tmdb_details.original_title if tmdb_details else None,
            year=tmdb_details.year if tmdb_details else None,
            poster_path=tmdb_details.poster_path if tmdb_details else None,
            added_at=datetime.now(UTC),
        )
        if series_library:
            series_library.add(series)
    return series


async def _follow_window(request: Request, tmdb_id: int, error: str = "", mode: str = "",
                         chosen: list[int] | None = None, choice: str | None = None):
    """The window where one chooses what to follow. ``chosen``, ``choice``: the seasons and
    quality of a refused form."""
    try:
        data = await _build_series_detail_data(request, tmdb_id)
    except HTTPException:
        return templates.TemplateResponse(request, "partials/follow_modal.html", {"error": _TMDB_SILENT})
    followed = data["series"]["in_library"]
    if chosen is None:
        chosen = [s["season_number"] for s in data["seasons"] if not (s["is_skipped"] or s["ignored_count"])]
    seasons = [s | {"picked": s["season_number"] in chosen} for s in data["seasons"]]
    return templates.TemplateResponse(request, "partials/follow_modal.html", {
        "tmdb_id": tmdb_id, "title": data["series"]["title"], "seasons": seasons, "followed": followed, "error": error,
        # Never "upcoming" for a followed series: it would drop an episode aired since.
        "mode": mode or ("keep" if followed else "all"),
        **choice_context(request, f"/series/{tmdb_id}/availability", data["series"]["quality"],
                         data["series"]["quality"] if choice is None else choice),
    })


@series_router.get("/series/{tmdb_id}/follow", response_class=HTMLResponse, dependencies=[Depends(require_member)])
async def series_follow_window(request: Request, tmdb_id: int):
    return await _follow_window(request, tmdb_id)


@series_router.get("/series/{tmdb_id}/availability", response_class=HTMLResponse,
                   dependencies=[Depends(require_member)])
async def series_availability(request: Request, tmdb_id: int):
    """What the trackers have of the whole series, one line per quality (loaded once the window is open)."""
    state = request.app.state
    work = state.series_library.get(tmdb_id) or await state.ctx.tmdb.get_details("tv", tmdb_id)
    if work is None:
        return unknown_lines(request)
    aired = set(await state.ctx.tmdb.air_dates(tmdb_id))
    results = await search_all(state.ctx.search_service, title_queries(work.title, work.original_title), Category.TV)
    profile = state.ctx.config.library
    options = series_options(results, work.title, work.original_title, work.year, aired, profile, state.blacklist)
    return quality_lines(request, options, bool(results), profile.max_episode_gb, aired=len(aired))


@series_router.post("/series/{tmdb_id}/follow", response_class=HTMLResponse, dependencies=[Depends(require_member)])
async def series_follow(request: Request, tmdb_id: int, mode: str = Form(""), season: list[int] = Form(default=[]),
                        choice: str = Form("")):
    """Follow a series, or change what is followed of it."""
    tmdb, library = request.app.state.ctx.tmdb, request.app.state.series_library
    try:
        quality, _ = split_choice(choice)
    except ValueError as exc:
        return await _follow_window(request, tmdb_id, str(exc), mode, season)
    if mode == "seasons" and not season:
        return await _follow_window(request, tmdb_id, "Choisis au moins une saison.", mode, season, choice)
    series = library.get(tmdb_id)
    if mode == "keep" and series is not None:
        skipped: list[str] | None = series.skipped
    else:
        seasons = await tmdb.seasons(tmdb_id) if mode != "all" else []
        skipped = skipped_for(mode, seasons, season, date.today())
        series = library.get(tmdb_id)
    if skipped is None:
        return await _follow_window(request, tmdb_id, _TMDB_SILENT, mode, season, choice)
    if series is not None:
        library.set_skipped(tmdb_id, skipped)
        library.set_quality(tmdb_id, quality)
        message = f"« {series.title} » : choix enregistre."
    else:
        show = await tmdb.get_details("tv", tmdb_id)
        if show is None:
            return await _follow_window(request, tmdb_id, _TMDB_SILENT, mode, season, choice)
        library.add(WantedSeries(
            tmdb_id=tmdb_id, title=show.title, original_title=show.original_title, year=show.year,
            poster_path=show.poster_path, added_at=datetime.now(UTC), skipped=skipped, quality=quality,
        ))
        message = f"« {show.title} » : serie suivie."
    start_watching(request)
    # Closes the window (empty answer); the page behind redraws itself on the event.
    return templates.TemplateResponse(request, "partials/followed.html",
                                      {"media_type": "tv", "tmdb_id": tmdb_id, "message": message},
                                      headers={"HX-Trigger": "series-followed"})


@series_router.get("/series/{tmdb_id}", response_class=HTMLResponse)
@series_router.get("/series/{tmdb_id}/detail", response_class=HTMLResponse)
async def series_detail(request: Request, tmdb_id: int):
    return await _render_series_detail_response(request, tmdb_id)


@series_router.post(
    "/series/{tmdb_id}/season/{season_number}/toggle",
    response_class=HTMLResponse,
    dependencies=[Depends(require_member)],
)
async def series_toggle_season(request: Request, tmdb_id: int, season_number: int):
    ctx = request.app.state.ctx
    series_library = request.app.state.series_library
    series = await _ensure_series_in_library(request, tmdb_id)

    seasons_data = await ctx.tmdb.seasons(tmdb_id)
    target_season = next((s for s in seasons_data if s.season_number == season_number), None)
    if target_season is not None and series_library:
        s_tag = target_season.season_tag
        ep_codes = [ep.code for ep in target_season.episodes]
        all_keys = [s_tag] + ep_codes

        grabbed_set = set(series.grabbed) | set(series.skipped)
        is_already_grabbed = (s_tag in grabbed_set) or (
            bool(ep_codes) and all(ep in grabbed_set for ep in ep_codes)
        )

        if is_already_grabbed:
            series_library.unmark_grabbed(tmdb_id, all_keys, skipped=True)
        else:
            series_library.mark_grabbed(tmdb_id, all_keys)

    return await _render_series_detail_response(request, tmdb_id, template_name="partials/series_detail_content.html")


@series_router.post(
    "/series/{tmdb_id}/episode/{code}/toggle",
    response_class=HTMLResponse,
    dependencies=[Depends(require_member)],
)
async def series_toggle_episode(request: Request, tmdb_id: int, code: str):
    series_library = request.app.state.series_library
    series = await _ensure_series_in_library(request, tmdb_id)

    code = code.upper().strip()
    grabbed_set = set(series.grabbed) | set(series.skipped)
    s_tag = code.split("E")[0] if code.startswith("S") else None

    if series_library and s_tag in series.skipped:
        # Only this episode comes back: the others, TMDB's later additions included, stay left out.
        season = next((s for s in await request.app.state.ctx.tmdb.seasons(tmdb_id) if s.season_tag == s_tag), None)
        if season is not None and season.episodes:
            others = [ep.code for ep in season.episodes if ep.code != code]
            kept = [k for k in series.skipped if k not in (s_tag, code)]
            series_library.set_skipped(tmdb_id, kept + [k for k in others if k not in kept])
    elif series_library:
        if code in grabbed_set or (s_tag and s_tag in grabbed_set):
            to_remove = [code]
            if s_tag and s_tag in grabbed_set:
                to_remove.append(s_tag)
            if s_tag and s_tag in series.grabbed:
                # Keep other episodes in this season marked
                ctx = request.app.state.ctx
                seasons_data = await ctx.tmdb.seasons(tmdb_id)
                try:
                    s_num = int(s_tag[1:])
                    target_season = next((s for s in seasons_data if s.season_number == s_num), None)
                    if target_season:
                        other_eps = [ep.code for ep in target_season.episodes if ep.code != code]
                        if other_eps:
                            series_library.mark_grabbed(tmdb_id, other_eps)
                except Exception:
                    pass
            series_library.unmark_grabbed(tmdb_id, to_remove, skipped=True)
        else:
            series_library.mark_grabbed(tmdb_id, [code])

    return await _render_series_detail_response(request, tmdb_id, template_name="partials/series_detail_content.html")


@series_router.post(
    "/series/{tmdb_id}/mark-all",
    response_class=HTMLResponse,
    dependencies=[Depends(require_member)],
)
async def series_mark_all(request: Request, tmdb_id: int):
    ctx = request.app.state.ctx
    series_library = request.app.state.series_library
    await _ensure_series_in_library(request, tmdb_id)

    seasons_data = await ctx.tmdb.seasons(tmdb_id)
    all_keys: list[str] = []
    for s in seasons_data:
        all_keys.append(s.season_tag)
        all_keys.extend([ep.code for ep in s.episodes])

    if all_keys and series_library:
        series_library.mark_grabbed(tmdb_id, all_keys)

    return await _render_series_detail_response(request, tmdb_id, template_name="partials/series_detail_content.html")


@series_router.post(
    "/series/{tmdb_id}/unmark-all",
    response_class=HTMLResponse,
    dependencies=[Depends(require_member)],
)
async def series_unmark_all(request: Request, tmdb_id: int):
    series_library = request.app.state.series_library
    series = series_library.get(tmdb_id) if series_library else None
    if series and series_library:
        series_library.unmark_grabbed(tmdb_id, series.grabbed + series.skipped, skipped=True)

    return await _render_series_detail_response(request, tmdb_id, template_name="partials/series_detail_content.html")
