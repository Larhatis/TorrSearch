"""TMDB keeps some shows (anime mostly) in one season where trackers count two."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import httpx
import respx

from torsearch.config import MetadataConfig
from torsearch.metadata.tmdb import TmdbClient

TV = "https://api.themoviedb.org/3/tv"


def _episodes(*runs):
    """One TMDB season made of weekly runs: ``(first day, number of episodes)``."""
    out = []
    for start, count in runs:
        for week in range(count):
            when = date.fromisoformat(start) + timedelta(weeks=week)
            out.append({"season_number": 1, "episode_number": len(out) + 1, "name": f"T{len(out) + 1}",
                        "air_date": when.isoformat()})
    return out


def _group(*parts, season=1):
    return {"groups": [
        {"name": f"Season {i}", "order": i, "episodes": [
            {"season_number": season, "episode_number": n, "order": k} for k, n in enumerate(numbers)]}
        for i, numbers in enumerate(parts, 1)]}


def _mock(router, episodes, group=None, *, seasons=(1,), kind=6, groups_status=200):
    router.get(f"{TV}/7").mock(return_value=httpx.Response(
        200, json={"seasons": [{"season_number": n, "name": f"Saison {n}"} for n in seasons]}))
    for n in seasons:
        router.get(f"{TV}/7/season/{n}").mock(return_value=httpx.Response(
            200, json={"episodes": [{**e, "season_number": n} for e in episodes]}))
    found = [{"id": "g1", "type": kind, "group_count": len(group["groups"])}] if group else []
    listing = router.get(f"{TV}/7/episode_groups").mock(
        return_value=httpx.Response(groups_status, json={"results": found}))
    router.get(f"{TV}/episode_group/g1").mock(return_value=httpx.Response(200, json=group or {}))
    return listing


TWO_RUNS = (("2024-10-04", 12), ("2025-07-04", 12))
HALVES = _group(range(1, 13), range(13, 25))


def _client(**kw):
    return TmdbClient(MetadataConfig(tmdb_api_key="k"), **kw)


def _shape(seasons):
    return {s.season_tag: len(s.episodes) for s in seasons}


@respx.mock(assert_all_called=False)
async def test_one_tmdb_season_is_split_like_the_trackers_count(respx_mock):
    _mock(respx_mock, _episodes(*TWO_RUNS), HALVES)
    client = _client()
    first, second = await client.seasons(7)
    assert (first.episode_count, second.episode_count) == (12, 12)
    assert second.episodes[0].code == "S02E01"
    assert second.episodes[0].name == "T13"
    assert (second.season_number, second.name) == (2, "Saison 2")
    assert "S01E13" not in await client.air_dates(7)
    moved = await client.moved_episodes(7)
    assert moved["S01E13"] == "S02E01" and moved["S01E24"] == "S02E12" and "S01E12" not in moved


@respx.mock(assert_all_called=False)
async def test_a_run_newer_than_the_group_is_one_more_season(respx_mock):
    specials = _group(range(1, 6), season=0)["groups"]
    group = {"groups": HALVES["groups"] + specials}
    _mock(respx_mock, _episodes(*TWO_RUNS, ("2026-06-01", 2)), group)
    assert _shape(await _client().seasons(7)) == {"S01": 12, "S02": 12, "S03": 2}


@respx.mock(assert_all_called=False)
async def test_nothing_is_split_without_every_proof(respx_mock):
    whole = {"S01": 24}
    cases = [
        (dict(episodes=_episodes(("2024-10-04", 24)), group=HALVES), whole),  # no break in the airing
        (dict(episodes=_episodes(*TWO_RUNS)), whole),  # TMDB publishes no group
        (dict(episodes=_episodes(*TWO_RUNS), group=HALVES, kind=2), whole),  # another kind of order
        (dict(episodes=_episodes(*TWO_RUNS), group=_group(range(1, 11), range(11, 25))), whole),  # cut elsewhere
        (dict(episodes=_episodes(*TWO_RUNS), group=_group(range(1, 13), range(14, 25))), whole),  # a hole
        (dict(episodes=_episodes(*TWO_RUNS), group=HALVES, seasons=(1, 2)), {"S01": 24, "S02": 24}),
    ]
    for given, expected in cases:
        respx_mock.clear()
        _mock(respx_mock, **given)
        client = _client()
        assert _shape(await client.seasons(7)) == expected, given
        assert await client.moved_episodes(7) == {}


@respx.mock(assert_all_called=False)
async def test_other_series_cost_no_extra_request(respx_mock):
    listing = _mock(respx_mock, _episodes(("2024-10-04", 10)))
    await _client().seasons(7)
    assert not listing.called


@respx.mock(assert_all_called=False)
async def test_unreadable_groups_keep_the_last_numbering(respx_mock):
    now = [0.0]
    _mock(respx_mock, _episodes(*TWO_RUNS), HALVES)
    client = _client(clock=lambda: now[0])
    assert _shape(await client.seasons(7)) == {"S01": 12, "S02": 12}
    now[0] = 10**9  # cache expired
    respx_mock.clear()
    _mock(respx_mock, _episodes(*TWO_RUNS), HALVES, groups_status=503)
    assert _shape(await client.seasons(7)) == {"S01": 12, "S02": 12}
    # Never read before: unknown, like TMDB down, rather than one season that hides the second.
    assert await _client().seasons(7) == []
