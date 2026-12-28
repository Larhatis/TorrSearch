from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum

from pydantic import BaseModel, Field, computed_field


def as_utc(when: datetime) -> datetime:
    """``when``, read as UTC if it names no zone (dates stored by old versions)."""
    return when if when.tzinfo else when.replace(tzinfo=UTC)


class Category(str, Enum):
    ALL = "all"
    MOVIES = "movies"
    TV = "tv"
    ANIME = "anime"
    OTHER = "other"


class SearchResult(BaseModel):
    title: str
    size: int
    seeders: int
    leechers: int
    source: str
    category: Category
    download_url: str
    info_url: str | None = None
    publish_date: datetime | None = None
    infohash: str | None = None


class MediaResult(BaseModel):
    tmdb_id: int
    media_type: str  # "movie" | "tv"
    title: str
    original_title: str | None = None
    year: str | None = None
    released: str | None = None  # ISO date, in lists only
    overview: str = ""
    poster_path: str | None = None
    rating: float | None = None  # out of 10
    votes: int = 0
    # Known by get_details only:
    runtime: int | None = None  # minutes; of one episode for a series
    trailer_url: str | None = None
    platforms: list[str] | None = None  # French subscription or free services; None: TMDB did not say

    @computed_field
    @property
    def poster_url(self) -> str | None:
        if not self.poster_path:
            return None
        return f"https://image.tmdb.org/t/p/w342{self.poster_path}"

    @property
    def rating_label(self) -> str | None:
        return f"{self.rating:.1f}".replace(".", ",") if self.rating else None

    @property
    def runtime_label(self) -> str | None:
        if not self.runtime:
            return None
        hours, minutes = divmod(self.runtime, 60)
        label = f"{hours} h {minutes:02d}" if hours else f"{minutes} min"
        return f"{label} par episode" if self.media_type == "tv" else label


class WantedMovie(BaseModel):
    tmdb_id: int
    title: str
    original_title: str | None = None
    year: str | None = None
    poster_path: str | None = None
    status: str = "wanted"  # "wanted" | "grabbed"
    added_at: datetime
    grabbed_at: datetime | None = None
    grabbed_title: str | None = None
    quality: str | None = None  # chosen for this movie; None = the general profile

    @computed_field
    @property
    def poster_url(self) -> str | None:
        if not self.poster_path:
            return None
        return f"https://image.tmdb.org/t/p/w342{self.poster_path}"


class WantedSeries(BaseModel):
    tmdb_id: int
    title: str
    original_title: str | None = None
    year: str | None = None
    poster_path: str | None = None
    added_at: datetime
    grabbed: list[str] = Field(default_factory=list)
    # Episodes the user chose not to fetch: always out of the hunt, unlike ``grabbed``, which the
    # surveillance corrects itself (deleted from Jellyfin, purged torrent).
    skipped: list[str] = Field(default_factory=list)
    quality: str | None = None  # chosen for this series; None = the general profile
    folder: str | None = None  # Transmission path of the series folder, chosen once (library/series_folder.py)

    @computed_field
    @property
    def poster_url(self) -> str | None:
        if not self.poster_path:
            return None
        return f"https://image.tmdb.org/t/p/w342{self.poster_path}"


class EpisodeInfo(BaseModel):
    season_number: int
    episode_number: int
    code: str
    name: str = ""
    air_date: str | None = None
    overview: str = ""


class SeasonInfo(BaseModel):
    season_number: int
    name: str = ""
    overview: str = ""
    poster_path: str | None = None
    episode_count: int = 0
    episodes: list[EpisodeInfo] = Field(default_factory=list)

    @computed_field
    @property
    def season_tag(self) -> str:
        return f"S{self.season_number:02d}"

    @computed_field
    @property
    def poster_url(self) -> str | None:
        if not self.poster_path:
            return None
        return f"https://image.tmdb.org/t/p/w342{self.poster_path}"
