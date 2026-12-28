from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import ValidationError

from torsearch.config import (
    IndexerConfig,
    JellyfinConfig,
    LibraryConfig,
    MetadataConfig,
    NotificationChannel,
    PathsConfig,
    SearchConfig,
    TransmissionConfig,
)
from torsearch.context import AppContext
from torsearch.health import check_all
from torsearch.indexers.torznab import TorznabIndexer
from torsearch.models import Category
from torsearch.notifications.notifier import Notifier
from torsearch.settings.backup import NOT_RESTORED, BackupError, Row, read_backup
from torsearch.settings.mutations import (
    SettingsError,
    add_channel,
    add_indexer,
    remove_channel,
    remove_indexer,
    set_channel_enabled,
    set_general,
    set_indexer_enabled,
    set_jellyfin,
    set_library,
    set_metadata,
    set_paths,
    update_indexer,
)
from torsearch.users.store import Role, UserError
from torsearch.web.forms import to_int
from torsearch.web.templating import templates

settings_router = APIRouter()
logger = logging.getLogger(__name__)

MAX_BACKUP_BYTES = 50 * 1024 * 1024


def _toast(request: Request, ok: bool, message: str):
    return templates.TemplateResponse(request, "partials/toast.html", {"ok": ok, "message": message})


def _list(request: Request, ctx: AppContext, error: str | None = None, notice: str | None = None):
    return templates.TemplateResponse(
        request, "partials/indexer_list.html",
        {"indexers": ctx.config.indexers, "error": error, "notice": notice},
    )


def _saved(response):
    """A connection setting changed: the status panel re-checks (HTMX event)."""
    response.headers["HX-Trigger"] = "settings-saved"
    return response


_BLACKLIST_REASONS = {
    "torrent_error": "Erreur tracker",
    "torrent_stalled": "Bloque",
    "failed_download": "Echec de telechargement",
}


def _blacklist_context(request: Request) -> dict:
    blacklist = getattr(request.app.state, "blacklist", None)
    entries = sorted(blacklist.list(), key=lambda e: e.blacklisted_at, reverse=True) if blacklist else []
    return {"blacklist_entries": entries, "blacklist_reasons": _BLACKLIST_REASONS}


def _claude_context(request: Request) -> dict:
    provider = getattr(request.app.state, "claude_provider", None)
    return {
        "claude_public_url": getattr(request.app.state, "claude_public_url", None),
        "claude_grants": provider.grants() if provider is not None else [],
    }


def _copies_context(request: Request) -> dict:
    auto = getattr(request.app.state, "auto_backup", None)
    return {"auto_backup": auto, "backup_copies": auto.copies() if auto is not None else []}


_TABS = [
    ("connexions", "ti-plug-connected", "Connexions"),
    ("trackers", "ti-rss", "Trackers"),
    ("surveillance", "ti-eye", "Surveillance"),
    ("notifications", "ti-bell", "Notifications"),
    ("comptes", "ti-users", "Comptes"),
    ("maintenance", "ti-tool", "Maintenance"),
]


@settings_router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request, restored: bool = False):
    ctx: AppContext = request.app.state.ctx
    users = getattr(request.app.state, "users", None)
    auth = getattr(request.app.state, "auth", None)
    auth_enabled = bool(auth and getattr(auth, "enabled", False))
    return templates.TemplateResponse(
        request, "settings.html", {
            "settings_tabs": [t for t in _TABS if t[0] != "comptes" or auth_enabled],
            "restored": restored,
            "config": ctx.config, "indexers": ctx.config.indexers,
            "channels": ctx.config.notifications, "categories": list(Category),
            "users": users.list() if users else [],
            "tmdb_from_env": bool(os.environ.get("TMDB_API_KEY")),
            **_blacklist_context(request),
            **_claude_context(request),
            **await run_in_threadpool(_copies_context, request),
        }
    )


@settings_router.get("/settings/status", response_class=HTMLResponse)
async def settings_status(request: Request):
    ctx: AppContext = request.app.state.ctx
    statuses = await check_all(ctx)
    return templates.TemplateResponse(request, "partials/status_panel.html", {"statuses": statuses})


def _user_list(request: Request, error: str | None = None, notice: str | None = None):
    users = getattr(request.app.state, "users", None)
    return templates.TemplateResponse(
        request, "partials/user_list.html",
        {"users": users.list() if users else [], "error": error, "notice": notice},
    )


