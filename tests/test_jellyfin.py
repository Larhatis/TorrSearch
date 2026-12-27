import asyncio

import httpx
import respx

from torsearch.config import JellyfinConfig
from torsearch.jellyfin.client import JellyfinClient, JellyfinSeries

SAMPLE = {"Items": [
    {"Id": "aaa", "Type": "Movie", "Name": "Dune", "ProviderIds": {"Tmdb": "438631"}},
    {"Id": "bbb", "Type": "Series", "Name": "GoT", "ProviderIds": {"Tmdb": "1399"}},
    {"Id": "ccc", "Type": "Movie", "Name": "NoProvider", "ProviderIds": {}},
]}


def test_enabled_and_base_url():
    c = JellyfinClient(JellyfinConfig(url="http://jelly/", api_key="K"))
    assert c.enabled is True
    assert c.base_url == "http://jelly"
    assert JellyfinClient(JellyfinConfig()).enabled is False


async def test_owned_disabled_returns_empty():
    assert await JellyfinClient(JellyfinConfig()).owned() == {}


async def test_owned_parses_provider_ids():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json=SAMPLE))
        owned = await c.owned()
    assert owned == {"movie:438631": "aaa", "tv:1399": "bbb"}


async def test_owned_http_error_returns_empty():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(500))
        assert await c.owned() == {}


async def test_refresh_posts_to_library_refresh():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        route = respx.post("http://jelly/Library/Refresh").mock(
            return_value=httpx.Response(204)
        )
        assert await c.refresh() is True
        assert route.called
        assert route.calls.last.request.headers["Authorization"] == 'MediaBrowser Token="K"'


async def test_refresh_disabled_is_noop():
    assert await JellyfinClient(JellyfinConfig()).refresh() is False


async def test_refresh_error_returns_false():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.post("http://jelly/Library/Refresh").mock(return_value=httpx.Response(500))
        assert await c.refresh() is False


EPISODES = {"Items": [
    {"Id": "e1", "ParentIndexNumber": 1, "IndexNumber": 1},
    {"Id": "e2", "ParentIndexNumber": 1, "IndexNumber": 2},
    {"Id": "e3", "ParentIndexNumber": 2, "IndexNumber": 10},
    {"Id": "bad", "ParentIndexNumber": 1},  # missing episode number -> ignored
]}


async def test_episodes_parses_season_episode_keys():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Shows/bbb/Episodes").mock(
            return_value=httpx.Response(200, json=EPISODES)
        )
        keys = await c.episodes("bbb")
    assert keys == {"S01E01", "S01E02", "S02E10"}


async def test_episodes_disabled_or_no_id_returns_empty():
    assert await JellyfinClient(JellyfinConfig()).episodes("bbb") == set()
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    assert await c.episodes("") == set()


async def test_episodes_error_returns_empty():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Shows/bbb/Episodes").mock(return_value=httpx.Response(500))
        assert await c.episodes("bbb") == set()


async def test_test_reports_server_name_and_version():
    client = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/System/Info").mock(
            return_value=httpx.Response(200, json={"ServerName": "omvnas", "Version": "10.10.3"}))
        assert await client.test() == (True, "omvnas · Jellyfin 10.10.3")


async def test_test_rejected_key():
    client = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="BAD"))
    with respx.mock:
        respx.get("http://jelly/System/Info").mock(return_value=httpx.Response(401))
        ok, message = await client.test()
    assert ok is False and "refusée" in message


async def test_test_error_never_echoes_the_key():
    client = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="JF-SECRET"))
    with respx.mock:
        respx.get("http://jelly/System/Info").mock(return_value=httpx.Response(500))
        ok, message = await client.test()
    assert ok is False
    assert "500" in message and "JF-SECRET" not in message


async def test_test_reports_unreachable_server_plainly():
    client = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/System/Info").mock(side_effect=httpx.ConnectError("[Errno 111] Connection refused"))
        ok, message = await client.test()
    assert ok is False and "injoignable" in message.lower() and "Errno" not in message


