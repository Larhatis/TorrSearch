from __future__ import annotations

import re
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from torsearch.web.templating import TEMPLATES_DIR, local


@pytest.fixture
def paris(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_times_are_shown_in_the_local_zone(paris):
    assert local(datetime(2026, 12, 26, 22, 6, tzinfo=UTC), "%d/%m %H:%M") == "26/12 23:06"
    assert local(datetime(2026, 7, 1, 23, 30, tzinfo=UTC), "%d/%m %H:%M") == "02/07 01:30"
    # Dates stored by old versions name no zone: they are UTC.
    assert local(datetime(2026, 12, 26, 22, 6), "%H:%M") == "23:06"


def test_templates_never_print_a_raw_utc_time():
    # journal.html: its entries are already local; results.html: a tracker's publication day.
    allowed = {"journal.html", "results.html"}
    raw = [p.name for p in TEMPLATES_DIR.rglob("*.html") if ".strftime(" in p.read_text() and p.name not in allowed]
    assert raw == []


def test_the_image_runs_on_french_time_by_default():
    dockerfile = (Path(__file__).parent.parent / "Dockerfile").read_text()
    assert re.search(r"\bTZ=Europe/Paris\b", dockerfile)
