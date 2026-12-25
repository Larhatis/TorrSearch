"""The quality choice shared by the two "follow" windows (movie, series)."""
from __future__ import annotations

from fastapi import Request

from torsearch.config import QUALITIES
from torsearch.search.availability import QualityOption, quality_label, unknown_options
from torsearch.web.templating import templates

UNKNOWN_QUALITY = "Qualite inconnue."


def split_choice(choice: str) -> tuple[str | None, str]:
    """``"1080p:<result id>"`` -> quality and release picked (both optional); ValueError when unknown."""
    quality, _, result_id = choice.partition(":")
    if quality and quality not in QUALITIES:
        raise ValueError(UNKNOWN_QUALITY)
    return quality or None, result_id if quality else ""


def choice_context(request: Request, url: str, current: str | None, selected: str | None) -> dict:
    """What ``partials/quality_choice.html`` needs. ``current``: the quality of the followed work;
    ``selected``: the one to tick (they differ in a refused form)."""
    general = request.app.state.ctx.config.library.qualities
    return {"availability_url": url, "selected_quality": selected,
            "kept_qualities": list(dict.fromkeys(q for q in (current, selected) if q)), "current_quality": current,
            "general_qualities": [quality_label(q) for q in general]}


def quality_lines(request: Request, options: list[QualityOption], found_any: bool, max_gb: float,
                  aired: int | None = None):
    """One line per quality. ``aired``: episodes out so far (series only: nothing is sent at once)."""
    state = request.app.state
    note = ""
    if not found_any and state.ctx.search_service.unreachable():
        note = "Aucun tracker n'a repondu : disponibilite inconnue."
    elif aired == 0:
        note = "Aucun episode sorti connu de TMDB : disponibilite inconnue."
    return templates.TemplateResponse(request, "partials/quality_options.html", {
        "options": options, "aired": aired, "max_gb": max_gb, "note": note,
        # Movies: the line shown is the release sent. The browser only gets its opaque id.
        "ids": {} if aired is not None else {o.quality: state.result_cache.put(o.release)
                                             for o in options if o.release},
    })


def unknown_lines(request: Request):
    """TMDB does not describe the work. Not an error answer: htmx would leave the spinner turning."""
    return templates.TemplateResponse(request, "partials/quality_options.html", {
        "options": unknown_options(), "aired": None, "max_gb": 0, "ids": {},
        "note": "TMDB ne repond pas : disponibilite inconnue."})
