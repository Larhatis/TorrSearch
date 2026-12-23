"""The app can be added to a phone's home screen: icon, name, full-screen opening."""

import re
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from torsearch.main import build_app

TEMPLATES = Path("torsearch/web/templates")


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Auth on and nobody signed in: the phone fetches the manifest and icons without a session."""
    monkeypatch.setenv("TORSEARCH_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("TORSEARCH_SECRET_KEY", "test-only")
    monkeypatch.setenv("TORSEARCH_USERNAME", "admin")
    monkeypatch.setenv("TORSEARCH_PASSWORD", "pw")
    return TestClient(build_app(), follow_redirects=False)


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
