from __future__ import annotations

from datetime import datetime
from pathlib import Path

from torsearch.db.database import Collection, as_collection
from torsearch.models import WantedMovie


class MovieLibrary:
    def __init__(self, source: Collection | str | Path):
        self._c = as_collection(source, "movies")

    def list(self) -> list[WantedMovie]:
        return [WantedMovie.model_validate(d) for d in self._c.all()]

    def get(self, tmdb_id: int) -> WantedMovie | None:
        data = self._c.get(str(tmdb_id))
        return WantedMovie.model_validate(data) if data is not None else None

    def wanted(self) -> list[WantedMovie]:  # type: ignore[valid-type]  # `list` method shadows builtin
        return [m for m in self.list() if m.status == "wanted"]

    def add(self, movie: WantedMovie) -> bool:
        if self._c.get(str(movie.tmdb_id)) is not None:
            return False
        self._c.upsert(str(movie.tmdb_id), movie.model_dump(mode="json"))
        return True

    def remove(self, tmdb_id: int) -> None:
        self._c.delete(str(tmdb_id))

    def set_quality(self, tmdb_id: int, quality: str | None) -> None:
        movie = self.get(tmdb_id)
        if movie is not None:
            self._c.upsert(str(tmdb_id), movie.model_copy(update={"quality": quality}).model_dump(mode="json"))

    def mark_grabbed(self, tmdb_id: int, grabbed_title: str, at: datetime) -> None:
        data = self._c.get(str(tmdb_id))
        if data is None:
            return
        movie = WantedMovie.model_validate(data).model_copy(
            update={"status": "grabbed", "grabbed_title": grabbed_title, "grabbed_at": at}
        )
        self._c.upsert(str(tmdb_id), movie.model_dump(mode="json"))

    def unmark_grabbed(self, tmdb_id: int) -> None:
        data = self._c.get(str(tmdb_id))
        if data is None:
            return
        movie = WantedMovie.model_validate(data).model_copy(
            update={"status": "wanted", "grabbed_title": None, "grabbed_at": None}
        )
        self._c.upsert(str(tmdb_id), movie.model_dump(mode="json"))
