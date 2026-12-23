"""Watched movies and seasons that could be deleted to make room (chantier 21).

Jellyfin says what was watched and by whom, Transmission holds the files. The two are joined by
path, never by title, since this deletes data.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from torsearch.jellyfin.client import LibraryFile, WatchReport
from torsearch.library.series_folder import map_library_path
from torsearch.transmission.client import TorrentInfo


@dataclass
class WatchedWork:
    key: str  # "movie:<item id>" or "season:<series id>:<number>"; several joined by "+"
    title: str
    scope: str  # year of the movie, or "Saison N"
    tmdb_ids: set[str]
    size: int
    viewers: list[str]  # saw all of it
    unfinished: list[str]  # started it only
    last_watched: str  # dd/mm/yyyy, "" when unknown
    torrents: list[TorrentInfo]
    episodes: set[str]  # S01E02 keys; empty for a movie
    blocked: str | None = None  # why it cannot be deleted from here

    @property
    def kind(self) -> str:
        return self.key.split(":", 1)[0]

    @property
    def size_formatted(self) -> str:
        return f"{self.size / 1024**3:.1f} Go"


def holds(torrent: TorrentInfo, path: str) -> bool:
    """Whether ``path`` (seen by Jellyfin) is the torrent's file, or a file inside its folder."""
    parts = path.split("/")
    return any(
        part == torrent.name and map_library_path("/".join(parts[: i + 1]), torrent.download_dir) is not None
        for i, part in enumerate(parts) if part
    )


def _work_key(f: LibraryFile) -> str:
    return f"movie:{f.id}" if f.kind == "movie" else f"season:{f.series_id}:{f.season}"


def _episode_keys(f: LibraryFile) -> set[str]:
    if f.season is None or f.episode is None:
        return set()
    return {f"S{f.season:02d}E{n:02d}" for n in range(f.episode, max(f.episode, f.episode_end or 0) + 1)}


def _day(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return ""


def build_watched(report: WatchReport, torrents: list[TorrentInfo]) -> list[WatchedWork]:
    """Movies, and seasons whose every episode was seen by one same person, biggest first."""
    by_name: dict[str, list[TorrentInfo]] = defaultdict(list)
    for t in torrents:
        by_name[t.name].append(t)
    works: dict[str, list[LibraryFile]] = defaultdict(list)
    file_torrents: dict[str, dict[int, TorrentInfo]] = {}
    orphans: set[str] = set()  # files with a version no torrent holds
    held: dict[int, set[str]] = defaultdict(set)  # torrent -> every work it holds, watched or not
    for f in report.files:
        works[_work_key(f)].append(f)
        found: dict[int, TorrentInfo] = {}
        for path in f.paths:
            owners = [t for part in set(path.split("/")) for t in by_name.get(part, ()) if holds(t, path)]
            if not owners:
                orphans.add(f.id)
            for t in owners:
                found[t.id] = t
                held[t.id].add(_work_key(f))
        if not f.paths:
            orphans.add(f.id)
        file_torrents[f.id] = found

    result = []
    for keys in _groups(works, held):
        merged = _build(keys, works, report, file_torrents, held, orphans) if len(keys) > 1 else None
        candidates = [merged] if merged else [_build([k], works, report, file_torrents, held, orphans) for k in keys]
        result += [w for w in candidates if w is not None]
    return sorted(result, key=lambda w: (-w.size, w.title))


def _groups(works: dict[str, list[LibraryFile]], held: dict[int, set[str]]) -> list[list[str]]:
    """Works tied together by a torrent holding several of them (complete series, trilogy)."""
    group = {key: {key} for key in works}
    for keys in held.values():
        joined = set().union(*(group[k] for k in keys))
        for k in joined:
            group[k] = joined
    return [sorted(g) for g in {id(g): g for g in group.values()}.values()]


def _build(keys: list[str], works, report: WatchReport, file_torrents, held, orphans) -> WatchedWork | None:
    """One line for these works; None when nobody saw all of them or they do not read as one line."""
    files = [f for key in keys for f in works[key]]
    first = files[0]
    is_season = first.kind == "episode"
    if is_season and (any(f.season is None for f in files) or len({f.series_id for f in files}) > 1):
        return None
    if any(f.kind != first.kind for f in files):
        return None
    ids = {f.id for f in files}
    viewers = sorted(name for name, seen in report.played.items() if ids <= seen.keys())
    if not viewers:
        return None
    touched = {name for name, seen in report.played.items() if ids & seen.keys()}
    touched |= {name for name, items in report.started.items() if ids & items}
    used = {tid: t for f in files for tid, t in file_torrents[f.id].items()}
    blocked = None
    if ids & orphans:
        blocked = "pas de torrent dans Transmission pour tous ses fichiers : a supprimer dans Jellyfin"
    elif any(not held[tid] <= set(keys) for tid in used):
        blocked = "son torrent contient aussi un autre film ou une autre saison, pas encore vu"
    elif any(t.percent < 100.0 for t in used.values()):
        blocked = "son torrent est encore en telechargement"
    if is_season:
        seasons = sorted({f.season for f in files if f.season is not None})
        title = first.name
        scope = f"Saison{'s' if len(seasons) > 1 else ''} {', '.join(map(str, seasons))}"
    else:
        title = " + ".join(sorted(f.name for f in files))
        scope = str(first.year or "") if len(files) == 1 else ""
    return WatchedWork(
        key="+".join(keys), title=title, scope=scope, tmdb_ids={f.tmdb_id for f in files if f.tmdb_id},
        size=sum(f.size for f in files), viewers=viewers, unfinished=sorted(touched - set(viewers)),
        last_watched=_day(max(report.played[name][i] for name in viewers for i in ids)),
        torrents=list(used.values()), episodes=set().union(*(_episode_keys(f) for f in files)),
        blocked=blocked,
    )
