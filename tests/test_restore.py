"""Putting a downloaded backup back from the settings page."""
from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from torsearch import main
from torsearch.db.database import Database
from torsearch.settings.backup import BackupError, read_backup
from torsearch.users.store import Role

NOW = datetime(2026, 12, 1, tzinfo=UTC).isoformat()


def _movie(tmdb_id, title):
    return {"tmdb_id": tmdb_id, "title": title, "added_at": NOW}


def _backup(path, **collections):
    db = Database(path)
    for name, docs in collections.items():
        for key, doc in docs.items():
            db.collection(name).upsert(key, doc)
    copy = path.with_suffix(".copy.db")
    db.backup_to(copy)
    return copy


def _app(tmp_path, monkeypatch, auth=False):
    for name in ("TORSEARCH_USERNAME", "TORSEARCH_PASSWORD", "TORSEARCH_SECRET_KEY", "TORSEARCH_PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)
    if auth:
        monkeypatch.setenv("TORSEARCH_USERNAME", "admin")
        monkeypatch.setenv("TORSEARCH_PASSWORD", "a-strong-password")
    return main.build_app(bootstrap_config_path=str(tmp_path / "none.yaml"), db_path=str(tmp_path / "v" / "t.db"))


def _restore(client, path):
    return client.post("/settings/restore", files={"backup": ("b.db", path.read_bytes())})


def _safety_copies(tmp_path):
    return list((tmp_path / "v").glob("torsearch-avant-restauration-*.db"))


def test_restore_brings_back_settings_and_lists(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    db = app.state.db
    db.collection("movies").upsert("2", _movie(2, "Actuel"))
    db.collection("oauth").upsert("now", {"kept": True})
    copy = _backup(
        tmp_path / "old.db", movies={"1": _movie(1, "Dune")}, oauth={"revoked": {"x": 1}},
        settings={"config": {"monitor": {"enabled": True, "interval_minutes": 45},
                             "metadata": {"tmdb_api_key": "OLD"}}})
    resp = _restore(TestClient(app), copy)
    assert resp.headers["HX-Redirect"] == "/settings?restored=1"
    assert [m.title for m in app.state.library.list()] == ["Dune"]
    config = app.state.ctx.config  # live, without a restart
    assert config.monitor.interval_minutes == 45 and config.metadata.tmdb_api_key == "OLD"
    assert config.monitor.enabled is False  # an old list would fetch again what was deleted since
    assert db.collection("settings").get("config")["monitor"]["enabled"] is False
    # A revoked Claude access must not come back to life.
    assert db.collection("oauth").get("revoked") is None and db.collection("oauth").get("now")
    [safety] = _safety_copies(tmp_path)
    assert [m["title"] for m in Database(safety).collection("movies").all()] == ["Actuel"]


def test_the_downloaded_file_can_be_restored(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    client = TestClient(app)
    app.state.db.collection("movies").upsert("1", _movie(1, "Dune"))
    file = tmp_path / "download.db"
    file.write_bytes(client.get("/settings/backup").content)
    app.state.db.collection("movies").clear()
    _restore(client, file)
    assert [m.title for m in app.state.library.list()] == ["Dune"]


def _sqlite(path, *statements):
    con = sqlite3.connect(path)
    for sql in statements:
        con.execute(sql)
    con.commit()
    con.close()
    return path


def test_a_wrong_file_changes_nothing(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    app.state.db.collection("movies").upsert("2", _movie(2, "Actuel"))
    text = tmp_path / "notes.db"
    text.write_text("bonjour")
    guest = {"username": "g", "password_hash": "x", "role": "guest"}
    columns = "(collection TEXT, id TEXT, data TEXT)"
    wrong = [
        text,
        _sqlite(tmp_path / "other.db", "CREATE TABLE films (a)"),
        _sqlite(tmp_path / "empty.db", f"CREATE TABLE documents {columns}"),
        _sqlite(tmp_path / "view.db", "CREATE VIEW documents AS SELECT 'movies' collection, '1' id, '{}' data"),
        _sqlite(tmp_path / "json.db", f"CREATE TABLE documents {columns}",
                "INSERT INTO documents VALUES ('movies', '1', 'pas du json')"),
        _backup(tmp_path / "model.db", movies={"1": {"title": "sans id"}}),
        _backup(tmp_path / "config.db", settings={"config": {"monitor": "?"}}),
        _backup(tmp_path / "noadmin.db", users={"g": guest}),
    ]
    client = TestClient(app)
    for path in wrong:
        resp = _restore(client, path)
        assert "HX-Redirect" not in resp.headers, path.name
        assert "Restauration impossible" in resp.text, path.name
    assert "Restauration impossible" in client.post("/settings/restore").text  # no file chosen
    assert [m.title for m in app.state.library.list()] == ["Actuel"]
    assert _safety_copies(tmp_path) == []


def test_a_huge_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr("torsearch.web.settings_routes.MAX_BACKUP_BYTES", 10)
    resp = _restore(TestClient(_app(tmp_path, monkeypatch)), _backup(tmp_path / "a.db", movies={"1": _movie(1, "A")}))
    assert "trop gros" in resp.text


def test_no_safety_copy_no_restore(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    app.state.db.collection("movies").upsert("2", _movie(2, "Actuel"))
    copy = _backup(tmp_path / "old.db", movies={"1": _movie(1, "Dune")})

    def full(target):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(app.state.db, "backup_to", full)
    assert "Restauration impossible" in _restore(TestClient(app), copy).text
    assert [m.title for m in app.state.library.list()] == ["Actuel"]


async def test_not_while_the_surveillance_is_working(tmp_path, monkeypatch):
    import httpx

    app = _app(tmp_path, monkeypatch)
    copy = _backup(tmp_path / "old.db", movies={"1": _movie(1, "Dune")})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        async with app.state.monitor.hold():
            assert app.state.monitor.busy
            resp = await asyncio.wait_for(
                client.post("/settings/restore", files={"backup": ("b.db", copy.read_bytes())}), 5)
    assert "surveillance" in resp.text and app.state.library.list() == []


def _login(client, password="a-strong-password"):
    return client.post("/login", data={"username": "admin", "password": password}, follow_redirects=False)


def test_a_backup_without_accounts_keeps_the_environment_admin(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch, auth=True)
    client = TestClient(app)
    _login(client)
    assert _restore(client, _backup(tmp_path / "a.db", movies={"1": _movie(1, "A")})).headers["HX-Redirect"]
    assert [u.username for u in app.state.users.list()] == ["admin"]
    assert _login(TestClient(app)).status_code == 303


def test_accounts_come_from_the_backup(tmp_path, monkeypatch):
    from torsearch.users.passwords import hash_password

    app = _app(tmp_path, monkeypatch, auth=True)
    client = TestClient(app)
    _login(client)
    old = {"username": "admin", "password_hash": hash_password("the-old-password"), "role": "admin"}
    _restore(client, _backup(tmp_path / "a.db", users={"admin": old}))
    assert client.get("/settings", follow_redirects=False).status_code == 303  # session closed
    assert _login(TestClient(app)).status_code != 303
    assert _login(TestClient(app), "the-old-password").status_code == 303


def test_restoring_is_for_admins(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch, auth=True)
    copy = _backup(tmp_path / "a.db", movies={"1": _movie(1, "A")})
    resp = TestClient(app).post("/settings/restore", files={"backup": ("b.db", copy.read_bytes())},
                                follow_redirects=False)
    assert resp.status_code == 303 and resp.headers["location"].startswith("/login")
    app.state.users.add("bob", "bob-password", Role.MEMBER)
    member = TestClient(app)
    member.post("/login", data={"username": "bob", "password": "bob-password"})
    assert _restore(member, copy).status_code == 403
    assert app.state.library.list() == []


def test_page_offers_the_restore_and_tells_when_done(tmp_path, monkeypatch):
    client = TestClient(_app(tmp_path, monkeypatch))
    html = client.get("/settings").text
    form = html.split('hx-post="/settings/restore"')[1].split("</form>")[0]
    assert 'hx-encoding="multipart/form-data"' in form and "hx-confirm" in form and 'type="file"' in form
    assert "Sauvegarde restauree" not in html
    done = client.get("/settings?restored=1").text
    assert "Sauvegarde restauree" in done and 'href="/surveillance"' in done


def test_read_backup_keeps_the_order_of_the_rows(tmp_path):
    rows = read_backup(_backup(tmp_path / "a.db", movies={"9": _movie(9, "B"), "1": _movie(1, "A")}))
    assert [(c, i, json.loads(d)["title"]) for c, i, d in rows] == [("movies", "9", "B"), ("movies", "1", "A")]
    with pytest.raises(BackupError):
        read_backup(tmp_path / "missing.db")
