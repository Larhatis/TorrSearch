from __future__ import annotations

import re
from dataclasses import dataclass, field

from torsearch.library.episodes import parse_episodes

# Delimiters and token patterns
_YEAR_RE = re.compile(r"\b(19\d\d|20\d\d)\b")
_YEAR_GAP_RE = re.compile(r"[\s._()\[\]]+")

_SEASON_EP_MARKER_RE = re.compile(
    r"\b(?:s\d{1,2}(?:[ ._-]*e\d{1,4})?|season[ ._-]*\d{1,2}|saison[ ._-]*\d{1,2})\b",
    re.IGNORECASE,
)

_RESOLUTION_PATTERNS = [
    ("2160p", re.compile(r"\b(2160p|4k|4klight|uhd)\b", re.IGNORECASE)),
    ("1080p", re.compile(r"\b(1080p|1080i)\b", re.IGNORECASE)),
    ("720p", re.compile(r"\b720p\b", re.IGNORECASE)),
    ("480p", re.compile(r"\b(480p|576p|sd)\b", re.IGNORECASE)),
]

_BANNED_SOURCES = [
    ("cam", re.compile(r"\b(cam|camrip|hdcam)\b", re.IGNORECASE)),
    ("ts", re.compile(r"\b(ts|telesync|hdts|pdvd)\b", re.IGNORECASE)),
    ("tc", re.compile(r"\b(tc|telecine|hdtc)\b", re.IGNORECASE)),
    ("screener", re.compile(r"\b(dvdscr|scr|screener)\b", re.IGNORECASE)),
]

_CLEAN_SOURCES = [
    ("bluray", re.compile(r"\b(bluray|bdrip|brrip)\b", re.IGNORECASE)),
    ("web-dl", re.compile(r"\b(web[-._]?dl)\b", re.IGNORECASE)),
    ("webrip", re.compile(r"\b(web[-._]?rip|web)\b", re.IGNORECASE)),
    ("hdtv", re.compile(r"\b(hdtv|pdtv|dsr)\b", re.IGNORECASE)),
    ("dvdrip", re.compile(r"\b(dvdrip|dvd)\b", re.IGNORECASE)),
]

_LANGUAGE_PATTERNS = [
    ("multi", re.compile(r"\b(multi(?:lang)?)\b", re.IGNORECASE)),
    ("vff", re.compile(r"\b(truefrench|vff|vfi|vf2)\b", re.IGNORECASE)),
    ("vfq", re.compile(r"\b(vfq)\b", re.IGNORECASE)),
    ("vf", re.compile(r"\b(french|vf|vof)\b", re.IGNORECASE)),
    ("vostfr", re.compile(r"\b(vost(?:[ ._-]?fr)?|subfrench)\b", re.IGNORECASE)),
    # A bare "FR" (uppercase only), unless it describes subtitles ("SUB.FR", "FR.SUBS").
    ("vf", re.compile(r"(?<!SUB[ ._-])(?<!SUBS[ ._-])(?<!ST[ ._-])\bFR\b(?![ ._-]*(?i:subs?)\b)")),
    ("vo", re.compile(r"\b(english|eng|vo)\b", re.IGNORECASE)),
]

_VFF_RE = re.compile(r"\b(truefrench|vff|vfi|vf2)\b", re.IGNORECASE)
# "MULTi" says nothing of the French dub; these do ("CA" in capitals: "MULTi.CA.1080p").
_VFQ_RE = re.compile(r"\bvfq\b|\bmulti\b.*\b(?-i:CA)\b", re.IGNORECASE)

_CODEC_PATTERNS = [
    ("h265", re.compile(r"\b(h[-._]?265)\b", re.IGNORECASE)),
    ("x265", re.compile(r"\b(x265|hevc)\b", re.IGNORECASE)),
    ("h264", re.compile(r"\b(h[-._]?264)\b", re.IGNORECASE)),
    ("x264", re.compile(r"\b(x264|avc)\b", re.IGNORECASE)),
    ("av1", re.compile(r"\b(av1)\b", re.IGNORECASE)),
    ("xvid", re.compile(r"\b(xvid|divx)\b", re.IGNORECASE)),
]

_EDITION_PATTERNS = [
    ("remux", re.compile(r"\b(remux)\b", re.IGNORECASE)),
    ("proper", re.compile(r"\b(proper)\b", re.IGNORECASE)),
    ("repack", re.compile(r"\b(repack)\b", re.IGNORECASE)),
    ("extended", re.compile(r"\b(extended)\b", re.IGNORECASE)),
]


