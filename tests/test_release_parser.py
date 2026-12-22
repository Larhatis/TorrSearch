import pytest

from torsearch.parser.release import parse_release


def test_parse_movie_french_bluray():
    rel = parse_release("Inception.2010.TRUEFRENCH.1080p.BluRay.x264-CiNE")
    assert rel.clean_title == "Inception"
    assert rel.year == 2010
    assert rel.resolution == "1080p"
    assert rel.source == "bluray"
    assert not rel.is_banned_source
    assert rel.language == "vff"
    assert rel.codec == "x264"
    assert rel.episodes == set()


def test_parse_movie_multi_4k_webdl():
    rel = parse_release("Avatar.The.Way.of.Water.2022.MULTi.TRUEFRENCH.2160p.WEB-DL.H.265-FLUX")
    assert rel.clean_title == "Avatar The Way of Water"
    assert rel.year == 2022
    assert rel.resolution == "2160p"
    assert rel.source == "web-dl"
    assert not rel.is_banned_source
    assert rel.language == "multi"
    assert rel.codec == "h265"


def test_parse_banned_sources_cam_ts_scr():
    rel_cam = parse_release("Dune.Part.Two.2024.FRENCH.CAM.XViD-BAD")
    assert rel_cam.is_banned_source is True
    assert rel_cam.source == "cam"

    rel_ts = parse_release("The.Batman.2022.TELESYNC.1080p.H264-TS")
    assert rel_ts.is_banned_source is True
    assert rel_ts.source == "ts"

    rel_tc = parse_release("Oppenheimer.2023.TELECINE.720p")
    assert rel_tc.is_banned_source is True
    assert rel_tc.source == "tc"

    rel_scr = parse_release("Top.Gun.Maverick.2022.DVDSCR.x264")
    assert rel_scr.is_banned_source is True
    assert rel_scr.source == "screener"


def test_parse_series_episode_and_season_pack():
    rel_ep = parse_release("Lost.S01E03.FRENCH.720p.WEB-DL.x264-EXTREME")
    assert rel_ep.clean_title == "Lost"
    assert rel_ep.episodes == {"S01E03"}
    assert rel_ep.resolution == "720p"
    assert rel_ep.language == "vf"
    assert not rel_ep.is_banned_source

    rel_pack = parse_release("Severance.S01.COMPLETE.MULTi.1080p.WEB-DL.x265-ARTE")
    assert rel_pack.clean_title == "Severance"
    assert rel_pack.episodes == {"S01"}
    assert rel_pack.language == "multi"
    assert rel_pack.resolution == "1080p"


def test_parse_languages():
    assert parse_release("Show.S01E01.MULTi.1080p").language == "multi"
    assert parse_release("Show.S01E01.TRUEFRENCH.1080p").language == "vff"
    assert parse_release("Show.S01E01.VFF.1080p").language == "vff"
    assert parse_release("Show.S01E01.VFQ.1080p").language == "vfq"
    assert parse_release("Show.S01E01.FRENCH.1080p").language == "vf"
    assert parse_release("Show.S01E01.VF.1080p").language == "vf"
    assert parse_release("Show.S01E01.VOSTFR.1080p").language == "vostfr"
    assert parse_release("Show.S01E01.SUBFRENCH.1080p").language == "vostfr"
    assert parse_release("Show.S01E01.ENGLISH.1080p").language == "vo"
    assert parse_release("Show.S01E01.1080p").language == "unknown"


def test_parse_preserves_special_title_words():
    rel = parse_release("Mr.Robot.S01E01.FRENCH.1080p.WEB-DL")
    assert rel.clean_title == "Mr Robot"
    assert rel.episodes == {"S01E01"}


def test_4klight_is_2160p():
    from torsearch.parser.release import parse_release

    assert parse_release("The.Dog.Stars.2026.MULTi.VF2.4KLight.DV.HDR10+.WEBRip-BATGirl").resolution == "2160p"