@settings_router.post("/settings/users", response_class=HTMLResponse)
async def add_user_route(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    role: str = Form("guest"),
):
    users = request.app.state.users
    try:
        users.add(username.strip(), password, Role(role))
        return _user_list(request, notice=f"Utilisateur « {username} » ajoute.")
    except (UserError, ValueError) as exc:
        return _user_list(request, error=f"Erreur : {exc}")


@settings_router.post("/settings/users/{username}/role", response_class=HTMLResponse)
async def set_user_role_route(request: Request, username: str, role: str = Form(...)):
    users = request.app.state.users
    try:
        users.set_role(username, Role(role))
        return _user_list(request, notice="Role mis a jour.")
    except (UserError, ValueError) as exc:
        return _user_list(request, error=f"Erreur : {exc}")


@settings_router.post("/settings/users/{username}/delete", response_class=HTMLResponse)
async def delete_user_route(request: Request, username: str):
    users = request.app.state.users
    try:
        users.remove(username)
        return _user_list(request, notice=f"Utilisateur « {username} » supprime.")
    except UserError as exc:
        return _user_list(request, error=f"Erreur : {exc}")


@settings_router.post("/settings/general", response_class=HTMLResponse)
async def update_general(
    request: Request,
    host: str = Form(...),
    port: str = Form(...),
    username: str = Form(""),
    password: str = Form(""),
    https: str | None = Form(None),
    timeout_seconds: str = Form(...),
    min_interval_seconds: str = Form(""),
):
    ctx: AppContext = request.app.state.ctx
    current = ctx.config.transmission
    try:
        transmission = TransmissionConfig(
            host=host, port=port, username=username, password=password, https=https is not None
        )
        if not password and current.password:
            # Blank = keep (never rendered), but only towards the same server: a stored
            # secret must never follow a new destination.
            if (transmission.host, transmission.port, transmission.https) != (
                current.host, current.port, current.https
            ):
                return _toast(request, False,
                              "Ressaisis le mot de passe Transmission pour changer d'hote, de port ou de protocole.")
            transmission = transmission.model_copy(update={"password": current.password})
        search = SearchConfig(
            timeout_seconds=timeout_seconds,
            min_interval_seconds=min_interval_seconds.strip() or ctx.config.search.min_interval_seconds,
        )
        ctx.update_settings(set_general(ctx.config, transmission, search))
        return _saved(_toast(request, True, "Reglages enregistres."))
    except (ValidationError, SettingsError) as exc:
        return _toast(request, False, f"Erreur : {exc}")


@settings_router.post("/settings/library", response_class=HTMLResponse)
async def update_library(
    request: Request,
    quality: list[str] = Form(default=[]),
    min_seeders: str = Form("1"),
    upgrades: str | None = Form(None),
    max_movie_gb: str = Form(""),
    max_episode_gb: str = Form(""),
    min_free_gb: str = Form(""),
    accept_vostfr: str | None = Form(None),
    exclude_words: str = Form(""),
):
    ctx: AppContext = request.app.state.ctx
    current = ctx.config.library
    try:
        profile = LibraryConfig(
            qualities=[q for q in quality if q],
            min_seeders=to_int(min_seeders),
            upgrades=upgrades is not None,
            max_movie_gb=max_movie_gb.strip().replace(",", ".") or current.max_movie_gb,
            max_episode_gb=max_episode_gb.strip().replace(",", ".") or current.max_episode_gb,
            min_free_gb=min_free_gb.strip().replace(",", ".") or current.min_free_gb,
            accept_vostfr=accept_vostfr is not None,
            exclude_words=[w.strip().lower() for w in exclude_words.split(",") if w.strip()],
        )
        ctx.update_settings(set_library(ctx.config, profile))
        return _toast(request, True, "Profil bibliotheque enregistre.")
    except (ValidationError, SettingsError) as exc:
        return _toast(request, False, f"Erreur : {exc}")


