from __future__ import annotations

import os
from pathlib import Path
import sqlite3
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from strategy_lab.data_adapter import StrategyLabReadOnlyAdapter
from strategy_lab.evaluator import StrategyEvaluator
from strategy_lab.models import StrategyCondition
from strategy_lab.phase1_page import StrategyLabPhase1Page
from strategy_lab.phase2_page import _DetailLoadTask, _DETAIL_POOL
from strategy_lab.services import StatisticsService
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.tests.test_closed_loop_services import _record


class HistorySource:
    def __init__(self, records):
        self.records = list(records)
        self.reads = 0
        self.path = Path("test-history.db")

    def backtest_records(self):
        self.reads += 1
        return list(self.records)

    def source_version(self):
        return f"detail-test-{len(self.records)}"

    def data_status(self):
        return {"latest_issue": str(self.records[-1]["issue_no"]) if self.records else ""}


@pytest.fixture
def detail_data(tmp_path):
    records = [_record(issue, "大单" if issue % 4 else "小单") for issue in range(3499900, 3500102)]
    # Only every third completed input qualifies. The window applies to target
    # issue numbers, not to the last 20/100 trigger rows.
    for row in records:
        if int(row["issue_no"]) % 3:
            row.update(big_single=25, big_double=25, small_single=30, small_double=20)
    params = {"condition_type": "SINGLE_COMBINATION", "prediction": "大单",
              "rule_version": 2, "min_value_max": 10}
    condition = StrategyCondition("DETAIL-326", "condition", params)
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    storage.save_generated_conditions([condition], test_period="最近100期")
    stale = [{"issue_no": "3498036", "prediction": "大单", "actual": "小单", "outcome": "错误"},
             {"issue_no": "3498025", "prediction": "大单", "actual": "大单", "outcome": "命中"}]
    storage.rewrite_condition_observations(condition.condition_id, stale)
    source = HistorySource(records)
    adapter = StrategyLabReadOnlyAdapter(history_source=source, lab_storage_path=storage.path)
    return condition, storage, source, adapter


def load_detail(adapter, condition_id, period="最近100期"):
    payloads, failures = [], []
    task = _DetailLoadTask(adapter, 1, condition_id, period, 50000 if period == "全部历史" else adapter._window(period))
    task.signals.completed.connect(payloads.append)
    task.signals.failed.connect(failures.append)
    task.run()
    assert not failures, failures
    assert len(payloads) == 1
    return payloads[0]


@pytest.mark.parametrize("period", ["最近20期", "最近50期", "最近100期", "最近1000期", "全部历史"])
def test_cards_and_records_use_identical_current_history_window(detail_data, period):
    condition, storage, source, adapter = detail_data
    source.reads = 0
    with sqlite3.connect(storage.path) as db:
        original = db.execute("SELECT * FROM condition_observations").fetchall()
    payload = load_detail(adapter, condition.condition_id, period)
    assert source.reads == 1
    rows, metrics = payload["records"], payload["metrics"]
    expected = StatisticsService._from_details(condition,
        StrategyEvaluator().backtest(source.records, condition, period=period)["details"], period)
    assert len(rows) == metrics["participation_count"] == expected["participation_count"]
    assert sum(row[4] == "命中" for row in rows) == metrics["hit_count"] == expected["hit_count"]
    assert sum(row[4] == "错误" for row in rows) == metrics["miss_count"] == expected["miss_count"]
    assert metrics["accuracy"] == expected["accuracy"]
    for key in ("max_hit_streak", "max_miss_streak"):
        assert metrics[key] == expected[key]
    assert [row[0] for row in rows] == sorted((row[0] for row in rows), key=int, reverse=True)
    assert "3498036" not in {row[0] for row in rows}
    assert payload["snapshot"]["latest_issue"] == "3500101"
    actuals = {row["issue_no"]: row["actual_combo"] for row in source.records}
    assert all(row[3] == actuals[row[0]] for row in rows)
    size = adapter._window(period)
    if size:
        assert all(3500101-size < int(row[0]) <= 3500101 for row in rows)
    with sqlite3.connect(storage.path) as db:
        assert db.execute("SELECT * FROM condition_observations").fetchall() == original


def test_records_api_filters_target_window_before_participation(detail_data):
    condition, _, _, adapter = detail_data
    rows = adapter.condition_records(condition.condition_id, 20)
    assert 0 < len(rows) < 20
    assert all(3500081 < int(row[0]) <= 3500101 for row in rows)