# Jellyfin 12 dropped the legacy ``api_key`` query parameter: the key must travel in the
# ``Authorization: MediaBrowser Token="..."`` header, and never in the URL.
async def test_every_call_authenticates_with_the_mediabrowser_header():
    client = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        routes = [
            respx.get("http://jelly/System/Info").mock(return_value=httpx.Response(200, json={})),
            respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json={"Items": []})),
            respx.post("http://jelly/Library/Refresh").mock(return_value=httpx.Response(204)),
            respx.get("http://jelly/Shows/abc/Episodes").mock(return_value=httpx.Response(200, json={"Items": []})),
        ]
        await client.test()
        await client.owned()
        await client.refresh()
        await client.episodes("abc")
    for route in routes:
        request = route.calls.last.request
        assert request.headers["Authorization"] == 'MediaBrowser Token="K"'
        assert "api_key" not in request.url.params


async def test_find_matching_exact_and_release_queries():
    sample = {"Items": [
        {"Id": "m1", "Type": "Movie", "Name": "Inception", "ProductionYear": 2010, "ProviderIds": {"Tmdb": "27205"}},
        {"Id": "s1", "Type": "Series", "Name": "Lost", "ProductionYear": 2004, "ProviderIds": {"Tmdb": "4607"}},
        {"Id": "m2", "Type": "Movie", "Name": "Avatar", "ProductionYear": 2009, "ProviderIds": {"Tmdb": "19995"}},
    ]}
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json=sample))

        # Exact title
        m1 = await c.find_matching("Inception")
        assert m1 is not None
        assert m1.id == "m1"
        assert m1.name == "Inception"
        assert m1.media_type == "movie"
        assert m1.year == 2010

        # Release string with year, quality, language
        m2 = await c.find_matching("Inception.2010.FRENCH.1080p.BluRay")
        assert m2 is not None
        assert m2.id == "m1"

        # Series with season/ep
        s1 = await c.find_matching("Lost S01E03 720p")
        assert s1 is not None
        assert s1.id == "s1"
        assert s1.name == "Lost"
        assert s1.media_type == "tv"

        # False positive rejection
        assert await c.find_matching("Avatar The Way of Water") is None
        assert await c.find_matching("Lost in Space") is None
        assert await c.find_matching("Gladiator") is None


async def test_find_matches_returns_multiple_franchise_items():
    sample = {"Items": [
        {"Id": "b1", "Type": "Movie", "Name": "Batman", "ProductionYear": 1989},
        {"Id": "b2", "Type": "Movie", "Name": "Batman Begins", "ProductionYear": 2005},
        {"Id": "b3", "Type": "Movie", "Name": "The Batman", "ProductionYear": 2022},
        {"Id": "b4", "Type": "Series", "Name": "Batman: The Animated Series", "ProductionYear": 1992},
        {"Id": "s1", "Type": "Movie", "Name": "Superman", "ProductionYear": 1978},
    ]}
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json=sample))

        matches = await c.find_matches("batman")
        assert len(matches) == 4
        # Batman (1989) is an exact match -> ranked first
        assert matches[0].id == "b1"
        assert {m.id for m in matches} == {"b1", "b2", "b3", "b4"}
        assert "s1" not in {m.id for m in matches}


async def test_find_matches_respects_limit():
    sample = {"Items": [
        {"Id": f"b{i}", "Type": "Movie", "Name": f"Batman {i}", "ProductionYear": 1990 + i}
        for i in range(10)
    ]}
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json=sample))

        matches = await c.find_matches("batman", limit=3)
        assert len(matches) == 3


async def test_find_matches_exact_query_single_result():
    sample = {"Items": [
        {"Id": "b1", "Type": "Movie", "Name": "Batman", "ProductionYear": 1989},
        {"Id": "b2", "Type": "Movie", "Name": "Batman Begins", "ProductionYear": 2005},
    ]}
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json=sample))

        matches = await c.find_matches("Batman Begins")
        assert len(matches) == 1
        assert matches[0].id == "b2"


async def test_get_items_requests_large_limit_and_original_title():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        route = respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json={"Items": [
            {"Id": "1", "Type": "Movie", "Name": "Nom Francais", "OriginalTitle": "Original Name", "ProductionYear": 2020}
        ]}))
        items = await c.get_items()
        assert len(items) == 1
        assert items[0].original_title == "Original Name"
        request = route.calls.last.request
        assert request.url.params["Limit"] == "10000"
        assert "OriginalTitle" in request.url.params["Fields"]


