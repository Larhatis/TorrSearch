"""Neutral bases for the fakes: every method the app calls, answering "nothing".

A test's fake only overrides what it is about; when a client gains a method, add it here.
"""
from __future__ import annotations


class CtxBase:
    def update_settings(self, config):
        self.config = config


class SearchBase:
    indexers = ()

    def available(self):
        return True

    def all_down(self):
        return False

    def unreachable(self):
        return False

    async def search(self, query, category=None, only=None):
        return []

    async def recent(self):
        return []


class TransmissionBase:
    async def list_torrents(self):
        return []

    async def free_space(self, path=None):
        return None

    async def port_open(self):
        return None


class JellyfinBase:
    enabled = True
    base_url = ""

    async def owned(self):
        return {}

    async def owned_or_none(self):
        try:
            return await self.owned()
        except Exception:
            return None

    async def items_or_none(self):
        """The items ``owned`` stands for."""
        from torsearch.jellyfin.client import JellyfinItem

        try:
            owned = await self.owned()
        except Exception:
            return None
        return [JellyfinItem(id=item_id, name="", media_type=key.split(":")[0], tmdb_id=key.split(":")[1])
                for key, item_id in owned.items()]

    async def episodes(self, item_id):
        return set()

    async def episodes_or_none(self, item_id):
        try:
            return await self.episodes(item_id)
        except Exception:
            return None

    async def find_matching(self, query):
        return None

    async def find_matches(self, query, limit=6):
        one = await self.find_matching(query)
        return [one] if one is not None else []

    async def series_paths(self, tmdb_id):
        return None

    async def series_list(self):
        return None

    async def watched(self):
        from torsearch.jellyfin.client import WatchReport

        return WatchReport(files=[])

    async def movie_files(self):
        return []

    async def library_folders(self):
        return []

    async def refresh(self):
        return True


class TmdbBase:
    enabled = True

    async def episodes(self, tv_id):
        return set()

    async def air_dates(self, tv_id):
        return dict.fromkeys(await self.episodes(tv_id))

    async def moved_episodes(self, tv_id):
        return {}

    async def get_details(self, media_type, tmdb_id):
        return None
