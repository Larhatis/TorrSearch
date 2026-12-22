from __future__ import annotations

import re
import unicodedata

from torsearch.parser.release import ParsedRelease

_ARTICLES_RE = re.compile(r"^(the|le|la|les|l|un|une|des)\s+", re.IGNORECASE)


# NFKD leaves these letters alone.
_LIGATURES = str.maketrans({"œ": "oe", "Œ": "Oe", "æ": "ae", "Æ": "Ae"})
_AND_RE = re.compile(r"(?<= )(?:&|et)(?= )")


def normalize_title(title: str) -> str:
    """Normalize a title for strict comparison: strip accents, punctuation and excess spaces."""
    if not title:
        return ""
    title = title.translate(_LIGATURES).replace("&", " & ")
    # Strip accents / diacritics
    nfkd = unicodedata.normalize("NFKD", title)
    no_accents = "".join(c for c in nfkd if not unicodedata.combining(c))
    # Replace punctuation and special chars with space
    clean = re.sub(r"[._\-+':;!?/\\()\[\]]+", " ", no_accents)
    # Lowercase and collapse spaces
    norm = re.sub(r"\s+", " ", clean).strip().lower()
    # "&", "et" and "and" are one word, except first ("E.T." may be written "ET").
    return _AND_RE.sub("and", norm)


_YEAR_WORD_RE = re.compile(r"^(19|20)\d\d$")


def matches_query(title: str, query: str) -> bool:
    """Whether every word of a free-text query appears in a release title.

    A year in the query ("Lanterns 2026") is optional, since episode releases rarely carry
    one; but a release carrying another year is a different work.
    """
    words = normalize_title(query).split()
    if not words:
        return False
    title_words = set(normalize_title(title).split())
    for w in words:
        if w in title_words:
            continue
        if _YEAR_WORD_RE.match(w) and not any(_YEAR_WORD_RE.match(t) for t in title_words):
            continue
        return False
    return True


def strip_articles(norm_title: str) -> str:
    return _ARTICLES_RE.sub("", norm_title).strip()


_strip_articles = strip_articles


def _alnum_only(norm_title: str) -> str:
    """Letters and digits, without "and": releases often drop it ("Deadpool.Wolverine")."""
    return re.sub(r"[^a-z0-9]", "", norm_title.replace(" and ", " "))


def match_media_title(
    release: ParsedRelease,
    target_title: str,
    target_original_title: str | None = None,
    target_year: str | int | None = None,
    is_series: bool = False,
) -> bool:
    """Check if a parsed release strictly matches a desired media target."""
    release_norm = normalize_title(release.clean_title)
    if not release_norm:
        return False

    release_alnum = _alnum_only(release_norm)
    release_no_art = _strip_articles(release_norm)
    # No release year ("Wonder.Woman.1984.MULTi"): the one read belongs to the title.
    with_year = f"{release_norm} {release.year}" if release.year else None

    targets = [target_title]
    if target_original_title and target_original_title.strip():
        targets.append(target_original_title)

    title_matched = False
    for tgt in targets:
        tgt_norm = normalize_title(tgt)
        if not tgt_norm:
            continue
        if tgt_norm == with_year:
            return True
        if release_norm == tgt_norm:
            title_matched = True
            break
        if release_no_art == _strip_articles(tgt_norm):
            title_matched = True
            break
        if release_alnum == _alnum_only(tgt_norm):
            title_matched = True
            break

    if not title_matched:
        return False

    # Check year if available on both sides
    if target_year is not None and release.year is not None:
        try:
            ty = int(str(target_year)[:4])
        except ValueError:
            return True
        if is_series:
            # Older than the show: another one of the same name (Shogun 1980 for Shogun 2024).
            # Later is fine, releases often carry the season's year.
            return release.year >= ty - 1
        return abs(release.year - ty) <= 1

    return True