@settings_router.post("/settings/jellyfin", response_class=HTMLResponse)
async def update_jellyfin(request: Request, url: str = Form(""), api_key: str = Form("")):
    ctx: AppContext = request.app.state.ctx
    current = ctx.config.jellyfin
    if not api_key and current.api_key:
        # Blank = keep (never rendered), but only for the same server (or to disable it).
        if url and url.rstrip("/") != current.url.rstrip("/"):
            return _toast(request, False, "Ressaisis la cle API Jellyfin pour changer d'URL.")
        api_key = current.api_key
    try:
        ctx.update_settings(set_jellyfin(ctx.config, JellyfinConfig(url=url, api_key=api_key)))
        return _saved(_toast(request, True, "Jellyfin enregistre."))
    except (ValidationError, SettingsError) as exc:
        return _toast(request, False, f"Erreur : {exc}")


@settings_router.post("/settings/metadata", response_class=HTMLResponse)
async def update_metadata(request: Request, tmdb_api_key: str = Form("")):
    ctx: AppContext = request.app.state.ctx
    try:
        key = tmdb_api_key.strip() or ctx.config.metadata.tmdb_api_key  # blank = keep
        ctx.update_settings(set_metadata(ctx.config, MetadataConfig(tmdb_api_key=key)))
        return _saved(_toast(request, True, "Cle TMDB enregistree."))
    except (ValidationError, SettingsError) as exc:
        return _toast(request, False, f"Erreur : {exc}")


@settings_router.post("/settings/paths", response_class=HTMLResponse)
async def update_paths(request: Request):
    ctx: AppContext = request.app.state.ctx
    form = await request.form()
    by_category = {}
    for c in Category:
        if c == Category.ALL:
            continue
        value = str(form.get(f"path_{c.value}") or "").strip()
        if value:
            by_category[c.value] = value
    try:
        ctx.update_settings(set_paths(ctx.config, PathsConfig(by_category=by_category)))
        return _toast(request, True, "Dossiers enregistres.")
    except (ValidationError, SettingsError) as exc:
        return _toast(request, False, f"Erreur : {exc}")


@settings_router.post("/settings/indexers", response_class=HTMLResponse)
async def add_indexer_route(
    request: Request,
    name: str = Form(...),
    url: str = Form(...),
    api_key: str = Form(""),
    auth: str = Form("query"),
):
    ctx: AppContext = request.app.state.ctx
    try:
        indexer = IndexerConfig(name=name, url=url, api_key=api_key, auth=auth, enabled=True)
        ctx.update_settings(add_indexer(ctx.config, indexer))
        return _saved(_list(request, ctx, notice=f"Tracker « {name} » ajoute."))
    except (ValidationError, SettingsError) as exc:
        return _list(request, ctx, error=f"Erreur : {exc}")


@settings_router.post("/settings/indexer-test", response_class=HTMLResponse)
async def test_indexer_route(
    request: Request,
    name: str = Form(...),
    url: str = Form(...),
    api_key: str = Form(""),
    auth: str = Form("query"),
    original_name: str = Form(""),
):
    if not api_key and original_name:
        # The tracker key is never sent to the browser: test with the stored one, but only
        # against the stored URL (a secret must never follow a new destination).
        ctx: AppContext = request.app.state.ctx
        stored = next((ix for ix in ctx.config.indexers if ix.name == original_name), None)
        if stored is not None and stored.api_key:
            if url != stored.url:
                return _toast(request, False, "Ressaisis la clé API pour tester une autre URL.")
            api_key = stored.api_key
    try:
        indexer = TorznabIndexer(IndexerConfig(name=name, url=url, api_key=api_key, auth=auth))
    except ValidationError as exc:
        return _toast(request, False, f"Erreur : {exc}")
    ok, message = await indexer.test()
    return _toast(request, ok, f"{name} : {message}")


@settings_router.post("/settings/indexers/{name}", response_class=HTMLResponse)
async def update_indexer_route(
    request: Request,
    name: str,
    url: str = Form(...),
    api_key: str = Form(""),
    auth: str = Form("query"),
):
    ctx: AppContext = request.app.state.ctx
    form = await request.form()
    new_name = str(form.get("name", name))
    current = next((ix for ix in ctx.config.indexers if ix.name == name), None)
    enabled = current.enabled if current else True
    if not api_key and current is not None and current.api_key:
        # Blank = keep (never rendered), but only for the same URL.
        if url != current.url:
            return _list(request, ctx, error="Ressaisis la clé API pour changer l'URL du tracker.")
        api_key = current.api_key
    try:
        indexer = IndexerConfig(
            name=new_name, url=url, api_key=api_key, auth=auth, enabled=enabled,
            categories=current.categories if current else {},  # not editable here: keep them
        )
        ctx.update_settings(update_indexer(ctx.config, name, indexer))
        return _saved(_list(request, ctx, notice="Tracker mis a jour."))
    except (ValidationError, SettingsError) as exc:
        return _list(request, ctx, error=f"Erreur : {exc}")