async def test_find_matches_via_original_title():
    sample = {"Items": [
        {"Id": "dk", "Type": "Movie", "Name": "Le Chevalier Noir", "OriginalTitle": "The Dark Knight", "ProductionYear": 2008},
    ]}
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json=sample))
        matches = await c.find_matches("The Dark Knight")
        assert len(matches) == 1
        assert matches[0].id == "dk"




async def test_series_paths_of_a_tmdb_id():
    sample = {"Items": [
        {"Id": "a", "Type": "Series", "Name": "Rick and Morty", "ProviderIds": {"Tmdb": "60625"},
         "Path": "/media/disk2/Rick.and.Morty", "RecursiveItemCount": 81},
        {"Id": "b", "Type": "Series", "Name": "Rick et Morty", "ProviderIds": {"Tmdb": "60625"},
         "Path": "/media/disk2/Rick et Morty", "RecursiveItemCount": 10},
        {"Id": "d", "Type": "Series", "Name": "Other", "ProviderIds": {"Tmdb": "1"}, "Path": "/media/disk2/Other"},
    ]}
    users = [{"Id": "u1", "Policy": {"IsAdministrator": False}}, {"Id": "u2", "Policy": {"IsAdministrator": True}}]
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Users").mock(return_value=httpx.Response(200, json=users))
        route = respx.get("http://jelly/Users/u2/Items").mock(return_value=httpx.Response(200, json=sample))
        paths = await c.series_paths(60625)
    assert paths == [("/media/disk2/Rick.and.Morty", 81), ("/media/disk2/Rick et Morty", 10)]
    assert route.calls[0].request.url.params["IncludeItemTypes"] == "Series"


async def test_series_paths_counts_episodes_through_a_user():
    # Seen in production: /Items without a user leaves RecursiveItemCount out, so both
    # folders of Tulsa King counted 0 and the smaller one (first by name) was chosen.
    no_counts = {"Items": [
        {"Id": "a", "Type": "Series", "ProviderIds": {"Tmdb": "153312"}, "Path": "/media/disk2/Tulsa King"},
        {"Id": "b", "Type": "Series", "ProviderIds": {"Tmdb": "153312"}, "Path": "/media/disk2/Tulsa.King"},
    ]}
    counted = {"Items": [
        {"Id": "a", "Type": "Series", "ProviderIds": {"Tmdb": "153312"}, "Path": "/media/disk2/Tulsa King",
         "RecursiveItemCount": 6},
        {"Id": "b", "Type": "Series", "ProviderIds": {"Tmdb": "153312"}, "Path": "/media/disk2/Tulsa.King",
         "RecursiveItemCount": 29},
    ]}
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        items_route = respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json=no_counts))
        respx.get("http://jelly/Users").mock(return_value=httpx.Response(200, json=[{"Id": "u1"}]))
        respx.get("http://jelly/Users/u1/Items").mock(return_value=httpx.Response(200, json=counted))
        paths = await c.series_paths(153312)
    assert sorted(paths, key=lambda p: -p[1])[0] == ("/media/disk2/Tulsa.King", 29)
    assert not items_route.called


async def test_series_paths_without_users_falls_back_to_items():
    sample = {"Items": [{"Id": "a", "Type": "Series", "ProviderIds": {"Tmdb": "1"}, "Path": "/tv/Show"}]}
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Users").mock(return_value=httpx.Response(403))
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json=sample))
        assert await c.series_paths(1) == [("/tv/Show", 0)]


async def test_series_paths_tells_an_outage_from_no_folder():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Users").mock(return_value=httpx.Response(500))
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(500))
        assert await c.series_paths(60625) is None
    with respx.mock:
        respx.get("http://jelly/Users").mock(return_value=httpx.Response(200, json=[{"Id": "u1"}]))
        respx.get("http://jelly/Users/u1/Items").mock(return_value=httpx.Response(200, json={"Items": []}))
        assert await c.series_paths(60625) == []
    assert await JellyfinClient(JellyfinConfig()).series_paths(1) is None


