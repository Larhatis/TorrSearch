from datetime import UTC, datetime, timedelta

from fakes import CtxBase, SearchBase

from torsearch.config import Config, IndexerConfig, MonitorConfig
from torsearch.db.database import Database
from torsearch.indexers.base import RateLimited
from torsearch.models import Category
from torsearch.monitor.history import MonitorHistory
from torsearch.search.outages import TrackerOutages
from torsearch.search.service import SearchService

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


class Indexer:
    def __init__(self, name, error=None):
        self.name = name
        self.enabled = True
        self.error = error

    async def search(self, query, category):
        if self.error:
            raise self.error
        return []


# --- TrackerOutages: since when a tracker fails without a single success ---

def test_a_tracker_failing_for_a_day_is_down():
    outages = TrackerOutages()
    outages.failed("trk", "DNS error", NOW - timedelta(hours=25))
    outages.failed("trk", "DNS error", NOW)
    assert outages.down(["trk"], NOW) == [("trk", NOW - timedelta(hours=25), "DNS error")]


def test_a_short_outage_is_not_reported():
    outages = TrackerOutages()
    outages.failed("trk", "timeout", NOW - timedelta(hours=3))
    assert outages.down(["trk"], NOW) == []


def test_one_success_ends_the_outage():
    outages = TrackerOutages()
    outages.failed("trk", "timeout", NOW - timedelta(hours=30))
    outages.succeeded("trk")
    outages.failed("trk", "timeout", NOW)
    assert outages.down(["trk"], NOW) == []


def test_outage_survives_a_restart(tmp_path):
    # The NAS restarts every day: an outage kept in memory would never reach 24 h.
    db = Database(tmp_path / "t.db")
    TrackerOutages(db.collection("tracker_outages")).failed("trk", "DNS error", NOW - timedelta(days=2))
    again = TrackerOutages(db.collection("tracker_outages"))
    assert [name for name, _since, _error in again.down(["trk"], NOW)] == ["trk"]


def test_only_current_trackers_are_reported():
    outages = TrackerOutages()
    outages.failed("old", "DNS error", NOW - timedelta(days=3))
    assert outages.down(["trk"], NOW) == []


# --- SearchService feeds it ---

async def test_search_records_failures_and_successes():
    outages = TrackerOutages()
    down, up = Indexer("down", error=OSError("Name or service not known")), Indexer("up")
    await SearchService([down, up], outages=outages).search("dune", Category.MOVIES)
    assert outages.since("down") is not None
    assert outages.since("up") is None
    down.error = None
    await SearchService([down, up], outages=outages).search("dune", Category.MOVIES)
    assert outages.since("down") is None


async def test_rate_limit_is_not_an_outage():
    outages = TrackerOutages()
    await SearchService([Indexer("busy", error=RateLimited(60))], outages=outages).search("dune")
    assert outages.since("busy") is None


# --- MonitorRunner tells the channels once a day ---

class MsgNotifier:
    def __init__(self):
        self.messages = []

    async def notify(self, channels, record):
        pass

    async def notify_message(self, channels, title, body):
        self.messages.append((title, body))


class NoSearch(SearchBase):
    async def search(self, query, category):
        return []


def _ctx(enabled=True, since=timedelta(days=2), error="https://trk.example/api/?apikey=SECRET123 failed"):
    outages = TrackerOutages()
    outages.failed("trk", error, datetime.now(UTC) - since)

    class Ctx(CtxBase):
        config = Config(monitor=MonitorConfig(enabled=enabled),
                        indexers=[IndexerConfig(name="trk", url="https://trk.example/api/")])
        search_service = NoSearch()
        transmission = None
        tracker_outages = outages

    return Ctx()


async def test_runner_warns_once_a_day_when_a_tracker_is_down(tmp_path):
    from torsearch.monitor.runner import MonitorRunner

    notifier = MsgNotifier()
    runner = MonitorRunner(_ctx(), MonitorHistory(tmp_path / "m.json"), notifier=notifier)
    await runner.run_once()
    await runner.run_once()
    assert len(notifier.messages) == 1
    title, body = notifier.messages[0]
    assert title == "TorrSearch - tracker injoignable"
    assert "trk" in body and "2 j" in body and "Reglages" in body
    assert "SECRET123" not in body


async def test_runner_silent_when_the_outage_is_recent(tmp_path):
    from torsearch.monitor.runner import MonitorRunner

    notifier = MsgNotifier()
    await MonitorRunner(_ctx(since=timedelta(hours=2)), MonitorHistory(tmp_path / "m.json"),
                        notifier=notifier).run_once()
    assert notifier.messages == []


async def test_runner_no_tracker_warning_when_surveillance_is_off(tmp_path):
    # Without surveillance no cycle queries the trackers: the outage may be long over.
    from torsearch.monitor.runner import MonitorRunner

    notifier = MsgNotifier()
    await MonitorRunner(_ctx(enabled=False), MonitorHistory(tmp_path / "m.json"),
                        notifier=notifier).run_once()
    assert notifier.messages == []


async def test_all_down_when_every_enabled_tracker_fails():
    outages = TrackerOutages()
    down1, down2 = Indexer("a", error=OSError("dns")), Indexer("b", error=OSError("dns"))
    service = SearchService([down1, down2], outages=outages)
    assert not service.all_down()
    await service.search("dune", Category.MOVIES)
    assert service.all_down()
    down2.error = None
    await service.search("dune", Category.MOVIES)
    assert not service.all_down()  # one tracker answers: not "all down"


def test_all_down_without_trackers_or_outage_store():
    assert not SearchService([]).all_down()
    assert not SearchService([Indexer("a")], outages=None).all_down()