@settings_router.post("/settings/indexers/{name}/toggle", response_class=HTMLResponse)
async def toggle_indexer_route(request: Request, name: str):
    ctx: AppContext = request.app.state.ctx
    current = next((ix for ix in ctx.config.indexers if ix.name == name), None)
    try:
        ctx.update_settings(set_indexer_enabled(ctx.config, name, not current.enabled if current else True))
        return _saved(_list(request, ctx))
    except SettingsError as exc:
        return _list(request, ctx, error=f"Erreur : {exc}")


@settings_router.post("/settings/indexers/{name}/delete", response_class=HTMLResponse)
async def delete_indexer_route(request: Request, name: str):
    ctx: AppContext = request.app.state.ctx
    try:
        ctx.update_settings(remove_indexer(ctx.config, name))
        return _saved(_list(request, ctx, notice=f"Tracker « {name} » supprime."))
    except SettingsError as exc:
        return _list(request, ctx, error=f"Erreur : {exc}")


def _notif_list(request: Request, ctx: AppContext, error: str | None = None, notice: str | None = None):
    return templates.TemplateResponse(
        request, "partials/notification_list.html",
        {"channels": ctx.config.notifications, "error": error, "notice": notice},
    )


@settings_router.post("/settings/notifications", response_class=HTMLResponse)
async def add_notification(
    request: Request,
    name: str = Form(...),
    type: str = Form(...),
    url: str = Form(""),
    token: str = Form(""),
    chat_id: str = Form(""),
):
    ctx: AppContext = request.app.state.ctx
    try:
        channel = NotificationChannel(name=name, type=type, url=url, token=token, chat_id=chat_id)
        ctx.update_settings(add_channel(ctx.config, channel))
        return _notif_list(request, ctx, notice=f"Canal « {name} » ajoute.")
    except (ValidationError, SettingsError) as exc:
        return _notif_list(request, ctx, error=f"Erreur : {exc}")


@settings_router.post("/settings/notifications/{name}/toggle", response_class=HTMLResponse)
async def toggle_notification(request: Request, name: str):
    ctx: AppContext = request.app.state.ctx
    current = next((c for c in ctx.config.notifications if c.name == name), None)
    try:
        ctx.update_settings(set_channel_enabled(ctx.config, name, not current.enabled if current else True))
        return _notif_list(request, ctx)
    except SettingsError as exc:
        return _notif_list(request, ctx, error=f"Erreur : {exc}")


@settings_router.post("/settings/notifications/{name}/delete", response_class=HTMLResponse)
async def delete_notification(request: Request, name: str):
    ctx: AppContext = request.app.state.ctx
    try:
        ctx.update_settings(remove_channel(ctx.config, name))
        return _notif_list(request, ctx, notice=f"Canal « {name} » supprime.")
    except SettingsError as exc:
        return _notif_list(request, ctx, error=f"Erreur : {exc}")


@settings_router.post("/settings/notifications/{name}/test", response_class=HTMLResponse)
async def test_notification(request: Request, name: str):
    ctx: AppContext = request.app.state.ctx
    channel = next((c for c in ctx.config.notifications if c.name == name), None)
    if channel is None:
        return _toast(request, False, "Canal introuvable.")
    ok, message = await Notifier().test(channel)
    return _toast(request, ok, f"{name} : {message}")


@settings_router.post("/settings/blacklist/remove", response_class=HTMLResponse)
async def remove_blacklisted(request: Request, key: str = Form("")):
    """Lift one release (infohash, else title: in the body, a title may hold a "/")."""
    blacklist = getattr(request.app.state, "blacklist", None)
    if blacklist is not None and key.strip():
        blacklist.remove(key)
    return templates.TemplateResponse(request, "partials/blacklist_list.html", _blacklist_context(request))


