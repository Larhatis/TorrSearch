"""The app can be added to a phone's home screen: icon, name, full-screen opening."""

import re
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from torsearch.main import build_app
from torsearch.users.store import Role

TEMPLATES = Path("torsearch/web/templates")


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Auth on and nobody signed in: the phone fetches the manifest and icons without a session."""
    monkeypatch.setenv("TORSEARCH_SECRET_KEY", "test-only")
    monkeypatch.setenv("TORSEARCH_USERNAME", "admin")
    monkeypatch.setenv("TORSEARCH_PASSWORD", "pw")
    return TestClient(build_app(db_path=str(tmp_path / "t.db")), follow_redirects=False)


def _png_size(data: bytes) -> str:
    assert data.startswith(b"\x89PNG")
    width, height = struct.unpack(">II", data[16:24])
    return f"{width}x{height}"


def test_manifest_opens_full_screen_with_real_icons(client):
    resp = client.get("/static/icons/app.webmanifest")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/manifest+json")
    manifest = resp.json()
    assert manifest["name"] == "TorrSearch"
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == manifest["scope"] == "/"
    assert {"192x192", "512x512"} <= {i["sizes"] for i in manifest["icons"]}
    for icon in manifest["icons"]:
        assert _png_size(client.get(icon["src"]).content) == icon["sizes"]


def test_login_page_links_reachable_icons(client):
    html = client.get("/login").text
    links = re.findall(r'<link rel="(icon|apple-touch-icon|manifest)"[^>]*href="([^"]+)"', html)
    assert {rel for rel, _ in links} == {"icon", "apple-touch-icon", "manifest"}
    for _, href in links:
        assert client.get(href).status_code == 200
    touch = next(href for rel, href in links if rel == "apple-touch-icon")
    assert _png_size(client.get(touch).content) == "180x180"


def test_every_full_page_has_the_icon():
    pages = [p for p in TEMPLATES.rglob("*.html") if "<head>" in p.read_text(encoding="utf-8")]
    assert len(pages) >= 3
    for page in pages:
        assert 'include "partials/app_icon.html"' in page.read_text(encoding="utf-8"), page.name


def test_icon_opens_discover_for_a_guest(client):
    """The icon always opens "/", where a guest cannot search."""
    users = client.app.state.users
    users.add("invite", "pw-invite", Role.GUEST)
    client.post("/login", data={"username": "invite", "password": "pw-invite"})
    resp = client.get("/")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/discover"


def test_icon_opens_search_for_the_admin(client):
    client.post("/login", data={"username": "admin", "password": "pw"})
    assert client.get("/").status_code == 200
