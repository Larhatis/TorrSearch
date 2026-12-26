from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi.templating import Jinja2Templates

from torsearch import __version__
from torsearch.models import as_utc
from torsearch.search.availability import quality_label
from torsearch.search.filters import detect_quality

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"


def _auth_context(request):
    from torsearch.web.authz import effective_role

    auth = getattr(request.app.state, "auth", None)
    enabled = bool(auth and getattr(auth, "enabled", False))
    role = effective_role(request)
    requests_store = getattr(request.app.state, "requests", None)
    pending = requests_store.count_pending() if (role == "admin" and requests_store) else 0
    return {
        "app_version": __version__,
        "auth_enabled": enabled,
        "role": role,
        "is_admin": role == "admin",
        "is_member": role in ("admin", "member"),
        "pending_requests": pending,
    }


def _monitor_context(request):
    # Last pass per watched work (Surveillance cards, detail pages); None in apps built without it.
    ctx = getattr(request.app.state, "ctx", None)
    return {
        "verdicts": getattr(request.app.state, "verdicts", None),
        # A postponement only means something while the monitor runs.
        "monitor_on": bool(ctx is not None and ctx.config.monitor.enabled),
    }


def ago(when: datetime, now: datetime | None = None) -> str:
    """« il y a 5 min », « il y a 3 h », « il y a 3 j »."""
    minutes = int(((now or datetime.now(UTC)) - when).total_seconds() // 60)
    if minutes < 60:
        return f"il y a {max(minutes, 1)} min"
    if minutes < 48 * 60:
        return f"il y a {minutes // 60} h"
    return f"il y a {minutes // (24 * 60)} j"


def local(when: datetime, fmt: str) -> str:
    """``when`` (kept in UTC) in the server's time zone (``TZ``)."""
    return as_utc(when).astimezone().strftime(fmt)


templates = Jinja2Templates(directory=str(TEMPLATES_DIR), context_processors=[_auth_context, _monitor_context])
templates.env.filters["ago"] = ago
templates.env.filters["local"] = local
templates.env.filters["quality_label"] = quality_label
templates.env.globals["detect_quality"] = detect_quality
templates.env.globals["app_version"] = __version__
