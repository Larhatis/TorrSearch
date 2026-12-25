from __future__ import annotations

from fastapi import Request

from torsearch.settings.mutations import set_monitor


def start_watching(request: Request) -> None:
    """A work was just put under watch: turn the surveillance on if needed and wake it now."""
    ctx = request.app.state.ctx
    if not ctx.config.monitor.enabled:
        ctx.update_settings(set_monitor(ctx.config, ctx.config.monitor.model_copy(update={"enabled": True})))
    runner = getattr(request.app.state, "monitor", None)
    if runner is not None:
        runner.wake()
