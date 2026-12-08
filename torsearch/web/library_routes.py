from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from torsearch.models import WantedMovie
from torsearch.web.authz import require_member
from torsearch.web.templating import templates
from torsearch.web.watching import start_watching, watched_badge

library_router = APIRouter()


@library_router.get("/library")
async def library_page(request: Request):
    if request.headers.get("HX-Request"):
        return HTMLResponse(content="", headers={"HX-Redirect": "/surveillance"})
    return RedirectResponse(url="/surveillance", status_code=307)


@library_router.post("/library/add", response_class=HTMLResponse, dependencies=[Depends(require_member)])
async def library_add(
    request: Request,
    tmdb_id: int = Form(...),
    title: str = Form(...),
    original_title: str = Form(""),
    year: str = Form(""),
    poster_path: str = Form(""),
):
    library = request.app.state.library
    added = library.add(WantedMovie(
        tmdb_id=tmdb_id, title=title, original_title=original_title or None,
        year=year or None, poster_path=poster_path or None,
        status="wanted", added_at=datetime.now(UTC),
    ))
    start_watching(request)

    if added:
        message = f"« {title} » sera automatiquement telecharge des sa sortie en torrent."
    else:
        message = f"« {title} » est deja sous surveillance."
    target = request.headers.get("HX-Target", "")
    if target:
        return watched_badge(request, target, message)
    return templates.TemplateResponse(request, "partials/toast.html", {"ok": True, "message": message})


@library_router.post("/library/{tmdb_id}/remove", response_class=HTMLResponse, dependencies=[Depends(require_member)])
async def library_remove(request: Request, tmdb_id: int):
    library = request.app.state.library
    library.remove(tmdb_id)
    return templates.TemplateResponse(request, "partials/library_list.html", {"movies": library.list()})