async def test_series_paths_skips_users_who_do_not_see_every_library():
    # A user without every library would answer "no folder" ([]) for a show they cannot see:
    # series_folder would then remember a made-up folder, duplicating the show for good.
    users = [{"Id": "admin", "Policy": {"IsAdministrator": True, "EnableAllFolders": False}},
             {"Id": "off", "Policy": {"EnableAllFolders": True, "IsDisabled": True}},
             {"Id": "all", "Policy": {"EnableAllFolders": True}}]
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Users").mock(return_value=httpx.Response(200, json=users))
        route = respx.get("http://jelly/Users/all/Items").mock(return_value=httpx.Response(200, json={"Items": []}))
        assert await c.series_paths(1) == []
    assert route.called


async def test_series_paths_without_a_suitable_user_uses_items():
    users = [{"Id": "u", "Policy": {"EnableAllFolders": False}}]
    sample = {"Items": [{"Id": "a", "Type": "Series", "ProviderIds": {"Tmdb": "1"}, "Path": "/tv/Show"}]}
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Users").mock(return_value=httpx.Response(200, json=users))
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json=sample))
        assert await c.series_paths(1) == [("/tv/Show", 0)]


async def test_series_paths_forgets_a_user_who_is_gone():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Users").mock(return_value=httpx.Response(200, json=[{"Id": "u1"}]))
        respx.get("http://jelly/Users/u1/Items").mock(return_value=httpx.Response(404))
        assert await c.series_paths(1) is None  # an outage, never "no folder"
    c._series_cache = None  # 30 s later
    with respx.mock:
        users = respx.get("http://jelly/Users").mock(return_value=httpx.Response(200, json=[{"Id": "u2"}]))
        respx.get("http://jelly/Users/u2/Items").mock(return_value=httpx.Response(200, json={"Items": []}))
        assert await c.series_paths(1) == []
    assert users.called


async def test_series_paths_reads_the_users_once():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        users = respx.get("http://jelly/Users").mock(return_value=httpx.Response(200, json=[{"Id": "u1"}]))
        respx.get("http://jelly/Users/u1/Items").mock(return_value=httpx.Response(200, json={"Items": []}))
        await c.series_paths(1)
        c._series_cache = None  # 30 s later
        await c.series_paths(1)
    assert users.call_count == 1


async def test_series_paths_odd_users_answer_is_retried():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    sample = {"Items": []}
    with respx.mock:
        respx.get("http://jelly/Users").mock(return_value=httpx.Response(200, json={"oops": 1}))
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json=sample))
        assert await c.series_paths(1) == []
    assert c._user_id is None  # not cached: the next refresh asks again


async def test_series_list_carries_names_years_and_folders():
    sample = {"Items": [
        {"Id": "a", "Type": "Series", "Name": "Ça : Bienvenue à Derry", "OriginalTitle": "IT: Welcome to Derry",
         "ProductionYear": 2025, "ProviderIds": {"Tmdb": "200875"},
         "Path": "/media/disk2/IT.Welcome.to.Derry.S01", "RecursiveItemCount": 8},
    ]}
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Users").mock(return_value=httpx.Response(200, json=[{"Id": "u1"}]))
        route = respx.get("http://jelly/Users/u1/Items").mock(return_value=httpx.Response(200, json=sample))
        shows = await c.series_list()
    assert shows == [JellyfinSeries(tmdb_id="200875", name="Ça : Bienvenue à Derry",
                                    original_title="IT: Welcome to Derry", year=2025,
                                    path="/media/disk2/IT.Welcome.to.Derry.S01", episodes=8)]
    assert "OriginalTitle" in route.calls[0].request.url.params["Fields"]
    assert "ProductionYear" in route.calls[0].request.url.params["Fields"]
    assert await JellyfinClient(JellyfinConfig()).series_list() is None


async def test_owned_or_none_tells_unreachable_from_empty():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(503))
        assert await c.owned_or_none() is None
        assert await c.owned() == {}
    with respx.mock:
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json={"Items": []}))
        assert await c.owned_or_none() == {}


async def test_owned_or_none_disabled_is_empty():
    assert await JellyfinClient(JellyfinConfig()).owned_or_none() == {}


async def test_episodes_or_none_tells_unreachable_from_empty():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Shows/x/Episodes").mock(side_effect=httpx.ConnectError("down"))
        assert await c.episodes_or_none("x") is None
        assert await c.episodes("x") == set()
    with respx.mock:
        respx.get("http://jelly/Shows/x/Episodes").mock(return_value=httpx.Response(
            200, json={"Items": [{"ParentIndexNumber": 1, "IndexNumber": 2}]}))
        assert await c.episodes_or_none("x") == {"S01E02"}


