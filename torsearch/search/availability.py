"""What the trackers offer for a work, one line per quality, to choose from when following it."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from torsearch.config import QUALITIES, LibraryConfig
from torsearch.library.episodes import parse_episodes
from torsearch.models import SearchResult
from torsearch.parser.release import parse_release
from torsearch.search.decision import ReleaseRules, select_best_movie_release, select_series_releases

QUALITY_LABELS = {"2160p": "4K"}
_ONLY_IF_FOUND = "480p"


def quality_label(quality: str) -> str:
    return QUALITY_LABELS.get(quality, quality)


@dataclass(frozen=True)
class QualityOption:
    quality: str
    release: SearchResult | None = None  # best one; for a series, the best of those covering it
    size: int = 0  # bytes: the movie, or the average episode
    episodes: int = 0  # series: aired episodes found
    too_large: bool = False  # found, but only above the size cap

    @property
    def label(self) -> str:
        return quality_label(self.quality)

    @property
    def language(self) -> str:
        return parse_release(self.release.title).language if self.release is not None else ""


def _shown(options: list[QualityOption]) -> list[QualityOption]:
    return [o for o in options if o.quality != _ONLY_IF_FOUND or o.release is not None]


def unknown_options() -> list[QualityOption]:
    """The qualities one can still choose when nothing is known of what exists."""
    return _shown([QualityOption(q) for q in QUALITIES])


def movie_options(results: list[SearchResult], title: str, original_title: str | None, year: str | None,
                  profile: LibraryConfig, blacklist: Any) -> list[QualityOption]:
    """The release the surveillance would pick in each quality, whatever the general profile wants."""
    films = [r for r in results if not parse_episodes(r.title)]

    def best(quality: str, max_size: int | None) -> SearchResult | None:
        return select_best_movie_release(
            films, target_title=title, target_original_title=original_title, target_year=year,
            qualities=[quality], min_seeders=profile.min_seeders, blacklist=blacklist, max_size=max_size,
            rules=ReleaseRules.from_profile(profile),
        )

    options = []
    for quality in QUALITIES:
        release = best(quality, profile.max_movie_size)
        too_large = release is None and profile.max_movie_size is not None and best(quality, None) is not None
        options.append(QualityOption(quality, release, release.size if release else 0, too_large=too_large))
    return _shown(options)


def series_options(results: list[SearchResult], title: str, original_title: str | None, year: str | None,
                   aired: set[str], profile: LibraryConfig, blacklist: Any) -> list[QualityOption]:
    """How much of the series exists in each quality (``aired``: its episodes out so far)."""

    def picks(quality: str, max_size: int | None) -> list[tuple[SearchResult, set[str]]]:
        return select_series_releases(
            results, target_title=title, target_original_title=original_title, target_year=year,
            missing_episodes=aired, qualities=[quality], min_seeders=profile.min_seeders, blacklist=blacklist,
            max_episode_size=max_size, rules=ReleaseRules.from_profile(profile),
        )

    options = []
    for quality in QUALITIES:
        found = picks(quality, profile.max_episode_size)
        episodes = len(set().union(*(covered for _, covered in found)))
        options.append(QualityOption(
            quality, found[0][0] if found else None,
            size=sum(r.size for r, _ in found) // episodes if episodes else 0, episodes=episodes,
            too_large=not found and profile.max_episode_size is not None and bool(picks(quality, None)),
        ))
    return _shown(options)