def test_empty_history_and_removed_condition_never_restore_old_records(detail_data):
    condition, storage, source, adapter = detail_data
    source.records = []
    payload = load_detail(adapter, condition.condition_id)
    assert payload["records"] == []
    assert payload["metrics"]["participation_count"] == 0
    assert not payload["snapshot"]["available"]
    with storage._connect() as db:
        db.execute("DELETE FROM generated_conditions WHERE condition_id=?", (condition.condition_id,))
    assert adapter.condition_records(condition.condition_id) == []


@pytest.mark.parametrize("validity", ["INVALID", "UNVERIFIED"])
def test_flagged_issue_excluded_from_both_cards_and_records(detail_data, validity):
    condition, storage, _, adapter = detail_data
    before = load_detail(adapter, condition.condition_id)
    issue = before["records"][0][0]
    pid = storage.save_prediction(condition.condition_id, issue, "大单", params_signature=storage.params_signature(condition.params))
    with storage._connect() as db:
        db.execute("INSERT INTO condition_prediction_validity VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (pid, validity, "test", "", "{}", "test", "test"))
    after = load_detail(adapter, condition.condition_id)
    assert issue not in {row[0] for row in after["records"]}
    assert len(after["records"]) == after["metrics"]["participation_count"]
    assert after["metrics"]["participation_count"] == before["metrics"]["participation_count"] - 1


def test_next_refresh_uses_new_history_and_does_not_call_old_cache(detail_data, monkeypatch):
    condition, _, source, adapter = detail_data
    monkeypatch.setattr(adapter, "condition_records", lambda *_: pytest.fail("separate cached record read"))
    first = load_detail(adapter, condition.condition_id)
    source.records.append(_record(3500102, "大双"))
    second = load_detail(adapter, condition.condition_id)
    assert first["snapshot"]["latest_issue"] == "3500101"
    assert second["snapshot"]["latest_issue"] == "3500102"
    assert all(int(row[0]) <= 3500102 for row in second["records"])


def test_history_gaps_and_pending_target_do_not_create_settled_records(detail_data):
    condition, _, source, adapter = detail_data
    missing_issue = 3500090
    source.records = [row for row in source.records if int(row["issue_no"]) != missing_issue]
    payload = load_detail(adapter, condition.condition_id)
    issues = {int(row[0]) for row in payload["records"]}
    assert missing_issue not in issues
    assert missing_issue + 1 not in issues
    assert 3500102 not in issues
    assert len(issues) == payload["metrics"]["participation_count"]


def test_history_constraints_share_canonical_state_and_target_window(detail_data):
    condition, storage, source, adapter = detail_data
    params = dict(condition.params, continuous_state="hit", continuous_min=1)
    with storage._connect() as db:
        import json
        db.execute("UPDATE generated_conditions SET condition_params=? WHERE condition_id=?",
                   (json.dumps(params), condition.condition_id))
    constrained = StrategyCondition(condition.condition_id, condition.name, params)
    payload = load_detail(adapter, condition.condition_id, "最近20期")
    expected = StrategyEvaluator().backtest(source.records, constrained, period=20)["details"]
    assert payload["records"], "The fixture must exercise participating constrained rows"
    assert [row[0] for row in payload["records"]] == [row["issue_no"] for row in reversed(expected)]
    assert len(expected) == payload["metrics"]["participation_count"]


@pytest.mark.parametrize("entry", ["generation", "prediction"])
def test_both_pages_open_detail_with_matching_records(detail_data, tmp_path, monkeypatch, entry):
    app = QApplication.instance() or QApplication([])
    condition, storage, _, adapter = detail_data
    monkeypatch.setattr(StrategyLabPhase1Page, "_deferred_refresh", lambda *_: None)
    home = StrategyLabPhase1Page(database=SimpleNamespace(path=tmp_path / "draw.db"), data_adapter=adapter)
    try:
        home._condition_rows = adapter.load()["conditions"]
        if entry == "prediction":
            home._ensure_library_page().detail_requested.emit(condition.condition_id)
        else:
            home._show_detail(condition.condition_id)
        assert _DETAIL_POOL.waitForDone(5000)
        app.processEvents()
        page = home.detail_page
        count = int(page.stat_cards["runs"].value_label.text())
        assert page.record_table.rowCount() == count
        assert page.record_table.item(0, 0).text() != "3498036"
        assert page.record_table.columnCount() == 4
        for col in range(4):
            assert page.record_table.item(0, col).textAlignment() == Qt.AlignCenter
    finally:
        home.close()
        _DETAIL_POOL.waitForDone(5000)
        app.processEvents()
        home.deleteLater()
        app.processEvents()
