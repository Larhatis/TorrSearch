"""The menu: the same four pages on a computer and on a phone, the rest behind "Menu"."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from torsearch import main
from torsearch.users.store import Role

MAIN = ["/", "/discover", "/surveillance", "/downloads"]
MENU = ["/calendar", "/requests", "/settings"]


def _app(tmp_path, monkeypatch, auth=False):
    for name in ("TORSEARCH_USERNAME", "TORSEARCH_PASSWORD", "TORSEARCH_SECRET_KEY", "TORSEARCH_PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)
    if auth:
        monkeypatch.setenv("TORSEARCH_USERNAME", "admin")
        monkeypatch.setenv("TORSEARCH_PASSWORD", "a-strong-password")
    return main.build_app(bootstrap_config_path=str(tmp_path / "none.yaml"), db_path=str(tmp_path / "t.db"))


def _navs(html):
    """(main links, menu links, html) of the computer's nav, then of the phone's."""
    navs = re.findall(r"<nav.*?</nav>", html, re.S)
    assert len(navs) == 2
    out = []
    for nav in navs:
        bar, menu = nav.split("<details", 1)
        out.append((re.findall(r'href="([^"]+)"', bar), re.findall(r'href="([^"]+)"', menu), nav))
    return out


def _as(app, name, role):
    app.state.users.add(name, "some-password", role)
    client = TestClient(app)
    client.post("/login", data={"username": name, "password": "some-password"})
    return client


def test_same_menu_on_computer_and_phone(tmp_path, monkeypatch):
    for main_links, menu_links, nav in _navs(TestClient(_app(tmp_path, monkeypatch)).get("/calendar").text):
        assert main_links == MAIN and menu_links == MENU
        assert "Deconnexion" not in nav  # nobody is logged in


@pytest.mark.parametrize(("role", "main_links", "menu_links"), [
    (Role.ADMIN, MAIN, [*MENU, "/account"]),
    (Role.MEMBER, ["/", "/discover", "/downloads"], ["/calendar", "/requests/mine", "/account"]),
    (Role.GUEST, ["/discover"], ["/requests/mine", "/account"]),
])
def test_each_role_sees_only_its_pages(tmp_path, monkeypatch, role, main_links, menu_links):
    html = _as(_app(tmp_path, monkeypatch, auth=True), "ann", role).get("/discover").text
    for found_main, found_menu, nav in _navs(html):
        assert found_main == main_links and found_menu == menu_links
        assert 'action="/logout"' in nav


@pytest.mark.parametrize(("path", "href", "in_menu"), [
    ("/", "/", False), ("/downloads/cleanup", "/downloads", False), ("/activity", "/downloads", False),
    ("/calendar", "/calendar", True), ("/settings/journal", "/settings", True), ("/requests", "/requests", True),
])
def test_current_page_is_marked_once(tmp_path, monkeypatch, path, href, in_menu):
    for _main, _menu, nav in _navs(TestClient(_app(tmp_path, monkeypatch)).get(path).text):
        assert re.findall(r'href="([^"]+)"[^>]*aria-current="page"', nav) == [href]
        # A page hidden behind "Menu" lights the button up: one still sees where one is.
        assert ("font-semibold" in nav.split("<summary")[1].split(">")[0]) is in_menu


def test_own_requests_are_not_the_admin_page(tmp_path, monkeypatch):
    client = _as(_app(tmp_path, monkeypatch, auth=True), "bob", Role.MEMBER)
    for _main, _menu, nav in _navs(client.get("/requests/mine").text):
        assert re.findall(r'href="([^"]+)"[^>]*aria-current="page"', nav) == ["/requests/mine"]


def test_waiting_requests_show_on_the_closed_menu(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    client = TestClient(app)
    assert "data-pending" not in client.get("/calendar").text
    for tmdb_id in (1, 2):
        app.state.requests.add("ann", "movie", tmdb_id, "Dune", "2021", None)
    for _main, _menu, nav in _navs(client.get("/calendar").text):
        summary = nav.split("<summary")[1].split("</summary>")[0]
        assert re.search(r"data-pending[^>]*>2<", summary)
        assert re.search(r"data-pending[^>]*>2<", nav.split("</summary>")[1])  # and next to "Demandes"
