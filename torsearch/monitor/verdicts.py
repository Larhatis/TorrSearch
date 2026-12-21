"""What the last pass found for each watched work, and why nothing was sent.

Written by the movie and series cycles, shown on the Surveillance cards and detail pages.
Kept in the database: the NAS restarts every day.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from torsearch.db.database import Collection
from torsearch.models import SearchResult

MAX_REFUSED = 10

REASON_LABELS = {
    "low_seeders": "pas assez de sources",
    "too_large": "trop gros",
    "too_large_episode": "trop gros par episode",
    "blacklisted": "liste noire",
    "vostfr_refused": "VOSTFR refuse",
    "title_mismatch": "autre titre",
    "unsupported_language:vo": "VO seule",
    "unknown_language": "langue non indiquee",
    "not_episode": "pas un episode",
    "already_have": "episodes deja la",
}

BLOCK_LABELS = {
    "disk": "disque plein",
    "jellyfin": "Jellyfin injoignable",
    "transmission": "Transmission injoignable",
    "trackers": "trackers injoignables",
}

_OTHER_WORK = REASON_LABELS["title_mismatch"]
_OUTAGES = ("jellyfin", "transmission")  # cleared as soon as the work is handled again


def reason_label(code: str) -> str:
    """French label of a rejection code from ``explain_rejections``."""
    if code in REASON_LABELS:
        return REASON_LABELS[code]
    kind, _, arg = code.partition(":")
    if kind == "excluded_word":
        return f"mot exclu {arg}"
    if kind == "unsupported_quality":
        return f"qualite {arg} hors profil"
    if kind == "banned_source":
        return f"source {arg.upper()}"
    if kind == "unsupported_language":
        return f"langue {arg}"
    return code


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' if n > 1 else ''}"


@dataclass
class Verdict:
    at: datetime | None = None
    results: int = 0
    chosen: list[str] = field(default_factory=list)
    sent: list[str] = field(default_factory=list)
    reasons: dict[str, int] = field(default_factory=dict)
    refused: list[tuple[str, str]] = field(default_factory=list)
    blocked: str | None = None
    blocked_at: datetime | None = None

    @property
    def summary(self) -> str:
        if self.sent:
            n, s = len(self.sent), "s" if len(self.sent) > 1 else ""
            failed = len(self.chosen) - len(self.sent)
            outcome = "reportee" if self.blocked == "disk" else "en echec"
            tail = f", {failed} {outcome}" if failed > 0 else ""
            return f"{_plural(self.results, 'resultat')}, {n} release{s} envoyee{s}{tail}"
        if self.results == 0:
            if self.blocked == "trackers":
                return "trackers injoignables"
            return "aucun resultat sur les trackers"
        if self.chosen:
            failure = "envoi reporte" if self.blocked == "disk" else "envoi a Transmission echoue"
            return f"{_plural(self.results, 'resultat')}, {failure}"
        return f"{_plural(self.results, 'resultat')}, aucun retenu"

    @property
    def top_reasons(self) -> list[tuple[str, int]]:
        return sorted(self.reasons.items(), key=lambda item: -item[1])[:3]

    @property
    def blocked_label(self) -> str:
        return BLOCK_LABELS.get(self.blocked or "", self.blocked or "")


def _load(data: dict) -> Verdict:
    def when(value: str | None) -> datetime | None:
        return datetime.fromisoformat(value) if value else None

    return Verdict(
        at=when(data.get("at")), results=data.get("results", 0), chosen=list(data.get("chosen", [])),
        sent=list(data.get("sent", [])), reasons=dict(data.get("reasons", {})),
        refused=[(title, label) for title, label in data.get("refused", [])],
        blocked=data.get("blocked"), blocked_at=when(data.get("blocked_at")),
    )


class SearchVerdicts:
    """Last pass per work (``movie:N``, ``tv:N``). Persisted when given a collection."""

    def __init__(self, collection: Collection | None = None) -> None:
        self._c = collection
        self._docs: dict[str, dict] = dict(collection.items()) if collection is not None else {}
        self._disk_this_pass: set[str] = set()  # works refused for disk space since their unblock()

    def _save(self, key: str, doc: dict) -> None:
        self._docs[key] = doc
        if self._c is not None:
            self._c.upsert(key, doc)

    def record(self, key: str, at: datetime, results: int,
               rejections: list[tuple[SearchResult, str]], chosen: list[str], sent: list[str],
               targeted: bool = True, trackers_down: bool = False) -> None:
        """Replace the last search of ``key``.

        A pass on the RSS feed alone (``targeted=False``) does not count the other works of the
        feed. A disk postponement holds until a pass records a result without hitting the disk;
        a tracker outage (``trackers_down``) until a search gets an answer, dated from its start.
        """
        if not targeted:
            others = sum(1 for _r, code in rejections if code == "title_mismatch")
            rejections = [item for item in rejections if item[1] != "title_mismatch"]
            results -= others
        refused = sorted(rejections, key=lambda item: (reason_label(item[1]) == _OTHER_WORK, -item[0].seeders))
        previous = self._docs.get(key, {})
        blocked, blocked_at = previous.get("blocked"), previous.get("blocked_at")
        if blocked == "disk" and key not in self._disk_this_pass:
            blocked = blocked_at = None
        if trackers_down:
            if blocked != "trackers":
                blocked, blocked_at = "trackers", at.isoformat()
        elif blocked == "trackers":
            blocked = blocked_at = None
        self._save(key, {
            "at": at.isoformat(), "results": results, "chosen": list(chosen), "sent": list(sent),
            "reasons": dict(Counter(reason_label(code) for _r, code in rejections)),
            "refused": [[r.title, reason_label(code)] for r, code in refused[:MAX_REFUSED]],
            "blocked": blocked, "blocked_at": blocked_at,
        })

    def block(self, key: str, reason: str, now: datetime) -> None:
        """Note why the last pass sent nothing (``disk``, ``jellyfin``, ``transmission``)."""
        if reason == "disk":
            self._disk_this_pass.add(key)
        doc = self._docs.get(key, {})
        if doc.get("blocked") == reason:
            return
        self._save(key, {**doc, "blocked": reason, "blocked_at": now.isoformat()})

    def unblock(self, key: str) -> None:
        """The work is handled again: an outage no longer holds; disk space waits for ``record``."""
        self._disk_this_pass.discard(key)
        doc = self._docs.get(key)
        if doc and doc.get("blocked") in _OUTAGES:
            if not doc.get("at"):  # never searched: nothing left to explain
                self.forget(key)
            else:
                self._save(key, {**doc, "blocked": None, "blocked_at": None})

    def forget(self, key: str) -> None:
        if self._docs.pop(key, None) is not None and self._c is not None:
            self._c.delete(key)

    def get(self, key: str) -> Verdict | None:
        doc = self._docs.get(key)
        return _load(doc) if doc is not None else None
