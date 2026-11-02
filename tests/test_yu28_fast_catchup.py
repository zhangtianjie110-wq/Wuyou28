import threading
import time

import pytest

from app.database import Database
from app.yu28 import YU28Draw, YU28Error
from app.yu28_controller import sync_latest_draws


def draw(issue):
    return YU28Draw(str(issue), "2026-10-31 00:00:00", "1+2+3=6", "小双", "")


class Client:
    def __init__(self, latest, fail=None):
        self.latest = latest
        self.fail = fail
        self.calls = []
        self.active = 0
        self.peak = 0
        self.lock = threading.Lock()

    def fetch_latest(self):
        return draw(self.latest)

    def fetch_text_trend(self, limit):
        assert limit == 100
        return {"data": [draw(n) for n in range(max(1, self.latest - 99), self.latest + 1)]}

    def fetch_draw_by_issue(self, issue):
        with self.lock:
            self.calls.append(issue)
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(0.001)
            if issue == self.fail:
                raise YU28Error("temporary outage")
            return draw(issue)
        finally:
            with self.lock:
                self.active -= 1


def test_multi_day_catchup_batches_recent_and_bounds_concurrency(tmp_path):
    db = Database(tmp_path / "draws.db")
    db.save_yu28_draw(draw(100).payload())
    client = Client(2200)
    progress = []
    result = sync_latest_draws(db, client, progress=progress.append)
    assert result["inserted"] == 2100
    assert db.yu28_issue_numbers() == list(range(100, 2201))
    assert len(client.calls) == 2000
    assert 1 < client.peak <= 8
    assert progress[0]["completed"] == 64
    assert progress[-1]["completed"] == progress[-1]["total"] == 2100
    assert sync_latest_draws(db, client)["inserted"] == 0


def test_failure_commits_successes_and_retry_fetches_only_remaining_gap(tmp_path):
    db = Database(tmp_path / "draws.db")
    db.save_yu28_draw(draw(100).payload())
    client = Client(250, fail=140)
    with pytest.raises(YU28Error):
        sync_latest_draws(db, client)
    assert db.latest_yu28_draw()["nbr"] == "250"
    assert db.find_yu28_draw("140") is None
    known = set(db.yu28_issue_numbers())
    retry = Client(250)
    result = sync_latest_draws(db, retry)
    assert result["inserted"] == 151 - len(known)
    assert set(retry.calls) == set(range(101, 151)) - known
    assert db.yu28_issue_numbers() == list(range(100, 251))


def test_more_than_5000_missing_draws_resume_in_bounded_chunks(tmp_path):
    db = Database(tmp_path / "draws.db")
    db.save_yu28_draw(draw(100).payload())
    progress = []
    sync_latest_draws(db, Client(6000), progress=progress.append,
                      cancelled=lambda: bool(progress))
    assert progress[0]["total"] == 5900
    assert db.count_yu28_draws() == 65
    assert db.latest_yu28_draw()["nbr"] == "6000"


def test_wrong_issue_is_never_written(tmp_path):
    db = Database(tmp_path / "draws.db")
    db.save_yu28_draw(draw(100).payload())
    client = Client(202)
    client.fetch_draw_by_issue = lambda issue: draw(9999)
    with pytest.raises(RuntimeError, match="for requested issue"):
        sync_latest_draws(db, client)
    assert db.find_yu28_draw("9999") is None


def test_batch_conflict_rolls_back_inserts_and_settlement(tmp_path):
    db = Database(tmp_path / "draws.db")
    db.save_yu28_draw(draw(102).payload())
    record_id = db.add_prediction({"issue_no": "101", "source_type": "VIP",
        "big_single": 25, "big_double": 25, "small_single": 25, "small_double": 25})
    conflict = draw(102).payload() | {"number": "1+2+4=7", "combination": "小单"}
    with pytest.raises(RuntimeError, match="conflict"):
        db.save_yu28_draw_batch([draw(101).payload(), conflict])
    assert db.find_yu28_draw("101") is None
    assert not db.get_prediction(record_id)["actual_result"]
    assert db.save_yu28_draw_batch([draw(101).payload()]) == 1
    assert db.get_prediction(record_id)["actual_result"] == "6"
