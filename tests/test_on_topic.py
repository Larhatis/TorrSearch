import pytest

from torsearch.models import Category, SearchResult
from torsearch.search.relevance import compute_relevance, is_on_topic


@pytest.mark.parametrize("title, query", [
    ("Dune.2021.MULTI.1080p.BluRay", "Dune"),
    ("Dune.2021.MULTI.1080p.BluRay", "dune 2021"),
    ("Dune.2022.MULTI.1080p", "dune 2021"),              # one year off: release dates drift
    ("Le.Comte.de.Monte-Cristo.2024.FRENCH.1080p", "comte de monte cristo"),
    ("Comte.de.Monte.Cristo.2024.1080p", "Le Comte de Monte Cristo"),  # articles are optional
    ("Amelie.2001.1080p", "Amélie"),                     # accents ignored
    ("Spiderman.No.Way.Home.2021.1080p", "Spider-Man No Way Home"),
    ("Dune.Part.II.2024.1080p", "dune part 2"),          # numeral synonyms
    ("The.Office.S01E01.720p", "the office s01e01"),     # episode tokens are not title words
    ("Inception.2010.2160p.UHD", "inception 4k"),        # resolution tokens are not title words
])
def test_on_topic(title, query):
    assert is_on_topic(title, query)


@pytest.mark.parametrize("title, query", [
    ("Gladiator.2000.1080p", "dune"),
    ("Dune.1984.1080p", "dune 2021"),                    # another work of the same name
    ("Monte.Carlo.2011.1080p", "comte de monte cristo"),
    ("La.Proie.D.Une.Ombre.2021.MULTI.1080p", "dune 2021"),  # "d'une" glued is not "dune"
    ("La.Vengeance.D.Une.Mere.2021.1080p", "Dune"),
])
def test_off_topic(title, query):
    assert not is_on_topic(title, query)


def test_empty_query_keeps_everything():
    assert is_on_topic("Anything.2020", "   ")


@pytest.mark.parametrize("query", ["Blade Runner 2049", "Blade Runner 2049 2017"])
def test_a_year_in_the_title_is_not_the_release_year(query):
    good, other = "Blade.Runner.2049.2017.MULTi.1080p-GRP", "Blade.Runner.1982.MULTi.1080p-GRP"
    assert is_on_topic(good, query)
    assert not is_on_topic(other, query)
    best, worse = (SearchResult(title=t, size=1, seeders=1, leechers=0, source="t", category=Category.MOVIES,
                                download_url=t) for t in (good, other))
    assert compute_relevance(best, query) > compute_relevance(worse, query)


def test_ampersand_and_its_words_are_the_same():
    assert is_on_topic("Fast.and.Furious.2009.1080p", "Fast & Furious")
    assert is_on_topic("Lilo.Stitch.2025.1080p", "Lilo & Stitch")
