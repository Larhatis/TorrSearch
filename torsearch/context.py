from __future__ import annotations

import os

from torsearch.config import Config, MetadataConfig
from torsearch.indexers.registry import build_indexers
from torsearch.indexers.throttle import TrackerThrottle
from torsearch.jellyfin.client import JellyfinClient
from torsearch.metadata.tmdb import TmdbClient
from torsearch.search.outages import TrackerOutages
from torsearch.search.service import SearchService
from torsearch.settings.store import SettingsStore
from torsearch.transmission.client import TransmissionClient


class AppContext:
    def __init__(self, store: SettingsStore, outages: TrackerOutages | None = None):
        self._store = store
        self._config = store.load()
        self._throttles: dict[str, TrackerThrottle] = {}
        self._outages = outages if outages is not None else TrackerOutages()
        self._rebuild()

    @property
    def config(self) -> Config:
        return self._config

    @property
    def search_service(self) -> SearchService:
        return self._search_service

    @property
    def tracker_outages(self) -> TrackerOutages:
        return self._outages

    @property
    def transmission(self) -> TransmissionClient:
        return self._transmission

    @property
    def tmdb(self) -> TmdbClient:
        return self._tmdb

    @property
    def jellyfin(self) -> JellyfinClient:
        return self._jellyfin

    def _rebuild(self) -> None:
        indexers = build_indexers(self._config)
        self._search_service = SearchService(
            indexers,
            timeout=self._config.search.timeout_seconds,
            throttles=self._throttles,
            min_interval=self._config.search.min_interval_seconds,
            outages=self._outages,
        )
        self._transmission = TransmissionClient(self._config.transmission)
        self._tmdb = TmdbClient(self._effective_metadata())
        self._jellyfin = JellyfinClient(self._config.jellyfin)

    def _effective_metadata(self) -> MetadataConfig:
        """Stored TMDB key first; else fall back to TMDB_API_KEY (never persisted)."""
        if self._config.metadata.tmdb_api_key:
            return self._config.metadata
        return MetadataConfig(tmdb_api_key=os.environ.get("TMDB_API_KEY", ""))

    def reload(self) -> None:
        """Read the settings again: the database was replaced (restored backup)."""
        self._config = self._store.load()
        self._rebuild()

    def update_settings(self, new_config: Config) -> None:
        self._store.save(new_config)
        self._config = new_config
        self._rebuild()
