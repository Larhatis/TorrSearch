from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any, TypeVar

from pydantic import BaseModel
from transmission_rpc import (
    Client,
    TransmissionAuthError,
    TransmissionConnectError,
    TransmissionError,
    TransmissionTimeoutError,
)

from torsearch.config import TransmissionConfig
from torsearch.redact import redact

T = TypeVar("T")

DEFAULT_TIMEOUT = 10.0  # seconds per connect/read (transmission-rpc defaults to 30)
ADD_TIMEOUT = 60.0  # adding by URL: Transmission replies only once it has fetched the .torrent

# Dedicated pool: an unreachable Transmission can only tie up these threads, never the
# default executor that asyncio also uses for DNS lookups (searches, TMDB, Jellyfin).
_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="transmission")


class AddedTorrent(BaseModel):
    """What Transmission answers to an add: the torrent id and its infohash (lowercase)."""

    id: int
    info_hash: str = ""


class TorrentInfo(BaseModel):
    id: int
    name: str
    percent: float
    status: str
    down_rate: int
    up_rate: int
    size: int
    eta: int | None = None
    peers_connected: int = 0
    peers_sending: int = 0
    error_string: str = ""
    error_code: int = 0  # Transmission: 1 tracker warning, 2 tracker error, 3 local error
    info_hash: str = ""
    date_added: datetime | None = None
    download_dir: str = ""
    # Sources the tracker announces (best known count over the trackers); None when unknown.
    tracker_seeders: int | None = None
    # When the download reached 100 % (None when Transmission does not know).
    done_date: datetime | None = None

    @property
    def size_formatted(self) -> str:
        s = float(self.size)
        if s >= 1024**3:
            return f"{s / (1024**3):.2f} Go"
        if s >= 1024**2:
            return f"{s / (1024**2):.1f} Mo"
        if s >= 1024:
            return f"{s / 1024:.0f} Ko"
        return f"{int(s)} o"

    @property
    def down_rate_formatted(self) -> str:
        r = float(self.down_rate)
        if r >= 1024**2:
            return f"{r / (1024**2):.1f} Mo/s"
        if r >= 1024:
            return f"{r / 1024:.0f} Ko/s"
        return f"{int(r)} o/s"

    @property
    def up_rate_formatted(self) -> str:
        r = float(self.up_rate)
        if r >= 1024**2:
            return f"{r / (1024**2):.1f} Mo/s"
        if r >= 1024:
            return f"{r / 1024:.0f} Ko/s"
        return f"{int(r)} o/s"

    @property
    def eta_formatted(self) -> str:
        if self.status in ("seeding", "stopped", "seed pending"):
            return "Termine" if self.percent >= 100.0 else "--"
        if self.eta is None or self.eta < 0 or self.down_rate <= 0:
            return "--"
        seconds = self.eta
        if seconds < 60:
            return f"{seconds}s"
        minutes = seconds // 60
        if minutes < 60:
            rem_sec = seconds % 60
            return f"{minutes}m {rem_sec}s" if rem_sec else f"{minutes}m"
        hours = minutes // 60
        rem_min = minutes % 60
        if hours < 24:
            return f"{hours}h {rem_min}m" if rem_min else f"{hours}h"
        days = hours // 24
        return f"{days}j"

    @property
    def status_label(self) -> str:
        s = self.status.lower()
        if "download" in s:
            return "Telechargement"
        if "seed" in s:
            return "Partage"
        if "stop" in s:
            return "En pause"
        if "check" in s:
            return "Verification"
        if "error" in s or self.error_string:
            return "Erreur"
        return self.status


# The RPC fields ``_to_info`` reads. Without a list Transmission sends every field (files, peers,
# pieces...) of every torrent, and the monitor lists torrents many times per cycle.
_LIST_FIELDS = (
    "id", "hashString", "name", "percentDone", "status", "rateDownload", "rateUpload", "totalSize",
    "eta", "peersConnected", "peersSendingToUs", "errorString", "error", "addedDate", "downloadDir",
    "trackerStats", "doneDate",
)


def _field(t, name: str, default=None):
    """A torrent attribute, or ``default`` when Transmission did not send it.

    transmission-rpc raises ``KeyError`` (not ``AttributeError``) for a missing field, so a
    plain ``getattr(t, name, default)`` would break the whole listing.
    """
    try:
        value = getattr(t, name)
    except (AttributeError, KeyError):
        return default
    return default if value is None else value


def _tracker_seeders(t) -> int | None:
    """Best seeder count announced by the torrent's trackers; None when none knows (-1)."""
    counts = []
    for stat in _field(t, "tracker_stats", []) or []:
        try:
            count = int(stat.seeder_count)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if count >= 0:
            counts.append(count)
    return max(counts) if counts else None