def test_long_running_episode_cuts_the_title():
    rel = parse_release("One.Piece.S01E1089.VOSTFR.1080p.WEB")
    assert rel.clean_title == "One Piece"
    assert rel.episodes == {"S01E1089"}


def test_hdr_dolby_vision_and_bit_depth():
    rel = parse_release("Fallout.S02E01.MULTi.DV.HDR10+.2160p.WEBRip.x265.10bit-BATGirl.mkv")
    assert rel.hdr == ("DV", "HDR10+")
    assert rel.bit_depth == 10
    assert rel.group == "BATGirl"


def test_plain_hdr_and_bracketed_group():
    rel = parse_release("Show.S01E05.MULTi.4Klight.HDR.WEBRip.EAC3.x265-[PSA]-BATGirl.mkv")
    assert rel.hdr == ("HDR",)
    assert rel.group == "BATGirl"


def test_no_hdr_no_group():
    rel = parse_release("Some Movie 2020 1080p WEB H264")
    assert rel.hdr == () and rel.bit_depth is None and rel.group is None


def test_dvdrip_is_not_dolby_vision():
    assert parse_release("Old.Film.1999.DVDRip.XviD-GRP").hdr == ()


def test_hdr10plus_spelled_out_and_ten_bits():
    rel = parse_release("Film.2024.MULTI.VFF.2160p.4KLight.DV.HDR10Plus.AC3.5.1.H265-Slay3R")
    assert rel.hdr == ("DV", "HDR10+")
    assert parse_release("Show.S01E01.1080p.WEBrip.10.bits.x265-TyHD").bit_depth == 10


def test_french_markers_seen_on_trackers():
    assert parse_release("La.Technique.Du.Chinois.2005.VFI.1080p.WEBRip.AV1-Notag").language == "vff"
    assert parse_release("Show.S01E01.VF2.1080p.WEB.H265-GRP").language == "vff"
    assert parse_release("The.Dog.Stars.2026.1080p.FR.EN.X264.AC3-mHDgz").language == "vf"
    assert parse_release("Intouchables (2011) FR [1080p] BluRay x264-PopHD").language == "vf"


def test_french_subtitles_are_not_french_audio():
    assert parse_release("Show.S01E01.VOST.FR.1080p.WEB").language == "vostfr"
    for name in ("Show.S01E01.1080p.WEB.SUB.FR-GRP", "Show.S01E01.1080p.WEB.FR.SUBS-GRP",
                 "Show.S01E01.1080p.WEB.ST.FR-GRP"):
        assert parse_release(name).language == "unknown"


@pytest.mark.parametrize("name, year, language, banned", [
    ("Cam.2018.MULTi.1080p.WEB-GRP", 2018, "multi", False),       # the title is not a source
    ("Movie.2018.CAM.FRENCH-GRP", 2018, "vf", True),
    ("Movie.CAM.2018.FRENCH.1080p.WEB-GRP", 2018, "vf", True),    # never miss a real one
    ("The.French.Dispatch.2021.ENGLISH.1080p-GRP", 2021, "vo", False),
    ("Movie.FRENCH.2019.1080p.WEB-GRP", 2019, "vf", False),       # label before the year
    ("Movie.2019.MULTi.Remastered.2021.1080p-GRP", 2019, "multi", False),
    ("Movie (2019) MULTi 1080p", 2019, "multi", False),
    ("Trilogy.2001-2003.MULTi.1080p-GRP", 2001, "multi", False),
    ("Show.S01E01.2024.MULTi.1080p-GRP", 2024, "multi", False),
])
def test_labels_are_read_after_the_title(name, year, language, banned):
    r = parse_release(name)
    assert (r.year, r.language, r.is_banned_source) == (year, language, banned)
    assert r.clean_title in ("Cam", "Movie", "The French Dispatch", "Trilogy", "Show")
