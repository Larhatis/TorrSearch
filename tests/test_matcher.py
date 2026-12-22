from __future__ import annotations

import pytest

from torsearch.parser.release import parse_release
from torsearch.search.matcher import match_media_title


def test_series_strict_matching_avoids_false_positives():
    rel_lost = parse_release("Lost.S01E03.FRENCH.720p.WEB-DL.x264")
    assert match_media_title(rel_lost, target_title="Lost", is_series=True) is True

    rel_lost_in_space = parse_release("Lost.in.Space.S01E03.FRENCH.720p.WEB-DL.x264")
    assert match_media_title(rel_lost_in_space, target_title="Lost", is_series=True) is False


def test_movie_strict_matching_avoids_sequels():
    rel_avatar1 = parse_release("Avatar.2009.FRENCH.1080p.BluRay.x264")
    assert match_media_title(rel_avatar1, target_title="Avatar", target_year=2009) is True

    rel_avatar2 = parse_release("Avatar.The.Way.of.Water.2022.MULTi.1080p")
    assert match_media_title(rel_avatar2, target_title="Avatar", target_year=2009) is False

    rel_dune2 = parse_release("Dune.Part.Two.2024.FRENCH.1080p")
    assert match_media_title(rel_dune2, target_title="Dune", target_year=2021) is False


def test_movie_year_tolerance():
    # Year matches or delta <= 1 is accepted
    rel_exact = parse_release("Gladiator.2000.1080p.BluRay")
    assert match_media_title(rel_exact, target_title="Gladiator", target_year=2000) is True

    rel_delta = parse_release("Gladiator.2001.1080p.BluRay")
    assert match_media_title(rel_delta, target_title="Gladiator", target_year=2000) is True

    rel_bad_year = parse_release("Gladiator.1990.1080p.BluRay")
    assert match_media_title(rel_bad_year, target_title="Gladiator", target_year=2000) is False

    # If release doesn't state year, title match is sufficient
    rel_no_year = parse_release("Gladiator.1080p.BluRay")
    assert match_media_title(rel_no_year, target_title="Gladiator", target_year=2000) is True


def test_original_title_matching():
    rel_got = parse_release("Game.of.Thrones.S01E01.MULTi.1080p")
    assert match_media_title(
        rel_got,
        target_title="Le Trône de Fer",
        target_original_title="Game of Thrones",
        is_series=True,
    ) is True

    rel_french = parse_release("Le.Trone.de.Fer.S01E01.FRENCH.720p")
    assert match_media_title(
        rel_french,
        target_title="Le Trône de Fer",
        target_original_title="Game of Thrones",
        is_series=True,
    ) is True


def test_accents_and_punctuation_normalization():
    rel_amelie = parse_release("Le.Fabuleux.Destin.d.Amelie.Poulain.2001.FRENCH.1080p")
    assert match_media_title(
        rel_amelie,
        target_title="Le Fabuleux Destin d'Amélie Poulain",
        target_year=2001,
    ) is True

    rel_spiderman = parse_release("Spider-Man.No.Way.Home.2021.MULTi.1080p")
    assert match_media_title(
        rel_spiderman,
        target_title="Spider-Man: No Way Home",
        target_year=2021,
    ) is True

    rel_swat = parse_release("S.W.A.T.S01E01.720p")
    assert match_media_title(rel_swat, target_title="S.W.A.T.", is_series=True) is True


@pytest.mark.parametrize("name, title, original, year", [
    ("Blade.Runner.2049.2017.MULTi.1080p.BluRay.x264-GRP", "Blade Runner 2049", None, "2017"),
    ("Blade Runner 2049 (2017) MULTi 1080p", "Blade Runner 2049", None, "2017"),
    ("Wonder.Woman.1984.2020.MULTi.1080p.WEB-GRP", "Wonder Woman 1984", None, "2020"),
    ("Wonder.Woman.1984.MULTi.1080p.WEB-GRP", "Wonder Woman 1984", None, "2020"),  # no release year
    ("1917.2019.MULTi.1080p-GRP", "1917", None, "2019"),
    ("1917.MULTi.1080p-GRP", "1917", None, "2019"),
    ("2012.2009.MULTi.1080p-GRP", "2012", None, "2009"),
    ("2001.A.Space.Odyssey.1968.MULTi.2160p-GRP", "2001 : L'Odyssée de l'espace", "2001: A Space Odyssey", "1968"),
    ("The.French.Dispatch.2021.FRENCH.1080p-GRP", "The French Dispatch", None, "2021"),
    ("Lilo.et.Stitch.2025.MULTi.1080p-GRP", "Lilo & Stitch", None, "2025"),
    ("Fast.and.Furious.2009.MULTi.1080p-GRP", "Fast & Furious", None, "2009"),
    ("Deadpool.Wolverine.2024.MULTi.1080p-GRP", "Deadpool & Wolverine", None, "2024"),
    ("Coeurs.Noirs.2023.FRENCH.1080p-GRP", "Cœurs noirs", None, "2023"),
    ("ET.L.Extra.Terrestre.1982.MULTi.1080p-GRP", "E.T. l'extra-terrestre", None, "1982"),
])
def test_titles_holding_a_year_a_label_or_a_ligature(name, title, original, year):
    assert match_media_title(parse_release(name), title, original, year)


@pytest.mark.parametrize("name, title, year", [
    ("Dune.1984.MULTi.1080p-GRP", "Dune", "2021"),
    ("Blade.Runner.1982.MULTi.1080p-GRP", "Blade Runner 2049", "2017"),
    ("Blade.Runner.2049.2017.MULTi.1080p-GRP", "Blade Runner", "1982"),
])
def test_another_work_is_still_refused(name, title, year):
    assert not match_media_title(parse_release(name), title, None, year)


@pytest.mark.parametrize("name, accepted", [
    ("Shogun.1980.S01E01.FRENCH.1080p-GRP", False),   # an older show of the same name
    ("Shogun.2024.S01E01.FRENCH.1080p-GRP", True),
    ("Shogun.2023.S01E01.FRENCH.1080p-GRP", True),    # one year early: air dates drift
    ("Shogun.2026.S02E01.FRENCH.1080p-GRP", True),    # the season's own year
    ("Shogun.S01E01.FRENCH.1080p-GRP", True),
])
def test_a_series_refuses_an_older_show_of_the_same_name(name, accepted):
    assert match_media_title(parse_release(name), "Shogun", None, "2024", is_series=True) is accepted
