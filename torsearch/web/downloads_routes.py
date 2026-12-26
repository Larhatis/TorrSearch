from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from torsearch.context import AppContext
from torsearch.redact import redact
from torsearch.search.matcher import normalize_title
from torsearch.transmission.client import TorrentInfo
from torsearch.web.authz import effective_role
from torsearch.web.templating import templates

downloads_router = APIRouter()

# The list is redrawn every 3 s: with hundreds of torrents, showing them all weighed megabytes.
PAGE_SIZE = 30
_LONG_AGO = datetime.min.replace(tzinfo=UTC)


def _search_torrents(torrents: list[TorrentInfo], query: str) -> list[TorrentInfo]:
    """Torrents whose name holds every word of ``query`` (case, accents and dots ignored)."""
    words = normalize_title(query).split()
    return [t for t in torrents if all(w in normalize_title(t.name) for w in words)] if words else torrents


def _format_rate(bytes_per_sec: int | float) -> str:
    r = float(bytes_per_sec)
    if r >= 1024**2:
        return f"{r / (1024**2):.1f} Mo/s"
    if r >= 1024:
        return f"{r / 1024:.0f} Ko/s"
    return f"{int(r)} o/s"


def _filter_torrents(
    torrents: list[TorrentInfo], filter_status: str
) -> tuple[list[TorrentInfo], dict[str, int], str]:
    counts = {
        "all": len(torrents),
        "downloading": sum(1 for t in torrents if t.percent < 100.0 and t.status != "stopped"),
        "completed": sum(1 for t in torrents if t.percent >= 100.0 or "seed" in t.status.lower()),
        "active": sum(1 for t in torrents if t.down_rate > 0 or t.up_rate > 0),
        "paused": sum(1 for t in torrents if t.status == "stopped" or t.status_label == "En pause"),
    }
    if filter_status == "downloading":
        filtered = [t for t in torrents if t.percent < 100.0 and t.status != "stopped"]
    elif filter_status == "completed":
        filtered = [t for t in torrents if t.percent >= 100.0 or "seed" in t.status.lower()]
    elif filter_status == "active":
        filtered = [t for t in torrents if t.down_rate > 0 or t.up_rate > 0]
    elif filter_status == "paused":
        filtered = [t for t in torrents if t.status == "stopped" or t.status_label == "En pause"]
    else:
        filter_status = "all"
        filtered = list(torrents)
    return filtered, counts, filter_status


async def _render_list(request: Request, error: str | None = None):
    """The list as the page shows it: ``filter``, ``limit`` and ``q`` come with every request."""
    params = request.query_params
    query = params.get("q", "").strip()
    try:
        limit = max(int(params.get("limit", PAGE_SIZE)), PAGE_SIZE)
    except ValueError:
        limit = PAGE_SIZE
    ctx: AppContext = request.app.state.ctx
    torrents: list[TorrentInfo] = []
    if error is None:
        try:
            torrents = await ctx.transmission.list_torrents()
        except Exception as exc:
            error = f"Transmission injoignable : {redact(str(exc))}"

    total_down = sum(t.down_rate for t in torrents)
    total_up = sum(t.up_rate for t in torrents)
    active_count = sum(
        1 for t in torrents if t.down_rate > 0 or t.up_rate > 0 or t.status in ("downloading", "seeding")
    )

    filtered_torrents, counts, current_filter = _filter_torrents(
        _search_torrents(torrents, query), params.get("filter", "all"),
    )
    filtered_torrents.sort(key=lambda t: t.date_added or _LONG_AGO, reverse=True)

    # No Jellyfin scan here: the monitor (always running) checks every minute and scans when a
    # torrent has newly finished (``run_jellyfin_refresh``); "Scanner Jellyfin" forces one.

    return templates.TemplateResponse(
        request,
        "partials/downloads_list.html",
        {
            "torrents": filtered_torrents[:limit],
            "hidden_count": max(len(filtered_torrents) - limit, 0),
            "limit": limit,
            "page_size": PAGE_SIZE,
            "query": quote(query, safe=""),
            "all_torrents_count": len(torrents),
            "counts": counts,
            "current_filter": current_filter,
            "error": error,
            "total_down_formatted": _format_rate(total_down),
            "total_up_formatted": _format_rate(total_up),
            "active_count": active_count,
        },
    )


@downloads_router.get("/downloads", response_class=HTMLResponse)
@downloads_router.get("/activity", response_class=HTMLResponse)
async def downloads_page(request: Request):
    return templates.TemplateResponse(request, "downloads.html", {})


@downloads_router.get("/downloads/list", response_class=HTMLResponse)
@downloads_router.get("/activity/list", response_class=HTMLResponse)
async def downloads_list(request: Request):
    return await _render_list(request)


@downloads_router.post("/downloads/scan-jellyfin", response_class=HTMLResponse)
@downloads_router.post("/activity/scan-jellyfin", response_class=HTMLResponse)
async def scan_jellyfin(request: Request):
    ctx: AppContext = request.app.state.ctx
    ok = False
    if ctx.jellyfin.enabled:
        try:
            await ctx.jellyfin.refresh()
            ok = True
        except Exception:
            pass
    msg = "Scan Jellyfin lance avec succes." if ok else "Jellyfin non disponible ou desactive."
    return templates.TemplateResponse(request, "partials/toast.html", {"ok": ok, "message": msg})


@downloads_router.post("/downloads/{torrent_id}/pause", response_class=HTMLResponse)
@downloads_router.post("/activity/{torrent_id}/pause", response_class=HTMLResponse)
async def pause(request: Request, torrent_id: int):
    try:
        await request.app.state.ctx.transmission.pause(torrent_id)
    except Exception as exc:
        return await _render_list(request, error=f"Action impossible : {redact(str(exc))}")
    return await _render_list(request)


@downloads_router.post("/downloads/{torrent_id}/resume", response_class=HTMLResponse)
@downloads_router.post("/activity/{torrent_id}/resume", response_class=HTMLResponse)
async def resume(request: Request, torrent_id: int):
    try:
        await request.app.state.ctx.transmission.resume(torrent_id)
    except Exception as exc:
        return await _render_list(request, error=f"Action impossible : {redact(str(exc))}")
    return await _render_list(request)


@downloads_router.post("/downloads/{info_hash}/delete", response_class=HTMLResponse)
@downloads_router.post("/activity/{info_hash}/delete", response_class=HTMLResponse)
async def delete(request: Request, info_hash: str, delete_data: bool = False):
    # Deleting files is the admin's call (like the cleanup page); members only drop the torrent.
    if delete_data and effective_role(request) != "admin":
        raise HTTPException(status_code=403, detail="Acces refuse")
    # By infohash: Transmission renumbers torrents on restart, so the page's id may be another one.
    transmission = request.app.state.ctx.transmission
    try:
        torrent = next((t for t in await transmission.list_torrents()
                        if t.info_hash and t.info_hash.lower() == info_hash.lower()), None)
        if torrent is None:
            return await _render_list(request, error="Torrent introuvable : il a deja ete retire.")
        await transmission.remove(torrent.id, delete_data=delete_data)
    except Exception as exc:
        return await _render_list(request, error=f"Action impossible : {redact(str(exc))}")
    return await _render_list(request)
