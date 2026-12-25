from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

library_router = APIRouter()


@library_router.get("/library")
async def library_page(request: Request):
    if request.headers.get("HX-Request"):
        return HTMLResponse(content="", headers={"HX-Redirect": "/surveillance"})
    return RedirectResponse(url="/surveillance", status_code=307)
