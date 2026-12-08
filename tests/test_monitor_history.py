from datetime import UTC, datetime

from torsearch.monitor.history import MonitorHistory, MonitorRecord


def _rec(search="s", title="T", infohash="H", url="magnet:?xt=urn:btih:H", kind="grabbed"):
    return MonitorRecord(search=search, title=title, source="src", infohash=infohash,
                         download_url=url, kind=kind, at=datetime(2024, 1, 1, tzinfo=UTC))


def test_records_empty_when_no_file(tmp_path):
    assert MonitorHistory(tmp_path / "none.json").records() == []


def test_add_and_records_most_recent_first(tmp_path):
    h = MonitorHistory(tmp_path / "monitor.json")
    h.add(_rec(title="first", infohash="H1", url="u1"))
    h.add(_rec(title="second", infohash="H2", url="u2"))
    assert [r.title for r in h.records()] == ["second", "first"]


def test_seen_keys_per_search(tmp_path):
    h = MonitorHistory(tmp_path / "monitor.json")
    h.add(_rec(search="a", infohash="HA", url="u1"))
    h.add(_rec(search="b", infohash="HB", url="u2"))
    assert h.seen_keys("a") == {"HA"}
    assert h.seen_keys("b") == {"HB"}
    assert h.seen_keys("none") == set()


def test_seen_keys_falls_back_to_url(tmp_path):
    h = MonitorHistory(tmp_path / "monitor.json")
    h.add(_rec(search="a", infohash=None, url="http://x/t.torrent"))
    assert h.seen_keys("a") == {"http://x/t.torrent"}


def test_persistence_round_trip_and_atomic(tmp_path):
    path = tmp_path / "monitor.json"
    MonitorHistory(path).add(_rec())
    assert MonitorHistory(path).records()[0].title == "T"
    assert not path.with_name(path.name + ".tmp").exists()


def test_history_caps_found_records(tmp_path):
    h = MonitorHistory(tmp_path / "monitor.json", max_records=5)
    for i in range(8):
        h.add(_rec(title=f"t{i}", infohash=f"H{i}", url=f"u{i}", kind="found"))
    titles = [r.title for r in h.records()]
    assert titles == ["t7", "t6", "t5", "t4", "t3"]  # most recent first, oldest dropped


def test_history_never_forgets_a_grab(tmp_path):
    # The history is the only "already sent" memory of a free search: a dropped grab would be
    # sent again (or announced again) as soon as the tracker lists it.
    h = MonitorHistory(tmp_path / "monitor.json", max_records=5)
    h.add(_rec(search="a", title="old", infohash="OLD", url="u-old"))
    for i in range(8):
        h.add(_rec(search="b", title=f"t{i}", infohash=f"H{i}", url=f"u{i}", kind="found"))
    assert h.seen_keys("a") == {"OLD"}
    assert len(h.records()) == 6  # the grab + the last 5 found


def test_seen_episodes_matches_search_name_and_clean_title(tmp_path):
    h = MonitorHistory(tmp_path / "monitor.json")
    h.add(_rec(search="Lanterns 2026", title="Lanterns.S01E01.MULTi.1080p.mkv"))
    h.add(_rec(search="Lanterns", title="Lanterns.S01E02.MULTi.1080p.mkv"))
    assert h.seen_episodes("Lanterns") == {"S01E01", "S01E02"}
    assert h.seen_episodes("Lanterns 2026") == {"S01E01", "S01E02"}

