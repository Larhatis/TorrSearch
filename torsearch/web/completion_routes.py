from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from torsearch.library.completion import CompletionReport, SeriesGap, describe_episodes, series_gap
from torsearch.models import WantedMovie, WantedSeries
from torsearch.monitor.runner import _torrent_matches_movie
from torsearch.redact import redact
from torsearch.web.templating import templates
from torsearch.web.watching import start_watching

logger = logging.getLogger(__name__)

completion_router = APIRouter(prefix="/discover/complete")

_NO_ANSWER = "{} ne repond pas : rien n'a ete ajoute, reessaie plus tard."
_NOTHING = "Deja fait : rien a ajouter."
_RECENT = timedelta(days=365)


def _ready(request: Request) -> bool:
    ctx = request.app.state.ctx
    return bool(request.app.state.completion is not None and ctx.jellyfin.enabled and ctx.tmdb.enabled)


def _start(request: Request) -> None:
    ctx = request.app.state.ctx
    followed = {s.tmdb_id for s in request.app.state.series_library.list()}
    request.app.state.completion.start(ctx.jellyfin, ctx.tmdb, followed)


async def _current(request: Request) -> CompletionReport | None:
    """The last result, without what was added, downloaded or ignored since."""
    completion = request.app.state.completion
    report = completion.report() if completion is not None else None
    if report is None:
        return None
    ignored = completion.ignored()
    owned = await request.app.state.ctx.jellyfin.owned()
    watched = {m.tmdb_id for m in request.app.state.library.list()}
    followed = {s.tmdb_id for s in request.app.state.series_library.list()}
    sagas = []
    for saga in report.sagas:
        missing = [m for m in saga.missing if m.tmdb_id not in watched and f"movie:{m.tmdb_id}" not in owned]
        if missing and f"saga:{saga.id}" not in ignored:
            sagas.append(saga.model_copy(update={"missing": missing}))
    series = [g for g in report.series if g.show.tmdb_id not in followed and f"tv:{g.show.tmdb_id}" not in ignored]
    return report.model_copy(update={"sagas": sagas, "series": series})


async def _render(request: Request, page: bool = False, notice: str | None = None, warning: str | None = None):
    completion = request.app.state.completion
    return templates.TemplateResponse(
        request, "completion.html" if page else "partials/completion_body.html", {
            "ready": _ready(request),
            "report": await _current(request),
            "running": completion is not None and completion.running,
            "error": completion.error if completion is not None else "",
            "ignored": completion.ignored() if completion is not None else {},
            "describe": describe_episodes,
            "notice": notice,
            "warning": warning,
        })


@completion_router.get("", response_class=HTMLResponse)
async def completion_page(request: Request):
    if _ready(request) and request.app.state.completion.is_stale():
        _start(request)
    return await _render(request, page=True)


@completion_router.get("/body", response_class=HTMLResponse)
async def completion_body(request: Request):
    return await _render(request)


@completion_router.get("/summary", response_class=HTMLResponse)
async def completion_summary(request: Request):
    """One line for the pages people open: the sequels of the last year, newest first.

    Never the whole list: with dozens of old sequels, a new one would go unnoticed.
    """
    report = await _current(request)
    works = [(g.newest, g.show.title) for g in report.series] if report else []
    works += [(m.released, m.title) for s in report.sagas for m in s.sequels] if report else []
    since = (date.today() - _RECENT).isoformat()
    recent = sorted((w for w in works if w[0] and w[0] >= since), reverse=True)
    return templates.TemplateResponse(request, "partials/completion_summary.html", {
        "titles": [title for _released, title in recent]})


@completion_router.get("/status", response_class=HTMLResponse)
async def completion_status(request: Request):
    """Polled during a scan, so that the list itself is only redrawn once, at the end."""
    completion = request.app.state.completion
    return templates.TemplateResponse(request, "partials/completion_status.html", {
        "running": completion is not None and completion.running, "polled": True,
    })


@completion_router.post("/scan", response_class=HTMLResponse)
async def completion_scan(request: Request):
    if _ready(request):
        _start(request)
    return await _render(request)


