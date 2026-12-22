from __future__ import annotations

import logging
import os

from fastapi import FastAPI

from torsearch import logbuffer
from torsearch.claude.oauth import TorrSearchOAuthProvider
from torsearch.context import AppContext
from torsearch.db.database import Database
from torsearch.library.blacklist import Blacklist
from torsearch.library.completion import LibraryCompletion
from torsearch.library.movies import MovieLibrary
from torsearch.library.series import SeriesLibrary
from torsearch.monitor.grabs import GrabRegistry
from torsearch.monitor.history import MonitorHistory
from torsearch.monitor.runner import MonitorRunner
from torsearch.monitor.schedule import SearchSchedule
from torsearch.monitor.verdicts import SearchVerdicts
from torsearch.requests.store import RequestStore
from torsearch.search.outages import TrackerOutages
from torsearch.settings.store import SettingsStore
from torsearch.users.store import UserStore
from torsearch.web.auth import AuthSettings
from torsearch.web.routes import create_app

DEFAULT_SETTINGS_PATH = os.environ.get("TORSEARCH_SETTINGS", "data/settings.json")
DEFAULT_CONFIG_PATH = os.environ.get("TORSEARCH_CONFIG", "config.yaml")
DEFAULT_MONITOR_PATH = os.environ.get("TORSEARCH_MONITOR", "data/monitor.json")
DEFAULT_LIBRARY_PATH = os.environ.get("TORSEARCH_LIBRARY", "data/library.json")
DEFAULT_SERIES_PATH = os.environ.get("TORSEARCH_SERIES", "data/series.json")
DEFAULT_USERS_PATH = os.environ.get("TORSEARCH_USERS", "data/users.json")
DEFAULT_REQUESTS_PATH = os.environ.get("TORSEARCH_REQUESTS", "data/requests.json")
DEFAULT_DB_PATH = os.environ.get("TORSEARCH_DB", "data/torsearch.db")

logger = logging.getLogger(__name__)

_WEAK_PASSWORDS = {"admin", "password", "changeme", "torrsearch", "123456", "root"}


def _warn_if_weak_admin_password(username: str, password: str) -> None:
    if password.lower() in _WEAK_PASSWORDS or password == username:
        logger.warning(
            "L'administrateur « %s » utilise un mot de passe faible. "
            "Change TORSEARCH_PASSWORD avant d'exposer l'app.",
            username,
        )


def build_app(
    settings_path: str = DEFAULT_SETTINGS_PATH,
    bootstrap_config_path: str = DEFAULT_CONFIG_PATH,
    monitor_path: str = DEFAULT_MONITOR_PATH,
    library_path: str = DEFAULT_LIBRARY_PATH,
    series_path: str = DEFAULT_SERIES_PATH,
    users_path: str = DEFAULT_USERS_PATH,
    requests_path: str = DEFAULT_REQUESTS_PATH,
    db_path: str = DEFAULT_DB_PATH,
) -> FastAPI:
    db = Database(db_path)
    store = SettingsStore(db.collection("settings"), bootstrap_config_path=bootstrap_config_path,
                          migrate_from=settings_path)
    ctx = AppContext(store, outages=TrackerOutages(db.collection("tracker_outages")))
    history = MonitorHistory(db.collection("monitor"), migrate_from=monitor_path)
    library = MovieLibrary(db.collection("movies"), migrate_from=library_path)
    series_library = SeriesLibrary(db.collection("series"), migrate_from=series_path)
    blacklist = Blacklist(db.collection("blacklist"))
    grabs = GrabRegistry(db.collection("grabs"))
    verdicts = SearchVerdicts(db.collection("search_verdicts"))
    grabs.seed_from_history(history.records())
    log_handler = logbuffer.install()
    # The session key lives next to the database, i.e. in the /data volume under Docker.
    auth = AuthSettings.from_env(data_dir=os.path.dirname(db_path) or ".")
    users = UserStore(db.collection("users"), migrate_from=users_path)
    if auth.enabled:
        _warn_if_weak_admin_password(auth.username, auth.password)
        if users.is_empty():
            users.bootstrap_admin(auth.username, auth.password)
    requests_store = RequestStore(db.collection("requests"), migrate_from=requests_path)
    monitor = MonitorRunner(
        ctx, history, library=library, series_library=series_library, blacklist=blacklist,
        schedule=SearchSchedule(db.collection("search_schedule")), requests_store=requests_store, grabs=grabs,
        verdicts=verdicts,
    )
    # Claude's connector needs a public HTTPS address (e.g. a Cloudflare tunnel) and a login.
    public_url = os.environ.get("TORSEARCH_PUBLIC_URL", "").strip().rstrip("/") or None
    if public_url and not public_url.startswith("https://"):
        # OAuth requires HTTPS: a typo must disable the connector, never the whole app.
        logger.warning("TORSEARCH_PUBLIC_URL doit commencer par https:// : connecteur Claude desactive.")
        public_url = None
    claude_provider = (
        TorrSearchOAuthProvider(db.collection("oauth"), users, auth.secret_key, public_url)
        if public_url and auth.enabled else None
    )
    return create_app(
        ctx, history=history, monitor=monitor, auth=auth,
        library=library, series_library=series_library, users=users,
        requests_store=requests_store, blacklist=blacklist, db=db, log_handler=log_handler, grabs=grabs,
        public_url=public_url, claude_provider=claude_provider, verdicts=verdicts,
        completion=LibraryCompletion(db.collection("completion"), db.collection("movie_sagas")),
    )


def get_app() -> FastAPI:
    return build_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(build_app(), host="0.0.0.0", port=8000)