@settings_router.post("/settings/claude/revoke", response_class=HTMLResponse)
async def revoke_claude_access(request: Request, client_id: str = Form("")):
    provider = getattr(request.app.state, "claude_provider", None)
    if provider is not None and client_id.strip():
        provider.revoke_client(client_id.strip())
    return templates.TemplateResponse(request, "partials/claude_access.html", _claude_context(request))


@settings_router.get("/settings/backup")
async def settings_backup(request: Request):
    db = getattr(request.app.state, "db", None)
    if db is None:
        return Response("Sauvegarde indisponible.", status_code=404)
    def _snapshot() -> bytes:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "backup.db"
            db.backup_to(target)
            return target.read_bytes()

    content = await run_in_threadpool(_snapshot)  # never block the event loop (monitor)
    filename = f"torsearch-{datetime.now():%Y%m%d-%H%M}.db"
    return Response(
        content,
        media_type="application/vnd.sqlite3",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@settings_router.get("/settings/backup/auto/{name}")
def download_copy(request: Request, name: str):  # not async: reads the disk
    auto = getattr(request.app.state, "auto_backup", None)
    path = auto.path(name) if auto is not None else None
    if path is None:
        return Response("Copie introuvable.", status_code=404)
    return FileResponse(path, media_type="application/vnd.sqlite3", filename=path.name)


def _read(source: UploadFile | Path) -> list[Row]:
    if isinstance(source, Path):
        return read_backup(source)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "backup.db"
        with path.open("wb") as out:
            shutil.copyfileobj(source.file, out)
        return read_backup(path)


def _restore(state, source: UploadFile | Path) -> Path:
    """Check the file, copy the current database aside, then replace its content. Returns the copy."""
    rows = _read(source)
    safety = state.db.path.with_name(f"torsearch-avant-restauration-{datetime.now():%Y%m%d-%H%M%S}.db")
    state.db.backup_to(safety)
    state.db.replace_all(rows, keep=NOT_RESTORED)
    auth = state.auth
    if auth.enabled and state.users is not None:
        state.users.bootstrap_admin(auth.username, auth.password)  # only without any account
    return safety


@settings_router.post("/settings/restore", response_class=HTMLResponse)
async def settings_restore(request: Request, backup: UploadFile | None = File(None), copy_name: str = Form("")):
    """Put back an uploaded file, or one of the automatic copies by its name."""
    state = request.app.state

    def refused(reason: str):
        return _toast(request, False, f"Restauration impossible : {reason}")

    if state.db is None or state.monitor is None:
        return refused("base indisponible.")
    source: UploadFile | Path
    if copy_name:
        auto = state.auto_backup
        found = await run_in_threadpool(auto.path, copy_name) if auto is not None else None
        if found is None:
            return refused("cette copie n'existe plus.")
        source = found
    elif backup is None or not backup.filename:
        return refused("choisis d'abord un fichier.")
    elif (backup.size or 0) > MAX_BACKUP_BYTES:
        return refused("fichier trop gros.")
    else:
        source = backup
    if state.monitor.busy:
        return refused("la surveillance est en plein travail, reessaie dans quelques minutes.")
    async with state.monitor.hold():
        try:
            safety = await run_in_threadpool(_restore, state, source)
        except BackupError as exc:
            return refused(str(exc))
        except (OSError, sqlite3.Error) as exc:
            logger.warning("Restauration echouee : %s", exc)
            return refused("ecriture impossible (disque plein ?). Rien n'a ete change.")
        ctx: AppContext = state.ctx
        ctx.reload()
        # An old list would fetch again what was deleted since: the user looks at it first.
        monitor = ctx.config.monitor.model_copy(update={"enabled": False})
        ctx.update_settings(ctx.config.model_copy(update={"monitor": monitor}))
    logger.info("Sauvegarde restauree ; base precedente gardee dans %s", safety)
    return Response(headers={"HX-Redirect": "/settings?restored=1"})


_LOG_LEVELS = {"info": logging.INFO, "warning": logging.WARNING, "error": logging.ERROR}


@settings_router.get("/settings/journal", response_class=HTMLResponse)
async def settings_journal(request: Request, level: str = "info"):
    handler = getattr(request.app.state, "log_handler", None)
    level = level if level in _LOG_LEVELS else "info"
    entries = handler.entries(_LOG_LEVELS[level]) if handler is not None else []
    return templates.TemplateResponse(
        request, "journal.html", {"entries": entries, "level": level, "enabled": handler is not None},
    )
