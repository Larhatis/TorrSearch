"""What following a series means: all of it, only what comes next, or some seasons."""
from __future__ import annotations

from collections.abc import Collection
from datetime import date

from torsearch.models import SeasonInfo


def skipped_for(mode: str, seasons: list[SeasonInfo], chosen: Collection[int], today: date) -> list[str] | None:
    """Episodes to leave out of the hunt (``WantedSeries.skipped``); ``None`` when the choice
    cannot be honoured: whatever TMDB failed to list would be downloaded."""
    if mode == "all":
        return []
    if not seasons or any(s.episode_count and not s.episodes for s in seasons):
        return None
    if mode == "upcoming":
        return [e.code for s in seasons for e in s.episodes if e.air_date and e.air_date < today.isoformat()]
    if mode == "seasons" and set(chosen) & {s.season_number for s in seasons}:
        # The tag too: TMDB may add an episode to a left-out season later.
        return [key for s in seasons if s.season_number not in chosen
                for key in (s.season_tag, *(e.code for e in s.episodes))]
    return None
