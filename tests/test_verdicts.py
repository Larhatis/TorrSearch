from datetime import UTC, datetime, timedelta

from torsearch.db.database import Database
from torsearch.models import Category, SearchResult
from torsearch.monitor.verdicts import SearchVerdicts, reason_label

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _r(title, seeders=10):
    return SearchResult(title=title, size=1, seeders=seeders, leechers=0, source="trk",
                        category=Category.MOVIES, download_url="magnet:?xt=urn:btih:" + title)


class CountingCollection:
    """A collection that counts writes."""

    def __init__(self):
        self.data, self.writes = {}, 0

    def items(self):
        return list(self.data.items())

    def get(self, key):
        return self.data.get(key)

    def upsert(self, key, value):
        self.writes += 1
        self.data[key] = value

    def delete(self, key):
        self.writes += 1
        self.data.pop(key, None)


def test_reason_labels():
    assert reason_label("unsupported_language:vo") == "VO seule"
    assert reason_label("too_large") == "trop gros"
    assert reason_label("too_large_episode") == "trop gros par episode"
    assert reason_label("excluded_word:stv") == "mot exclu stv"
    assert reason_label("unsupported_quality:720p") == "qualite 720p hors profil"
    assert reason_label("banned_source:cam") == "source CAM"
    assert reason_label("title_mismatch") == "autre titre"
    assert reason_label("already_have") == "episodes deja la"
    assert reason_label("unknown_language") == "langue non indiquee"
    assert reason_label("something_new") == "something_new"  # unknown code: shown as is


def test_record_counts_reasons_and_keeps_ten_refusals_best_first():
    verdicts = SearchVerdicts()
    rejections = ([(_r(f"Other.{i}", seeders=99), "title_mismatch") for i in range(5)]
                  + [(_r(f"Dune.VO.{i}", seeders=i), "unsupported_language:vo") for i in range(9)])
    verdicts.record("movie:1", NOW, results=14, rejections=rejections, chosen=[], sent=[])
    v = verdicts.get("movie:1")
    assert v.results == 14
    assert v.reasons == {"VO seule": 9, "autre titre": 5}
    assert v.top_reasons == [("VO seule", 9), ("autre titre", 5)]
    assert len(v.refused) == 10
    assert v.refused[0] == ("Dune.VO.8", "VO seule")  # most sources first...
    assert v.refused[-1][1] == "autre titre"  # ...other works last: noise


def test_summary_lines():
    verdicts = SearchVerdicts()
    verdicts.record("a", NOW, results=0, rejections=[], chosen=[], sent=[])
    verdicts.record("b", NOW, results=3, rejections=[(_r("x"), "too_large")] * 3, chosen=[], sent=[])
    verdicts.record("c", NOW, results=3, rejections=[], chosen=["R1", "R2"], sent=["R1", "R2"])
    verdicts.record("d", NOW, results=3, rejections=[], chosen=["R1"], sent=[])
    assert verdicts.get("a").summary == "aucun resultat sur les trackers"
    assert verdicts.get("b").summary == "3 resultats, aucun retenu"
    assert verdicts.get("c").summary == "3 resultats, 2 releases envoyees"
    assert verdicts.get("d").summary == "3 resultats, envoi a Transmission echoue"


def test_record_keeps_the_postponement_and_block_writes_once():
    c = CountingCollection()
    verdicts = SearchVerdicts(c)
    verdicts.block("tv:1", "jellyfin", NOW)
    verdicts.block("tv:1", "jellyfin", NOW + timedelta(minutes=30))
    assert c.writes == 1
    verdicts.record("tv:1", NOW, results=1, rejections=[], chosen=[], sent=[])
    assert verdicts.get("tv:1").blocked == "jellyfin"
    assert verdicts.get("tv:1").blocked_label == "Jellyfin injoignable"
    verdicts.unblock("tv:1")
    assert verdicts.get("tv:1").blocked is None
    writes = c.writes
    verdicts.unblock("tv:1")
    verdicts.unblock("movie:9")
    assert c.writes == writes  # nothing to unblock: no write


def test_block_without_search_yet():
    verdicts = SearchVerdicts()
    verdicts.block("movie:1", "disk", NOW)
    v = verdicts.get("movie:1")
    assert v.blocked_label == "disque plein" and v.at is None


def test_forget_and_reload_from_the_database(tmp_path):
    db = Database(tmp_path / "t.db")
    SearchVerdicts(db.collection("search_verdicts")).record(
        "movie:1", NOW, results=2, rejections=[(_r("Dune.ENG"), "unsupported_language:vo")], chosen=[], sent=[])
    again = SearchVerdicts(db.collection("search_verdicts"))
    assert again.get("movie:1").refused == [("Dune.ENG", "VO seule")]
    assert again.get("movie:1").at == NOW
    again.forget("movie:1")
    assert SearchVerdicts(db.collection("search_verdicts")).get("movie:1") is None


def test_summary_shows_failed_sends_next_to_the_sent_ones():
    verdicts = SearchVerdicts()
    verdicts.record("tv:1", NOW, results=5, rejections=[], chosen=["R1", "R2", "R3"], sent=["R1"])
    assert verdicts.get("tv:1").summary == "5 resultats, 1 release envoyee, 2 en echec"


def test_unblock_forgets_a_work_that_was_never_searched():
    c = CountingCollection()
    verdicts = SearchVerdicts(c)
    verdicts.block("tv:1", "jellyfin", NOW)
    verdicts.unblock("tv:1")
    assert verdicts.get("tv:1") is None  # nothing left to explain: no empty section
    assert "tv:1" not in c.data


def test_trackers_down_keeps_its_start_until_a_search_answers():
    verdicts = SearchVerdicts()
    verdicts.record("movie:1", NOW, results=0, rejections=[], chosen=[], sent=[], trackers_down=True)
    v = verdicts.get("movie:1")
    assert v.summary == "trackers injoignables" and v.blocked_label == "trackers injoignables"
    verdicts.unblock("movie:1")  # the next pass starts: the outage still holds
    later = NOW + timedelta(hours=1)
    verdicts.record("movie:1", later, results=0, rejections=[], chosen=[], sent=[], trackers_down=True)
    assert verdicts.get("movie:1").blocked_at == NOW  # since the start of the outage
    verdicts.record("movie:1", later, results=2, rejections=[], chosen=[], sent=[])
    assert verdicts.get("movie:1").blocked is None


def test_send_postponed_for_disk_space_is_not_a_failure():
    verdicts = SearchVerdicts()
    verdicts.block("tv:1", "disk", NOW)  # refused for disk space during this pass
    verdicts.record("tv:1", NOW, results=5, rejections=[], chosen=["R1", "R2"], sent=["R1"])
    assert verdicts.get("tv:1").summary == "5 resultats, 1 release envoyee, 1 reportee"
