"""The copy of the database made every day, and its list in the settings page."""
from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from torsearch import main
from torsearch.db.database import Database
from torsearch.settings.autobackup import KEEP, AutoBackup
from torsearch.settings.backup import BackupError, read_backup
from torsearch.users.store import Role

NOW = datetime(2026, 12, 29, 0, 5)


def _movie(tmdb_id, title):
    return {"tmdb_id": tmdb_id, "title": title, "added_at": datetime(2026, 12, 1, tzinfo=UTC).isoformat()}


def _backup(tmp_path, configured=True):
    db = Database(tmp_path / "t.db")
    if configured:
        db.collection("settings").upsert("config", {})
    db.collection("movies").upsert("1", _movie(1, "Dune"))
    return db, AutoBackup(db, tmp_path / "copies")


def _names(backup):
    return [c.name for c in backup.copies()]


def test_one_restorable_copy_a_day(tmp_path):
    _, backup = _backup(tmp_path)
    assert backup.copies() == [] and backup.due(NOW.date())
    path = backup.run(NOW)
    assert path.name == "torsearch-auto-20261229.db"
    assert any(row[0] == "movies" for row in read_backup(path))
    assert path.stat().st_mode & 0o077 == 0  # it holds the API keys
    assert not backup.due(NOW.date()) and backup.due(NOW.date() + timedelta(days=1))
    assert [p.name for p in (tmp_path / "copies").iterdir()] == [path.name]  # nothing left behind
    [copy] = backup.copies()
    assert copy.day == date(2026, 12, 29) and copy.size == path.stat().st_size


def test_only_the_last_days_are_kept_and_other_files_are_left_alone(tmp_path):
    _, backup = _backup(tmp_path)
    folder = tmp_path / "copies"
    folder.mkdir()
    others = ["torsearch-before-v0.27.2.db", "torsearch-auto-old.db", "torsearch-auto-20200101.db.bak"]
    for name in others:
        (folder / name).write_text("x")
    for n in range(KEEP + 3):
        backup.run(NOW + timedelta(days=n))
    assert len(backup.copies()) == KEEP
    assert _names(backup)[0] == "torsearch-auto-20270107.db" and _names(backup)[-1] == "torsearch-auto-20270101.db"
    assert all((folder / name).exists() for name in others)


def test_a_bad_copy_never_pushes_a_good_one_out(tmp_path, monkeypatch):
    db, backup = _backup(tmp_path)
    for n in range(KEEP):
        backup.run(NOW + timedelta(days=n))
    before = _names(backup)
    tomorrow = NOW + timedelta(days=KEEP)
    db.collection("movies").upsert("2", {"title": "sans id"})  # refused by a restore
    with pytest.raises(BackupError):
        backup.run(tomorrow)

    def full(target):
        target.write_text("half a co")
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(db, "backup_to", full)
    with pytest.raises(sqlite3.Error):
        backup.run(tomorrow)
    assert _names(backup) == before and backup.due(tomorrow.date())
    assert len(list((tmp_path / "copies").iterdir())) == KEEP


def test_a_clock_in_the_past_does_not_undo_the_copy(tmp_path):
    _, backup = _backup(tmp_path)
    for n in range(KEEP):
        backup.run(NOW + timedelta(days=n))
    assert backup.run(datetime(2020, 1, 1)).exists()


def test_an_app_never_configured_has_nothing_to_save(tmp_path):
    assert not _backup(tmp_path, configured=False)[1].due(NOW.date())


def test_only_a_listed_copy_has_a_path(tmp_path):
    _, backup = _backup(tmp_path)
    path = backup.run(NOW)
    assert backup.path(path.name) == path
    for name in ("", "../t.db", "torsearch-auto-20200101.db", "torsearch-auto-20261229.db/../../t.db"):
        assert backup.path(name) is None


# -- settings page


def _app(tmp_path, monkeypatch, auth=False):
    for name in ("TORSEARCH_USERNAME", "TORSEARCH_PASSWORD", "TORSEARCH_SECRET_KEY", "TORSEARCH_PUBLIC_URL",
                 "TORSEARCH_BACKUP_DIR"):
        monkeypatch.delenv(name, raising=False)
    if auth:
        monkeypatch.setenv("TORSEARCH_USERNAME", "admin")
        monkeypatch.setenv("TORSEARCH_PASSWORD", "a-strong-password")
    return main.build_app(bootstrap_config_path=str(tmp_path / "none.yaml"), db_path=str(tmp_path / "v" / "t.db"))


def _ready(app):
    app.state.db.collection("settings").upsert("config", {})
    app.state.db.collection("movies").upsert("1", _movie(1, "Dune"))
    return app.state.auto_backup.run(NOW)


def test_copies_go_next_to_the_database_or_where_told(tmp_path, monkeypatch):
    assert _app(tmp_path, monkeypatch).state.auto_backup.folder == tmp_path / "v" / "sauvegardes"
    monkeypatch.setenv("TORSEARCH_BACKUP_DIR", str(tmp_path / "disk"))
    app = main.build_app(bootstrap_config_path=str(tmp_path / "none.yaml"), db_path=str(tmp_path / "v" / "t.db"))
    assert app.state.auto_backup.folder == tmp_path / "disk"


def test_page_lists_the_copies(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    client = TestClient(app)
    assert "Aucune copie automatique" in client.get("/settings").text
    path = _ready(app)
    html = client.get("/settings").text
    assert "29/12/2026" in html and f"/settings/backup/auto/{path.name}" in html
    assert str(tmp_path / "v" / "sauvegardes") in html
    assert client.get(f"/settings/backup/auto/{path.name}").content == path.read_bytes()
    app.state.auto_backup.error = "disque plein"
    assert "disque plein" in client.get("/settings").text


def test_unknown_copy_is_not_served(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    _ready(app)
    client = TestClient(app)
    for name in ("torsearch-auto-20200101.db", "t.db", "..%2Ft.db"):
        assert client.get(f"/settings/backup/auto/{name}").status_code == 404
    assert "Restauration impossible" in client.post("/settings/restore", data={"copy_name": "../t.db"}).text


def test_a_copy_is_restored_in_one_click(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    path = _ready(app)
    app.state.db.collection("movies").clear()
    resp = TestClient(app).post("/settings/restore", data={"copy_name": path.name})
    assert resp.headers["HX-Redirect"] == "/settings?restored=1"
    assert [m.title for m in app.state.library.list()] == ["Dune"]
    assert path.exists() and len(list((tmp_path / "v").glob("torsearch-avant-restauration-*.db"))) == 1


def test_copies_are_for_admins(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch, auth=True)
    path = _ready(app)
    app.state.users.add("bob", "bob-password", Role.MEMBER)
    member = TestClient(app)
    url = f"/settings/backup/auto/{path.name}"
    assert member.get(url, follow_redirects=False).status_code == 303
    member.post("/login", data={"username": "bob", "password": "bob-password"})
    assert member.get(url).status_code == 403
