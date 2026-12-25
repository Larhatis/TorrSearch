from __future__ import annotations

import os
import re
from enum import Enum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from torsearch.models import Category


class AuthMode(str, Enum):
    QUERY = "query"
    BEARER = "bearer"


class IndexerConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    type: str = "torznab"
    url: str
    api_key: str = ""
    auth: AuthMode = AuthMode.QUERY
    enabled: bool = True
    categories: dict[str, list[int]] = Field(default_factory=dict)


class TransmissionConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    host: str = "localhost"
    port: int = 9091
    username: str = ""
    password: str = ""
    https: bool = False


class SearchConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    timeout_seconds: float = 10.0
    min_interval_seconds: float = Field(default=2.0, ge=0, le=60)


class SavedSearch(BaseModel):
    model_config = ConfigDict(frozen=True)
    name: str
    query: str
    category: Category = Category.ALL
    min_seeders: int = 0
    min_size: int | None = None
    max_size: int | None = None
    qualities: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    mode: str = "auto"
    enabled: bool = True


class MonitorConfig(BaseModel):
    model_config = ConfigDict(frozen=True)
    enabled: bool = False
    interval_minutes: int = 30
    regrab_hours: int = 48
    stalled_hours: int = 2


class NotificationChannel(BaseModel):
    model_config = ConfigDict(frozen=True)
    name: str
    type: str  # discord | ntfy | telegram | webhook
    url: str = ""
    token: str = ""
    chat_id: str = ""
    enabled: bool = True


class MetadataConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    tmdb_api_key: str = ""


QUALITIES = ("2160p", "1080p", "720p", "480p")  # best first


class LibraryConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    qualities: list[str] = Field(default_factory=lambda: ["2160p", "1080p"])
    min_seeders: int = 1
    upgrades: bool = False
    # Size caps in GB (0 = no limit); season packs are judged per episode.
    max_movie_gb: float = Field(default=0.0, ge=0, le=10000, allow_inf_nan=False)
    max_episode_gb: float = Field(default=0.0, ge=0, le=10000, allow_inf_nan=False)
    # Free space (GB) an automatic send must leave on its disk; 0 disables the check.
    min_free_gb: float = Field(default=50.0, ge=0, le=100000, allow_inf_nan=False)
    accept_vostfr: bool = True
    # Words (or short phrases) that reject a release, e.g. "stv", "hc sub".
    exclude_words: list[str] = Field(default_factory=list)

    def for_quality(self, quality: str | None) -> LibraryConfig:
        """The profile of a work whose quality was chosen: that one only, and no upgrade (the
        copies we already have, in whatever quality, are not fetched again)."""
        if not quality:
            return self
        return self.model_copy(update={"qualities": [quality], "upgrades": False})

    @property
    def max_movie_size(self) -> int | None:
        return int(self.max_movie_gb * 1e9) if self.max_movie_gb else None

    @property
    def max_episode_size(self) -> int | None:
        return int(self.max_episode_gb * 1e9) if self.max_episode_gb else None

    @property
    def min_free_bytes(self) -> int:
        return int(self.min_free_gb * 1e9)


class JellyfinConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str = ""
    api_key: str = ""


class PathsConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    by_category: dict[str, str] = Field(default_factory=dict)

    def for_category(self, category: Category) -> str | None:
        return self.by_category.get(category.value) or None


class Config(BaseModel):
    model_config = ConfigDict(frozen=True)

    transmission: TransmissionConfig = Field(default_factory=TransmissionConfig)
    search: SearchConfig = Field(default_factory=SearchConfig)
    indexers: list[IndexerConfig] = Field(default_factory=list)
    saved_searches: list[SavedSearch] = Field(default_factory=list)
    monitor: MonitorConfig = Field(default_factory=MonitorConfig)
    notifications: list[NotificationChannel] = Field(default_factory=list)
    metadata: MetadataConfig = Field(default_factory=MetadataConfig)
    library: LibraryConfig = Field(default_factory=LibraryConfig)
    jellyfin: JellyfinConfig = Field(default_factory=JellyfinConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)


_ENV_PATTERN = re.compile(r"\$\{([^}]+)\}")


def _interpolate(value):
    if isinstance(value, str):
        return _ENV_PATTERN.sub(lambda m: os.environ.get(m.group(1), ""), value)
    if isinstance(value, list):
        return [_interpolate(v) for v in value]
    if isinstance(value, dict):
        return {k: _interpolate(v) for k, v in value.items()}
    return value


def load_config(path: str | Path) -> Config:
    raw = yaml.safe_load(Path(path).read_text()) or {}
    raw = _interpolate(raw)
    return Config(**raw)