async def test_items_or_none_tells_down_from_empty():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(503))
        assert await c.items_or_none() is None
    with respx.mock:
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json=SAMPLE))
        items = await c.items_or_none()
    assert items is not None and [i.name for i in items] == ["Dune", "GoT", "NoProvider"]


async def test_double_episode_file_covers_all_its_episodes():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        respx.get("http://jelly/Shows/s1/Episodes").mock(return_value=httpx.Response(200, json={"Items": [
            {"ParentIndexNumber": 1, "IndexNumber": 1, "IndexNumberEnd": 2},
            {"ParentIndexNumber": 1, "IndexNumber": 3, "IndexNumberEnd": None},
            {"ParentIndexNumber": 1, "IndexNumber": 5, "IndexNumberEnd": 1},  # nonsense: itself only
        ]}))
        assert await c.episodes_or_none("s1") == {"S01E01", "S01E02", "S01E03", "S01E05"}


async def test_jellyfin_collections_are_not_series():
    # Jellyfin answers with its own collections too, whatever IncludeItemTypes asks for. Their
    # TMDB id is a saga's: read as a series, it could be the id of a real, unrelated show.
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    rows = {"Items": [*SAMPLE["Items"], {"Id": "box", "Type": "BoxSet", "Name": "Dune - Saga",
                                         "ProviderIds": {"Tmdb": "726871"}}]}
    with respx.mock:
        respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json=rows))
        assert "box" not in [i.id for i in await c.items_or_none() or []]
        assert "tv:726871" not in await c.owned()
        assert "box" not in [i.id for i in await c.search_items("dune")]


async def test_movies_of_a_collection_are_listed():
    # Jellyfin answers with the collection *instead of* its movies unless told not to: 125 movies
    # of a real library were invisible (shown as missing, hence ready to be downloaded again).
    def answer(request):
        if request.url.path == "/Users":
            return httpx.Response(200, json=[{"Id": "u", "Name": "ann", "Policy": {"EnableAllFolders": True}}])
        assert request.url.params.get("CollapseBoxSetItems") == "false", str(request.url)
        return httpx.Response(200, json=SAMPLE)

    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    with respx.mock:
        route = respx.get(url__startswith="http://jelly/").mock(side_effect=answer)
        assert "movie:438631" in await c.owned()
        await c.search_items("dune")
        await c.series_list()
        await c.watched()
        asked = {call.request.url.params.get("IncludeItemTypes") for call in route.calls}
    assert {"Movie,Series", "Series", "Movie,Series,Episode"} <= asked


async def test_calls_share_one_connection():
    opened = 0

    async def answer(reader, writer):
        nonlocal opened
        opened += 1
        while await reader.readline():
            while (await reader.readline()).strip():
                pass
            writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 12\r\n\r\n{"Items":[]}')
            await writer.drain()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    client = JellyfinClient(JellyfinConfig(url=f"http://127.0.0.1:{port}", api_key="k"))
    try:
        for item in ("a", "b", "c"):
            assert await client.episodes_or_none(item) == set()
    finally:
        await client._client.aclose()
        server.close()
    assert opened == 1


async def test_movie_files_give_paths_and_tmdb_ids():
    c = JellyfinClient(JellyfinConfig(url="http://jelly", api_key="K"))
    rows = {"Items": [{"Id": "m", "Type": "Movie", "Name": "Dune", "Path": "/media/a.mkv",
                       "ProviderIds": {"Tmdb": "438631"}, "MediaSources": [{"Path": "/media/b.mkv", "Size": 5}]}]}
    with respx.mock:
        route = respx.get("http://jelly/Items").mock(return_value=httpx.Response(200, json=rows))
        [film] = await c.movie_files() or []
        assert (film.tmdb_id, film.paths) == ("438631", ("/media/a.mkv", "/media/b.mkv"))
        assert route.calls.last.request.url.params["CollapseBoxSetItems"] == "false"
        route.mock(return_value=httpx.Response(500))
        assert await c.movie_files() is None
    assert await JellyfinClient(JellyfinConfig()).movie_files() == []