# Dynamic range markers, in the order they are reported. "\bdv\b" never matches "DVDRip".
_HDR_PATTERNS = [
    ("DV", re.compile(r"\b(dv|dovi|dolby[ ._-]?vision)\b", re.IGNORECASE)),
    ("HDR10+", re.compile(r"\bhdr10(?:\+|plus)(?![a-z0-9])", re.IGNORECASE)),
    ("HDR", re.compile(r"\bhdr(?:10)?(?!\+|plus|[a-z0-9])", re.IGNORECASE)),
]
_TEN_BITS_RE = re.compile(r"\b10[ ._-]?bits?\b", re.IGNORECASE)
# Release group: the last "-GROUP" (brackets allowed) at the very end, before an extension.
_GROUP_RE = re.compile(r"-\s*\[?([A-Za-z0-9]+)\]?\s*(?:\.(?:mkv|mp4|avi))?$", re.IGNORECASE)


def find_year(text: str) -> re.Match[str] | None:
    """The release year in a name or a query, not a year that belongs to the title.

    A year opening the text is the title ("1917"); of two years in a row the second one is the
    release's ("Blade.Runner.2049.2017"). A range ("2001-2003") keeps its first year.
    """
    found = None
    for m in _YEAR_RE.finditer(text):
        if found is not None and not _YEAR_GAP_RE.fullmatch(text[found.end():m.start()]):
            break
        if m.start() > 0:
            found = m
    return found


def _find_label(patterns: list[tuple[str, re.Pattern[str]]], title: str,
                *origins: int) -> tuple[str | None, int | None]:
    """First label (and its position) searched from each origin in turn."""
    for origin in origins:
        for label, pat in patterns:
            m = pat.search(title, origin)
            if m:
                return label, m.start()
    return None, None


def _dynamic_range(title: str) -> tuple[str, ...]:
    return tuple(label for label, pat in _HDR_PATTERNS if pat.search(title))


@dataclass(frozen=True)
class ParsedRelease:
    raw_title: str
    clean_title: str
    year: int | None = None
    episodes: set[str] = field(default_factory=set)
    resolution: str = "unknown"
    source: str = "other"
    is_banned_source: bool = False
    language: str = "unknown"  # "vfq" also for a MULTi whose only French dub is the Quebec one
    vff: bool = False  # the name announces the dub from France (VFF, VF2, TRUEFRENCH)
    codec: str = "unknown"
    edition: str | None = None
    hdr: tuple[str, ...] = ()
    bit_depth: int | None = None
    group: str | None = None


def parse_release(raw_title: str) -> ParsedRelease:
    """Parse a torrent release title into structured metadata."""
    title_work = raw_title.strip()

    # 1. Episodes
    episodes = parse_episodes(title_work)

    # 2. Year, and where the title ends: a label before that point may be a word of the title
    # ("The French Dispatch", "Cam"), so labels are searched after it first,
    # then anywhere ("Movie.FRENCH.2019").
    year_match = find_year(title_work)
    year = int(year_match.group(1)) if year_match else None
    sm = _SEASON_EP_MARKER_RE.search(title_work)
    title_end = min((m.start() for m in (year_match, sm) if m and m.start() > 0), default=0)

    # 3. Resolution
    resolution, res_pos = _find_label(_RESOLUTION_PATTERNS, title_work, title_end, 0)

    # 4. Source & Banned check (anywhere but the very first word, which is a title)
    source, source_pos = _find_label(_BANNED_SOURCES, title_work, 1)
    is_banned = source is not None
    if not is_banned:
        source, source_pos = _find_label(_CLEAN_SOURCES, title_work, title_end, 0)

    # 5. Language, codec, edition
    language, lang_pos = _find_label(_LANGUAGE_PATTERNS, title_work, title_end, 0)
    vff = _VFF_RE.search(title_work, title_end) is not None
    if language == "multi" and not vff and _VFQ_RE.search(title_work, title_end):
        language = "vfq"
    codec, codec_pos = _find_label(_CODEC_PATTERNS, title_work, title_end, 0)
    edition, edition_pos = _find_label(_EDITION_PATTERNS, title_work, title_end, 0)

    # 6. Clean title extraction:
    # Delimiters that mark the end of the title:
    # Season/Episode marker, Year, Resolution, Source, Language, Codec, Edition
    delimiters = [pos for pos in (title_end, res_pos, source_pos, lang_pos, codec_pos, edition_pos) if pos]

    if delimiters:
        cutoff = min(delimiters)
        clean = title_work[:cutoff]
    else:
        # Fallback: remove group tag at end if preceded by dash
        if "-" in title_work:
            clean = title_work.rsplit("-", 1)[0]
        else:
            clean = title_work

    # Normalize clean title: replace dots, underscores, dashes with spaces
    clean = re.sub(r"[._\-+]+", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip().rstrip(" ([")  # "Title (2017)"

    return ParsedRelease(
        raw_title=raw_title,
        clean_title=clean,
        year=year,
        episodes=episodes,
        resolution=resolution or "unknown",
        source=source or "other",
        is_banned_source=is_banned,
        language=language or "unknown",
        vff=vff,
        codec=codec or "unknown",
        edition=edition,
        hdr=_dynamic_range(title_work),
        bit_depth=10 if _TEN_BITS_RE.search(title_work) else None,
        group=(m.group(1) if (m := _GROUP_RE.search(title_work)) else None),
    )