@completion_router.post("/saga/{saga_id}/watch", response_class=HTMLResponse)
async def watch_saga(request: Request, saga_id: int, movie: int | None = Form(None)):
    """Watch one missing movie of a saga, or all of them. Titles come from the stored result."""
    report = await _current(request)
    saga = next((s for s in report.sagas if s.id == saga_id), None) if report else None
    chosen = [m for m in saga.missing if movie is None or m.tmdb_id == movie] if saga else []
    # The surveillance downloads a wanted movie without looking around: check for a copy here.
    ctx = request.app.state.ctx
    owned = await ctx.jellyfin.owned_or_none()
    if owned is None:
        return await _render(request, warning=_NO_ANSWER.format("Jellyfin"))
    try:
        torrents = await ctx.transmission.list_torrents()
    except Exception as exc:
        logger.warning("Completer : Transmission injoignable : %s", redact(str(exc)))
        return await _render(request, warning=_NO_ANSWER.format("Transmission"))
    chosen = [m for m in chosen if f"movie:{m.tmdb_id}" not in owned]
    downloading = [m for m in chosen if any(_torrent_matches_movie(t.name, m) for t in torrents)]
    chosen = [m for m in chosen if m not in downloading]
    warning = None
    if downloading:
        warning = "Pas ajoute, deja dans Transmission : " + ", ".join(f"« {m.title} »" for m in downloading) + "."
    for m in chosen:
        request.app.state.library.add(WantedMovie(
            tmdb_id=m.tmdb_id, title=m.title, original_title=m.original_title, year=m.year,
            poster_path=m.poster_path, added_at=datetime.now(UTC),
        ))
    if not chosen:
        return await _render(request, warning=warning or _NOTHING)
    start_watching(request)
    what = f"« {chosen[0].title} »" if len(chosen) == 1 else f"{len(chosen)} films"
    return await _render(request, notice=f"{what} : ajoute a la surveillance.", warning=warning)


@completion_router.post("/series/{tmdb_id}/watch", response_class=HTMLResponse)
async def watch_series(request: Request, tmdb_id: int, mode: str = Form("")):
    """Follow a series: ``next`` = only what comes after the last owned episode, ``all`` = gaps too."""
    report = await _current(request)
    gap: SeriesGap | None = next((g for g in report.series if g.show.tmdb_id == tmdb_id), None) if report else None
    if gap is None or mode not in ("next", "all"):
        return await _render(request, warning=_NOTHING)
    # The stored result may be a day old: what is missing is read again before following.
    ctx = request.app.state.ctx
    items = await ctx.jellyfin.items_or_none()
    fresh = await series_gap(ctx.jellyfin, ctx.tmdb, tmdb_id, items) if items is not None else "unknown"
    if fresh == "unknown":
        return await _render(request, warning=_NO_ANSWER.format("Jellyfin ou TMDB"))
    if not isinstance(fresh, SeriesGap):
        return await _render(request, warning="Ta bibliotheque a change : relance l'analyse.")
    gap = fresh
    show = gap.show
    request.app.state.series_library.add(WantedSeries(
        tmdb_id=show.tmdb_id, title=show.title, original_title=show.original_title, year=show.year,
        poster_path=show.poster_path, added_at=datetime.now(UTC),
        # Or the surveillance would fetch the older gaps too.
        skipped=gap.holes if mode == "next" else [],
    ))
    start_watching(request)
    return await _render(request, notice=f"« {show.title} » : serie suivie.")


@completion_router.post("/ignore", response_class=HTMLResponse)
async def ignore_work(request: Request, key: str = Form(...)):
    report = await _current(request)
    if report is not None:
        names = {f"saga:{s.id}": s.name for s in report.sagas} | {
            f"tv:{g.show.tmdb_id}": g.show.title for g in report.series}
        if key in names:
            request.app.state.completion.ignore(key, names[key])
    return await _render(request)


@completion_router.post("/restore", response_class=HTMLResponse)
async def restore_work(request: Request, key: str = Form(...)):
    if request.app.state.completion is not None:
        request.app.state.completion.restore(key)
    return await _render(request)
