from __future__ import annotations

import logging

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from torsearch.library.cleanup import error_groups, find_duplicates, removal_is_safe, works_by_hash
from torsearch.library.watched import WatchedWork, build_watched
from torsearch.redact import redact
from torsearch.web.templating import templates

logger = logging.getLogger(__name__)

cleanup_router = APIRouter()


async def _torrents(request: Request):
    return await request.app.state.ctx.transmission.list_torrents()


async def _duplicates(request: Request, torrents):
    jellyfin = request.app.state.ctx.jellyfin
    files = await jellyfin.movie_files() if jellyfin is not None else None
    return find_duplicates(torrents, works_by_hash(torrents, files or []))


async def _render(request: Request, page: bool = False, notice: str | None = None, error: str | None = None):
    groups, errors = [], []
    try:
        torrents = await _torrents(request)
        groups, errors = await _duplicates(request, torrents), error_groups(torrents)
    except Exception as exc:
        error = f"Transmission injoignable : {redact(str(exc))}"
    data = {"groups": groups, "errors": errors, "notice": notice, "error": error}
    return templates.TemplateResponse(request, "cleanup.html" if page else "partials/cleanup_body.html", data)


@cleanup_router.get("/downloads/cleanup", response_class=HTMLResponse)
async def cleanup_page(request: Request):
    return await _render(request, page=True)


@cleanup_router.post("/downloads/cleanup/duplicates", response_class=HTMLResponse)
async def remove_duplicates(request: Request, remove: list[str] = Form(default=[])):
    """Delete the chosen copies *with their files*.

    Copies are designated by info hash (Transmission ids change when it restarts). Every
    group must keep covering what its complete copies covered, or nothing is deleted.
    """
    wanted = {h.lower() for h in remove if h}
    try:
        groups = await _duplicates(request, await _torrents(request))
    except Exception as exc:
        return await _render(request, error=f"Transmission injoignable : {redact(str(exc))}")
    targets = []
    for g in groups:
        chosen = {c.torrent.info_hash.lower() for c in g.items if c.torrent.info_hash.lower() in wanted}
        if not chosen:
            continue
        problem = removal_is_safe(g, chosen)
        if problem:
            return await _render(request, error=f"« {g.title} » : {problem}. Rien n'a ete supprime.")
        targets += [c.torrent for c in g.items if c.torrent.info_hash.lower() in chosen]
    if not targets:
        return await _render(request, error="Aucune copie selectionnee.")
    transmission = request.app.state.ctx.transmission
    failed = 0
    for t in targets:
        try:
            await transmission.remove(t.id, delete_data=True)
            logger.info("Menage : doublon supprime avec ses fichiers : %s", t.name)
        except Exception as exc:
            failed += 1
            logger.warning("Menage : suppression de '%s' impossible : %s", t.name, redact(str(exc)))
    notice = f"{len(targets) - failed} copie(s) supprimee(s) avec leurs fichiers."
    if failed:
        notice += f" {failed} echec(s), voir le journal."
    return await _render(request, notice=notice)


@cleanup_router.post("/downloads/cleanup/errors", response_class=HTMLResponse)
async def handle_errors(request: Request, hashes: list[str] = Form(default=[]), action: str = Form("")):
    """Stop, or remove from Transmission while keeping the files, torrents in error."""
    if action not in ("stop", "remove"):
        return await _render(request, error="Action inconnue.")
    wanted = {h.lower() for h in hashes if h}
    try:
        in_error = [t for _, items in error_groups(await _torrents(request)) for t in items]
    except Exception as exc:
        return await _render(request, error=f"Transmission injoignable : {redact(str(exc))}")
    targets = [t for t in in_error if t.info_hash and t.info_hash.lower() in wanted]
    transmission = request.app.state.ctx.transmission
    failed = 0
    for t in targets:
        try:
            if action == "stop":
                await transmission.pause(t.id)
            else:
                await transmission.remove(t.id, delete_data=False)
        except Exception as exc:
            failed += 1
            logger.warning("Menage : action '%s' sur '%s' impossible : %s", action, t.name, redact(str(exc)))
    done = len(targets) - failed
    verb = "arrete(s)" if action == "stop" else "retire(s) de Transmission (fichiers conserves)"
    notice = f"{done} torrent(s) {verb}." + (f" {failed} echec(s), voir le journal." if failed else "")
    return await _render(request, notice=notice)


