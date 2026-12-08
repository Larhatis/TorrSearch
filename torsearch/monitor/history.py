from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from torsearch.db.database import Collection, as_collection


class MonitorRecord(BaseModel):
    search: str
    title: str
    source: str
    infohash: str | None = None
    download_url: str
    kind: str  # "grabbed" | "found"
    at: datetime


class MonitorHistory:
    def __init__(self, source: Collection | str | Path, max_records: int = 1000,
                 migrate_from: str | Path | None = None):
        self._c = as_collection(source, "monitor")
        self._max_records = max_records
        if migrate_from is not None:
            self._migrate(Path(migrate_from))

    def _migrate(self, path: Path) -> None:
        if not path.exists() or not self._c.is_empty():
            return
        try:
            items = json.loads(path.read_text())
        except (OSError, ValueError):
            return
        self._c.replace_all([(uuid.uuid4().hex, r) for r in items])

    def _all(self) -> list[MonitorRecord]:
        return [MonitorRecord.model_validate(d) for d in self._c.all()]

    def records(self) -> list[MonitorRecord]:
        return list(reversed(self._all()))

    def seen_keys(self, search_name: str) -> set[str]:
        return {
            r.infohash or r.download_url
            for r in self._all()
            if r.search == search_name and (r.infohash or r.download_url)
        }

    def seen_episodes(self, search_name: str) -> set[str]:
        from torsearch.library.episodes import parse_episodes
        from torsearch.parser.release import parse_release
        from torsearch.search.matcher import normalize_title

        out: set[str] = set()
        clean_search = parse_release(search_name).clean_title or search_name
        norm_search = normalize_title(clean_search)

        for r in self._all():
            if r.kind != "grabbed":
                continue
            if r.search == search_name:
                out |= parse_episodes(r.title)
                continue
            rel = parse_release(r.title)
            if rel.clean_title and normalize_title(rel.clean_title) == norm_search:
                out |= parse_episodes(r.title)
        return out

    def add(self, record: MonitorRecord) -> None:
        self._c.upsert(uuid.uuid4().hex, record.model_dump(mode="json"))
        if self._max_records:
            # Grabs are kept: for a free search they are the only "already sent" memory.
            self._c.trim(self._max_records, keep_if=("kind", "grabbed"))

    def remove_where(self, predicate) -> int:
        """Delete the records matching ``predicate``; returns how many were removed."""
        removed = 0
        for doc_id, data in self._c.items():
            if predicate(MonitorRecord.model_validate(data)):
                self._c.delete(doc_id)
                removed += 1
        return removed

    def clear(self) -> None:
        if hasattr(self._c, "clear"):
            self._c.clear()
        else:
            self._c.replace_all([])
