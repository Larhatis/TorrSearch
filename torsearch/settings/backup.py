"""Reading a backup file handed by a user, before any of it reaches the database."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from urllib.parse import quote

from pydantic import BaseModel, ValidationError

from torsearch.config import Config
from torsearch.library.blacklist import BlacklistRecord
from torsearch.models import WantedMovie, WantedSeries
from torsearch.monitor.grabs import GrabRecord
from torsearch.monitor.history import MonitorRecord
from torsearch.requests.store import MediaRequest
from torsearch.users.store import Role, User

# Left as they are by a restore: a Claude access revoked since would work again, and tracker
# outages describe the present (they are also kept in memory).
NOT_RESTORED = frozenset({"oauth", "tracker_outages"})

_MODELS: dict[str, type[BaseModel]] = {
    "settings": Config,
    "users": User,
    "movies": WantedMovie,
    "series": WantedSeries,
    "requests": MediaRequest,
    "monitor": MonitorRecord,
    "grabs": GrabRecord,
    "blacklist": BlacklistRecord,
}

Row = tuple[str, str, str]  # collection, id, JSON document


class BackupError(Exception):
    """The file cannot be restored; the message is meant for the user."""


def read_backup(path: str | Path) -> list[Row]:
    """The rows of a TorrSearch backup, each one checked: a bad row would break the pages reading it."""
    rows = [row for row in _read_rows(Path(path)) if row[0] not in NOT_RESTORED]
    if not any(collection in _MODELS for collection, _id, _data in rows):
        raise BackupError("ce fichier ne contient aucune donnee TorrSearch.")
    users: list[User] = []
    for collection, _id, data in rows:
        try:
            document = json.loads(data)
            if not isinstance(document, dict):
                raise ValueError("not an object")
            model = _MODELS.get(collection)
            checked = model.model_validate(document) if model is not None else None
        except (ValueError, ValidationError) as exc:
            # Never the document itself: it may hold a key.
            raise BackupError(f"donnees illisibles ({collection}).") from exc
        if isinstance(checked, User):
            users.append(checked)
    if users and not any(u.role == Role.ADMIN for u in users):
        raise BackupError("aucun compte administrateur dans cette sauvegarde.")
    return rows


def _read_rows(path: Path) -> list[Row]:
    con = None
    try:
        con = sqlite3.connect(f"file:{quote(str(path))}?mode=ro&immutable=1", uri=True)
        con.execute("PRAGMA trusted_schema=OFF")
        if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise BackupError("ce fichier est abime.")
        # A plain table only: a view or a virtual table would run what the file says.
        found = con.execute("SELECT type, sql FROM sqlite_master WHERE name='documents'").fetchone()
        if found is None or found[0] != "table" or "VIRTUAL" in found[1].upper():
            raise BackupError("ce n'est pas une sauvegarde TorrSearch.")
        rows = con.execute("SELECT collection, id, data FROM documents ORDER BY rowid").fetchall()
    except sqlite3.Error as exc:
        raise BackupError("ce n'est pas une sauvegarde TorrSearch.") from exc
    finally:
        if con is not None:
            con.close()
    if not all(isinstance(value, str) for row in rows for value in row):
        raise BackupError("donnees illisibles.")
    return rows
