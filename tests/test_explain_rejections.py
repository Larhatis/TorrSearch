from torsearch.models import Category, SearchResult
from torsearch.search.decision import explain_rejections

GB = 1024 ** 3


def _r(title, size=2 * GB, seeders=20):
    return SearchResult(title=title, size=size, seeders=seeders, leechers=0, source="trk",
                        category=Category.MOVIES, download_url=f"magnet:?xt=urn:btih:{title}",
                        infohash=title)


def _codes(rejections):
    return {r.title: code for r, code in rejections}


def test_movie_rejections_give_the_reason_of_each_refusal():
    results = [_r("Dune.2024.1080p.ENG.WEB"), _r("Dune.2024.2160p.MULTi.REMUX", size=80 * GB),
               _r("Dune.2024.1080p.MULTi.WEB")]
    codes = _codes(explain_rejections(results, target_title="Dune", target_year="2024", max_size=40 * GB))
    assert codes == {
        "Dune.2024.1080p.ENG.WEB": "unsupported_language:vo",
        "Dune.2024.2160p.MULTi.REMUX": "too_large",
    }  # the acceptable release is not listed


def test_series_release_without_episode_is_not_an_episode():
    codes = _codes(explain_rejections([_r("Show.2024.1080p.MULTi.WEB")], target_title="Show",
                                      is_series=True, missing_episodes={"S01E01"}))
    assert codes == {"Show.2024.1080p.MULTi.WEB": "not_episode"}


def test_series_pack_too_large_per_episode():
    pack = _r("Show.S01.1080p.MULTi.WEB", size=40 * GB)
    missing = {f"S01E{n:02d}" for n in range(1, 11)}
    codes = _codes(explain_rejections([pack], target_title="Show", is_series=True,
                                      missing_episodes=missing, max_episode_size=2 * GB))
    assert codes == {"Show.S01.1080p.MULTi.WEB": "too_large_episode"}


def test_series_release_covering_nothing_missing_is_already_had():
    codes = _codes(explain_rejections([_r("Show.S01E01.1080p.MULTi.WEB")], target_title="Show",
                                      is_series=True, missing_episodes={"S01E02"},
                                      have_episodes={"S01E01"}))
    assert codes == {"Show.S01E01.1080p.MULTi.WEB": "already_have"}


def test_series_release_for_a_missing_episode_is_not_listed():
    assert explain_rejections([_r("Show.S01E02.1080p.MULTi.WEB")], target_title="Show", is_series=True,
                              missing_episodes={"S01E02"}, have_episodes={"S01E01"}) == []
