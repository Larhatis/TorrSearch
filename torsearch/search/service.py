from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from torsearch.indexers.base import Indexer, RateLimited
from torsearch.indexers.throttle import TrackerThrottle
from torsearch.models import Category, SearchResult
from torsearch.search.outages import TrackerOutages
from torsearch.search.relevance import compute_relevance

logger = logging.getLogger(__name__)

_OLDEST = datetime.min.replace(tzinfo=UTC)


class SearchService:
    def __init__(
        self,
        indexers: list[Indexer],
        timeout: float = 10.0,
        throttles: dict[str, TrackerThrottle] | None = None,
        min_interval: float = 2.0,
        outages: TrackerOutages | None = None,
    ):
        self._indexers = indexers
        self._timeout = timeout
        self._outages = outages  # shared with the AppContext, like the throttles
        # Shared with the AppContext so spacing and 429 pauses survive settings changes.
        self._throttles = throttles
        if throttles is not None:
            for ix in indexers:
                throttle = throttles.setdefault(ix.name, TrackerThrottle(min_interval))
                throttle.min_interval = min_interval

    @property
    def indexers(self) -> list[Indexer]:
        return self._indexers

    def available(self) -> bool:
        """Whether at least one active tracker is not paused (HTTP 429)."""
        return any(
            ix.enabled and not (self._throttles is not None and ix.name in self._throttles
                                and self._throttles[ix.name].is_blocked())
            for ix in self._indexers
        )

    def all_down(self) -> bool:
        """Whether every active tracker failed its last request (nothing could be found)."""
        active = [ix for ix in self._indexers if ix.enabled]
        return bool(active) and self._outages is not None and all(
            self._outages.since(ix.name) is not None for ix in active
        )

    def unreachable(self) -> bool:
        """Whether no active tracker can answer: each one is paused or failed its last request."""
        return all(
            (self._throttles is not None and ix.name in self._throttles and self._throttles[ix.name].is_blocked())
            or (self._outages is not None and self._outages.since(ix.name) is not None)
            for ix in self._indexers if ix.enabled
        )

    async def search(self, query: str, category: Category = Category.ALL,
                     only: frozenset[str] | None = None) -> list[SearchResult]:
        deduped = await self._gather(query, category, only)
        if query.strip():
            deduped.sort(key=lambda r: (compute_relevance(r, query), r.seeders), reverse=True)
        else:
            deduped.sort(key=lambda r: r.seeders, reverse=True)
        return deduped

    async def recent(self, category: Category = Category.ALL) -> list[SearchResult]:
        """Latest releases of every tracker (Torznab search without text = RSS feed)."""
        deduped = await self._gather("", category)
        deduped.sort(key=lambda r: r.publish_date or _OLDEST, reverse=True)
        return deduped

    async def _gather(self, query: str, category: Category,
                      only: frozenset[str] | None = None) -> list[SearchResult]:
        active = [ix for ix in self._indexers if ix.enabled and (only is None or ix.name in only)]
        results_lists = await asyncio.gather(*(self._search_one(ix, query, category) for ix in active))
        merged = [r for lst in results_lists for r in lst]
        return self._dedupe(merged)

    async def _search_one(
        self, indexer: Indexer, query: str, category: Category
    ) -> list[SearchResult]:
        throttle = self._throttles.get(indexer.name) if self._throttles is not None else None
        if throttle is None:
            return await self._query(indexer, query, category)
        if throttle.is_blocked():
            logger.info("Tracker %s en pause (limite de requetes), ignore.", indexer.name)
            return []
        # The wait in the throttle queue is not counted in the request timeout.
        async with throttle:
            if throttle.is_blocked():  # paused by a 429 while we were queued
                return []
            try:
                return await self._query(indexer, query, category, reraise_limit=True)
            except RateLimited as exc:
                throttle.block(exc.retry_after)
                logger.warning(
                    "Tracker %s : limite de requetes atteinte (HTTP 429), pause de %d min.",
                    indexer.name, round(exc.retry_after / 60),
                )
                return []

    async def _query(
        self, indexer: Indexer, query: str, category: Category, reraise_limit: bool = False
    ) -> list[SearchResult]:
        try:
            results = await asyncio.wait_for(indexer.search(query, category), timeout=self._timeout)
        except RateLimited:  # the tracker answered: busy, not down
            if reraise_limit:
                raise
            logger.warning("Search on %s failed: rate limited", indexer.name)
            return []
        except Exception as exc:  # resilience: one tracker must not break the search
            logger.warning("Search on %s failed: %s", indexer.name, exc)
            if self._outages is not None:
                self._outages.failed(indexer.name, str(exc) or type(exc).__name__, datetime.now(UTC))
            return []
        if self._outages is not None:
            self._outages.succeeded(indexer.name)
        return results

    @staticmethod
    def _dedupe(results: list[SearchResult]) -> list[SearchResult]:
        best: dict[str, SearchResult] = {}
        for r in results:
            key = r.infohash.lower() if r.infohash else f"{r.title.lower()}|{r.size}"
            existing = best.get(key)
            if existing is None or r.seeders > existing.seeders:
                best[key] = r
        return list(best.values())


def title_queries(title: str, original_title: str | None, year: str | None = None) -> list[str]:
    """What to search for a work: its French title, then the original one when it differs."""
    queries = [f"{title.strip()} {year or ''}".strip()]
    if original_title and original_title.strip():
        original = f"{original_title.strip()} {year or ''}".strip()
        if original != queries[0]:
            queries.append(original)
    return queries


async def search_all(search_service, queries: list[str], category: Category,
                      only: frozenset[str] | None = None) -> list[SearchResult]:
    """Run each query (e.g. French + original title) and merge the results."""
    all_results: list[SearchResult] = []
    seen_keys: set[str] = set()
    for q in queries:
        try:
            if only is None:
                res = await search_service.search(q, category)
            else:
                res = await search_service.search(q, category, only=only)
        except Exception as exc:
            logger.warning("Search '%s' failed: %s", q, exc)
            continue
        for r in res:
            key = r.infohash or r.download_url
            if key not in seen_keys:
                seen_keys.add(key)
                all_results.append(r)
    return all_results
