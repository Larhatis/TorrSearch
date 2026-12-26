from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    collection TEXT NOT NULL,
    id         TEXT NOT NULL,
    data       TEXT NOT NULL,
    PRIMARY KEY (collection, id)
)
"""


class Database:
    """Tiny document store over SQLite (WAL). Rows hold JSON blobs keyed by id.

    Each operation uses its own short-lived connection: SQLite serialises writes at the
    file level (with a busy timeout) and WAL lets readers and a writer run concurrently,
    so the monitor loop and web requests no longer clobber each other's writes.
    """

    def __init__(self, path: str | Path):
        self._path = str(path)
        Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute(_SCHEMA)

    @property
    def path(self) -> Path:
        return Path(self._path)

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self._path, timeout=10)
        con.execute("PRAGMA busy_timeout=5000")
        return con

    def collection(self, name: str) -> Collection:
        return Collection(self, name)

    def backup_to(self, target: str | Path) -> None:
        """Consistent copy of the whole database (safe while the app writes, WAL included)."""
        src = self._connect()
        dst = sqlite3.connect(str(target))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

    def replace_all(self, rows: Iterable[tuple[str, str, str]], keep: Iterable[str] = ()) -> None:
        """Put ``rows`` (collection, id, JSON) in place of everything but the ``keep`` collections.

        One transaction: readers see the old content or the new one, and a failure changes nothing.
        """
        kept = list(keep)
        with self._connect() as con:
            con.execute(f"DELETE FROM documents WHERE collection NOT IN ({', '.join('?' * len(kept))})", kept)
            con.executemany("INSERT INTO documents(collection, id, data) VALUES(?, ?, ?)", rows)


class Collection:
    def __init__(self, db: Database, name: str):
        self._db = db
        self._name = name

    def all(self) -> list[dict]:
        with self._db._connect() as con:
            rows = con.execute(
                "SELECT data FROM documents WHERE collection=? ORDER BY rowid",
                (self._name,),
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def items(self) -> list[tuple[str, dict]]:
        """``(id, data)`` pairs, in insertion order."""
        with self._db._connect() as con:
            rows = con.execute(
                "SELECT id, data FROM documents WHERE collection=? ORDER BY rowid",
                (self._name,),
            ).fetchall()
        return [(r[0], json.loads(r[1])) for r in rows]

    def get(self, id: str) -> dict | None:
        with self._db._connect() as con:
            row = con.execute(
                "SELECT data FROM documents WHERE collection=? AND id=?",
                (self._name, id),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def upsert(self, id: str, data: dict) -> None:
        with self._db._connect() as con:
            con.execute(
                "INSERT INTO documents(collection, id, data) VALUES(?, ?, ?) "
                "ON CONFLICT(collection, id) DO UPDATE SET data=excluded.data",
                (self._name, id, json.dumps(data)),
            )

    def delete(self, id: str) -> None:
        with self._db._connect() as con:
            con.execute(
                "DELETE FROM documents WHERE collection=? AND id=?", (self._name, id)
            )

    def clear(self) -> None:
        with self._db._connect() as con:
            con.execute("DELETE FROM documents WHERE collection=?", (self._name,))

    def trim(self, keep_last: int, keep_if: tuple[str, str] | None = None) -> None:
        """Drop all but the most recent ``keep_last`` rows (by insertion order).

        ``keep_if=(field, value)`` spares the rows whose JSON ``field`` equals ``value``: they are
        neither dropped nor counted.
        """
        spare, args = "", tuple[str, ...]()
        if keep_if is not None:
            spare, args = "AND json_extract(data, ?) IS NOT ?", (f"$.{keep_if[0]}", keep_if[1])
        with self._db._connect() as con:
            con.execute(
                f"DELETE FROM documents WHERE collection=? {spare} AND rowid NOT IN "
                f"(SELECT rowid FROM documents WHERE collection=? {spare} ORDER BY rowid DESC LIMIT ?)",
                (self._name, *args, self._name, *args, keep_last),
            )

    def count(self) -> int:
        with self._db._connect() as con:
            return con.execute(
                "SELECT COUNT(*) FROM documents WHERE collection=?", (self._name,)
            ).fetchone()[0]

    def is_empty(self) -> bool:
        return self.count() == 0


def as_collection(source: Collection | Database | str | Path, name: str) -> Collection:
    """A Collection from an existing one, or a fresh per-file SQLite DB (tests/CLI)."""
    if isinstance(source, Collection):
        return source
    if isinstance(source, Database):
        return source.collection(name)
    return Database(source).collection(name)