def _to_info(t) -> TorrentInfo:
    eta_val = _field(t, "eta")
    eta_sec: int | None = None
    if hasattr(eta_val, "total_seconds"):
        eta_sec = int(eta_val.total_seconds())
    elif isinstance(eta_val, (int, float)) and eta_val >= 0:
        eta_sec = int(eta_val)

    # transmission-rpc 7 names it ``added_date`` (``date_added`` in older versions).
    date_raw = _field(t, "added_date") or _field(t, "date_added")
    date_val: datetime | None = None
    if isinstance(date_raw, datetime):
        date_val = date_raw if date_raw.tzinfo else date_raw.replace(tzinfo=UTC)
    elif isinstance(date_raw, (int, float)) and date_raw > 0:
        date_val = datetime.fromtimestamp(date_raw, tz=UTC)

    return TorrentInfo(
        id=t.id,
        name=_field(t, "name", ""),
        percent=float(_field(t, "progress", 0.0)),
        status=str(_field(t, "status", "")),
        down_rate=int(_field(t, "rate_download", 0)),
        up_rate=int(_field(t, "rate_upload", 0)),
        size=int(_field(t, "total_size", 0)),
        eta=eta_sec,
        peers_connected=int(_field(t, "peers_connected", 0)),
        peers_sending=int(_field(t, "peers_sending_to_us", 0)),
        error_string=str(_field(t, "error_string", "")),
        error_code=int(_field(t, "error", 0)),
        # ``hash_string``: ``hashString`` is deprecated in transmission-rpc 7.
        info_hash=str(_field(t, "hash_string", "") or _field(t, "hashString", "")),
        date_added=date_val,
        download_dir=str(_field(t, "download_dir", "")),
        tracker_seeders=_tracker_seeders(t),
        done_date=_done_date(t),
    )


def _done_date(t) -> datetime | None:
    try:
        value = _field(t, "done_date")
    except (TypeError, ValueError, OSError):
        return None
    return value.astimezone(UTC) if isinstance(value, datetime) else None


class TransmissionClient:
    """Async facade over the blocking ``transmission_rpc`` client.

    Each RPC runs in a dedicated worker thread so a slow or unreachable Transmission never
    blocks the event loop. Connect/read waits are bounded by ``timeout`` (``ADD_TIMEOUT``
    when adding a torrent).
    """

    def __init__(self, config: TransmissionConfig, client_factory=Client, timeout: float = DEFAULT_TIMEOUT):
        self._config = config
        self._client_factory = client_factory
        self._timeout = timeout
        self._client = None
        self._lock = threading.Lock()

    def _get_client(self):
        client = self._client
        if client is None:
            # Creating the client is itself a network call (handshake): run it outside the
            # lock so callers never queue behind an unreachable host, and keep whichever
            # client wins the race. RPC calls themselves are not serialized either.
            client = self._client_factory(
                protocol="https" if self._config.https else "http",
                host=self._config.host,
                port=self._config.port,
                username=self._config.username or None,
                password=self._config.password or None,
                timeout=self._timeout,
            )
            with self._lock:
                if self._client is None:
                    self._client = client
                client = self._client
        return client

    async def _run(self, fn: Callable[[Any], T]) -> T:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(_EXECUTOR, lambda: fn(self._get_client()))

    async def add(self, download_url: str, download_dir: str | None = None) -> AddedTorrent:
        torrent = await self._run(
            lambda c: c.add_torrent(download_url, download_dir=download_dir, timeout=ADD_TIMEOUT)
        )
        # A duplicate add returns the existing torrent: same fields (id, name, hashString).
        info_hash = str(_field(torrent, "hash_string", "") or _field(torrent, "hashString", ""))
        return AddedTorrent(id=torrent.id, info_hash=info_hash.lower())

    async def list_torrents(self) -> list[TorrentInfo]:
        torrents = await self._run(lambda c: c.get_torrents(arguments=_LIST_FIELDS))
        return [_to_info(t) for t in torrents]

    async def free_space(self, path: str | None) -> int | None:
        """Free bytes on the disk holding ``path`` (Transmission's default folder when None).

        A series/season folder does not exist before its first download, so the closest
        existing parent is measured. Never raises: None when the space is unknown.
        """

        def measure(c) -> int | None:
            target = path or str(c.get_session().download_dir or "")
            candidate = PurePosixPath(target)
            if not candidate.is_absolute():
                return None
            while True:
                try:
                    size = c.free_space(str(candidate))
                except (TransmissionConnectError, TransmissionAuthError):
                    raise  # unreachable: do not wait once per parent folder
                except TransmissionError:
                    size = None  # Transmission answered: this folder does not exist (yet)
                if size is not None:
                    # Some versions answer success with -1 when they cannot measure: unknown.
                    return int(size) if int(size) >= 0 else None
                if candidate.parent == candidate or candidate.parent == PurePosixPath("/"):
                    return None
                candidate = candidate.parent

        try:
            return await self._run(measure)
        except Exception:
            return None

    async def port_open(self) -> bool | None:
        """Whether peers can reach Transmission's incoming port (None when unknown). Never raises."""
        try:
            answer = await self._run(lambda c: c.port_test())
        except Exception:
            return None
        return None if answer is None else bool(answer)

    async def pause(self, torrent_id: int) -> None:
        await self._run(lambda c: c.stop_torrent(torrent_id))

    async def resume(self, torrent_id: int) -> None:
        await self._run(lambda c: c.start_torrent(torrent_id))

    async def remove(self, torrent_id: int, delete_data: bool = False) -> None:
        await self._run(lambda c: c.remove_torrent(torrent_id, delete_data=delete_data))

    async def test(self) -> tuple[bool, str]:
        """Connection check for the status panel: never raises, never echoes credentials."""
        try:
            version, count = await self._run(
                lambda c: (c.get_session().version, c.session_stats().torrent_count)
            )
        except TransmissionAuthError:
            return False, "Identifiants refusés (401)."
        except TransmissionTimeoutError:  # subclass of TransmissionConnectError: keep it first
            return False, "Pas de réponse (timeout)."
        except TransmissionConnectError:
            return False, f"Injoignable ({self._config.host}:{self._config.port})."
        except Exception as exc:
            return False, redact(str(exc))
        label = str(version).split()[0] if version else "?"
        return True, f"v{label} · {count} torrent{'s' if count != 1 else ''}"
