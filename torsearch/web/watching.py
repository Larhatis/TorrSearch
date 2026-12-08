from __future__ import annotations

from fastapi import Request

from torsearch.settings.mutations import set_monitor
from torsearch.web.templating import templates


def start_watching(request: Request) -> None:
    """A work was just put under watch: turn the surveillance on if needed and wake it now."""
    ctx = request.app.state.ctx
    if hasattr(ctx, "update_settings") and not ctx.config.monitor.enabled:
        ctx.update_settings(set_monitor(ctx.config, ctx.config.monitor.model_copy(update={"enabled": True})))
    runner = getattr(request.app.state, "monitor", None)
    if runner is not None:
        runner.wake()


def watched_badge(request: Request, badge_id: str, message: str):
    """The "En surveillance" badge that replaces an add button, plus its toast (escaped by Jinja)."""
    return templates.TemplateResponse(request, "partials/watched_badge.html",
                                      {"badge_id": badge_id, "message": message})