async def _watched_works(request: Request) -> tuple[list[WatchedWork], str | None]:
    """The watched works, or why they cannot be listed."""
    ctx = request.app.state.ctx
    if ctx.jellyfin is None or not ctx.jellyfin.enabled:
        return [], "Jellyfin n'est pas configure (Reglages) : impossible de savoir ce qui a ete vu."
    try:
        report = await ctx.jellyfin.watched()
    except Exception as exc:
        logger.warning("Menage : liste des vus indisponible : %s", redact(str(exc)))
        return [], "Jellyfin n'a pas repondu correctement : liste indisponible, reessaie plus tard."
    try:
        return build_watched(report, await _torrents(request)), None
    except Exception as exc:
        return [], f"Transmission injoignable : {redact(str(exc))}"


def _render_watched(request: Request, works: list[WatchedWork], notice: str | None = None,
                    error: str | None = None):
    sections = [("Films", [w for w in works if w.kind == "movie"]),
                ("Series", [w for w in works if w.kind == "season"])]
    return templates.TemplateResponse(request, "partials/cleanup_watched.html", {
        "sections": sections, "notice": notice, "error": error,
    })


@cleanup_router.get("/downloads/cleanup/watched", response_class=HTMLResponse)
async def watched_list(request: Request):
    works, error = await _watched_works(request)
    return _render_watched(request, works, error=error)


def _stop_hunting(state, work: WatchedWork) -> None:
    """Keep the surveillance from downloading again what is about to be deleted."""
    for tmdb_id in (int(i) for i in work.tmdb_ids if i.isdigit()):
        if work.kind == "movie":
            if state.library is not None:
                state.library.remove(tmdb_id)
        elif state.series_library is not None:
            series = state.series_library.get(tmdb_id)
            if series is not None:
                state.series_library.set_skipped(tmdb_id, sorted(set(series.skipped) | work.episodes))


@cleanup_router.post("/downloads/cleanup/watched", response_class=HTMLResponse)
async def remove_watched(request: Request, works: list[str] = Form(default=[])):
    """Delete the chosen works with their files; everything is read again before deleting."""
    listed, error = await _watched_works(request)
    if error:
        return _render_watched(request, [], error=error)
    chosen = [w for w in listed if w.key in set(works) and w.blocked is None]
    if not chosen:
        return _render_watched(request, listed, error="Rien a supprimer dans la selection.")
    state = request.app.state
    done: list[WatchedWork] = []
    for work in chosen:
        _stop_hunting(state, work)  # first: a cycle may run between the two
        try:
            for t in work.torrents:
                await state.ctx.transmission.remove(t.id, delete_data=True)
                if state.grabs is not None:
                    state.grabs.forget(t.info_hash)
        except Exception as exc:
            logger.warning("Menage : suppression de '%s' impossible : %s", work.title, redact(str(exc)))
            continue
        done.append(work)
        logger.info("Menage : vu, supprime avec ses fichiers : %s %s", work.title, work.scope)
    if done:
        await state.ctx.jellyfin.refresh()
    freed = sum(w.size for w in done) / 1024**3
    failed = len(chosen) - len(done)
    return _render_watched(
        request, [w for w in listed if w not in done],
        notice=f"{len(done)} element(s) supprime(s), {freed:.1f} Go liberes." if done else None,
        error=f"{failed} echec(s), voir le journal." if failed else None,
    )
