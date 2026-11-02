"""Boundary and lock-contention regressions found in the November audit."""
from contextlib import closing
import json
import sqlite3
from unittest.mock import patch

import pytest

from app.integration.health import readonly_sqlite
from app.integration.vip100_repository import Vip100Repository
from strategy_lab.evaluator import StrategyEvaluator, STATISTICS_SEMANTICS
from strategy_lab.models import StrategyCondition
from strategy_lab.services import PredictionService
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.v2.validation import evaluate_three_way
from strategy_lab.rules import prediction_options, predicted_set, evaluate_prediction, prediction_coverage
from strategy_lab.recommendation import BASELINE_ACCURACY
from strategy_lab.v2.baselines import compare_to_baselines


@pytest.mark.parametrize("kind,baseline", [("SINGLE_COMBINATION",75.0),("SIZE_PARITY",50.0),("DUAL_COMBINATION",50.0)])
def test_baseline_coverage_matches_actual_settlement(kind, baseline):
    actuals = ("大单", "大双", "小单", "小双")
    for prediction in prediction_options(kind):
        hits = {actual for actual in actuals if evaluate_prediction(kind,prediction,actual)}
        assert hits == predicted_set(kind,prediction)
        assert prediction_coverage(kind,prediction) == baseline == BASELINE_ACCURACY[kind]
    records = [{"issue_no": str(index), "source_type": "VIP", "big_single": 10,
                "big_double": 20, "small_single": 30, "small_double": 40,
                "actual_combo": actuals[index % 4]} for index in range(1,18)]
    condition = StrategyCondition("BASE", "baseline", {
        "condition_type": kind, "rule_version": 2, "prediction": prediction_options(kind)[0]})
    comparison = compare_to_baselines(records,condition)
    uniform = next(row for row in comparison if row.name == "uniform_rule")
    assert uniform.hit_rate == baseline
    assert uniform.sample_count == 16


def test_reconstructed_backtest_matches_frozen_live_predictions(tmp_path):
    records = [{"issue_no": str(issue), "record_semantics": "TARGET_ISSUE",
                "source_type": "VIP", "big_single": issue * 2,
                "big_double": 20, "small_single": 30, "small_double": 50-issue*2,
                "actual_combo": ("大单", "小双")[issue % 2]}
               for issue in range(1, 8)]
    condition = StrategyCondition("PARITY", "period boundary", {
        "condition_type": "SINGLE_COMBINATION", "rule_version": 2,
        "prediction": "大单", "min_value_max": 8})
    class Source:
        def source_version(self):
            return "isolated"
    storage = StrategyLabStorage(tmp_path / "lab.db")
    service = PredictionService(storage, Source())
    frozen = {}
    for index in range(1, len(records)):
        prediction = service.predict(condition, records=records[:index])
        if prediction:
            frozen[service.target_issue(records[:index])] = prediction[0]
    details = StrategyEvaluator().backtest(records, condition)["details"]
    assert frozen
    assert {row["issue_no"]: row["prediction"] for row in details} == frozen
    assert all(int(row["input_issue"]) + 1 == int(row["issue_no"]) for row in details)
    assert STATISTICS_SEMANTICS != "NEXT_ISSUE_HISTORY_V1"


def test_opening_current_lab_database_does_not_wait_for_writer(tmp_path):
    path = tmp_path / "lab.db"
    StrategyLabStorage(path)
    with closing(sqlite3.connect(path)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        with patch.object(StrategyLabStorage, "_initialize", side_effect=AssertionError("migration on page open")), \
             patch.object(StrategyLabStorage, "_backup_before_migration", side_effect=AssertionError("full scan on page open")):
            reopened = StrategyLabStorage(path)
        assert reopened.list_generated_conditions() == []
        writer.rollback()


def test_three_way_validation_keeps_cross_boundary_predictions():
    records = [{"issue_no": str(issue), "source_type": "VIP", "big_single": 10,
                "big_double": 20, "small_single": 30, "small_double": 40,
                "actual_combo": "大单"} for issue in range(1, 101)]
    condition = StrategyCondition("BOUNDARY", "condition", {
        "condition_type": "SINGLE_COMBINATION", "rule_version": 2, "prediction": "大单"})
    split, result = evaluate_three_way(records, condition, min_sample_size=1)
    assert [result.train.total_samples, result.validation.total_samples, result.test.total_samples] == [69,20,10]
    assert result.validation.details[0]["issue_no"] == split.validation[0]["issue_no"]
    assert result.test.details[0]["issue_no"] == split.test[0]["issue_no"]
    assert result.validation.details[0]["input_issue"] == split.train[-1]["issue_no"]


def test_missing_additive_table_is_repaired_on_reopen(tmp_path):
    path = tmp_path / "lab.db"
    StrategyLabStorage(path)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("DROP TABLE condition_prediction_evidence")
        connection.commit()
    StrategyLabStorage(path)
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT 1 FROM sqlite_master WHERE name='condition_prediction_evidence'").fetchone()


def test_batch_evidence_is_shared_and_settlement_can_skip_input_deserialization(tmp_path):
    path = tmp_path / "lab.db"
    storage = StrategyLabStorage(path)
    conditions = [StrategyCondition(f"C-{i}", f"condition {i}", {
        "condition_type": "SINGLE_COMBINATION", "rule_version": 2,
        "prediction": "大单", "min_value_max": i+10}) for i in range(3)]
    storage.save_generated_conditions(conditions, test_period="最近100期")
    records = [{"issue_no": "100", "actual_combo": "大单"}]
    rows = [{"condition_id": condition.condition_id, "issue": "101", "prediction": ["大单"],
             "evidence": {"records": records, "target_issue": "101", "source_version": "test",
                          "condition_params": dict(condition.params)}} for condition in conditions]
    assert storage.save_predictions(rows) == 3
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT COUNT(*) FROM condition_input_snapshots").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM condition_prediction_evidence").fetchone()[0] == 3
    assert all(row["frozen_records"] == records for row in storage.list_pending_predictions())
    with patch("strategy_lab.storage.json.loads", wraps=json.loads) as decode:
        pending = storage.list_pending_predictions(include_records=False)
    assert len(pending) == 3
    assert all(row["frozen_records"] is None for row in pending)
    assert all(row["frozen_params"] for row in pending)
    assert not any(call.args[0] == json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                   for call in decode.call_args_list)


def _prediction_file(root, issue):
    folder = root / "predictions"
    folder.mkdir(exist_ok=True)
    document = {"issue": str(issue), "source": "VIP100_LOCAL_V2", "prediction_count": 100,
                "generated_at": "2026-11-01T12:00:00+08:00", "engine_version": "test",
                "algorithm_hash": "hash", "history_sha256": "history", "yu28_input_sha256": "input",
                "records": [{"algorithm_id": f"ALG-{index:03d}", "algorithm_name": f"Algorithm {index}",
                             "formulaText": "1", "local_prediction": 1, "combination": "大单"}
                            for index in range(100)]}
    (folder / f"{issue}.json").write_text(json.dumps(document), encoding="utf-8")


def test_official_draws_settle_all_batches_once_even_when_research_is_locked(tmp_path):
    draws = tmp_path / "draws.db"
    research = tmp_path / "research.db"
    with closing(sqlite3.connect(draws)) as connection:
        connection.execute("CREATE TABLE yu28_draws(nbr TEXT PRIMARY KEY, number TEXT)")
        connection.executemany("INSERT INTO yu28_draws VALUES (?,?)", [("100", "1+2+3=6"), ("101", "4+5+6=15")])
        connection.commit()
    for issue in (100, 101, 102):
        _prediction_file(tmp_path, issue)
    with closing(sqlite3.connect(research)) as writer:
        writer.execute("CREATE TABLE production_periods(issue INTEGER PRIMARY KEY, actual_result TEXT)")
        writer.commit()
        writer.execute("BEGIN EXCLUSIVE")
        repository = Vip100Repository(tmp_path, tmp_path / "hash.json", research, draw_db=draws)
        with patch("app.integration.vip100_repository.readonly_sqlite", wraps=readonly_sqlite) as reads:
            batches = repository.get_many(["102", "101", "100"])
        assert reads.call_count == 1
        assert [batch.issue for batch in batches] == ["102", "101", "100"]
        assert batches[0].actual_result is None
        assert all(prediction.hit is None for prediction in batches[0].predictions)
        assert batches[1].actual_result == "4+5+6=15"
        assert batches[2].actual_result == "1+2+3=6"
        writer.rollback()


def test_corrupt_or_mislabelled_batch_does_not_hide_other_issues(tmp_path):
    for issue in (100, 101, 102):
        _prediction_file(tmp_path, issue)
    (tmp_path / "predictions" / "101.json").write_text("broken", encoding="utf-8")
    path = tmp_path / "predictions" / "102.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["issue"] = "999"
    path.write_text(json.dumps(document), encoding="utf-8")
    repository = Vip100Repository(tmp_path, tmp_path / "hash.json", tmp_path / "missing.db")
    assert [batch.issue for batch in repository.get_many(["102", "101", "100"])] == ["100"]
    with pytest.raises(ValueError, match="issue"):
        repository.get("102")


def test_library_streak_uses_same_target_window_as_details_despite_stale_observations(tmp_path):
    import os
    from types import SimpleNamespace
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from strategy_lab.condition_library_page import _LibraryLoadTask
    from strategy_lab.services import StatisticsService
    app = QApplication.instance() or QApplication([])
    condition = StrategyCondition("SPARSE", "sparse", {
        "condition_type": "SIZE_PARITY", "rule_version": 2,
        "prediction": "大", "min_value_max": 10})
    records = [{"issue_no": str(issue), "source_type": "VIP",
                "big_single": 10 if issue in (2, 6) else 20,
                "big_double": 25, "small_single": 30, "small_double": 35,
                "actual_combo": "小单" if issue == 7 else "大单"}
               for issue in range(1, 9)]
    source = SimpleNamespace(data_status=lambda: {"latest_issue": "8"},
                             source_version=lambda: "window-test",
                             backtest_records=lambda: records)
    storage = StrategyLabStorage(tmp_path / "lab.db")
    storage.save_generated_conditions([condition], test_period="最近3期")
    storage.save_prediction(condition.condition_id, "9", ["大"])
    stats = StatisticsService(source=source, storage=storage)
    expected = stats.calculate_many([condition], records, period="最近3期", persist=True)[condition.condition_id]
    assert expected["participation_count"] == 1
    assert expected["records"][0]["issue_no"] == "7"
    assert (expected["current_hit_streak"], expected["current_miss_streak"]) == (0, 1)
    # Observations may be from an older rule or last-N participating records.
    with storage._connect() as db:
        db.execute("DELETE FROM condition_observations")
        for issue in (1, 2, 3):
            db.execute("INSERT INTO condition_observations (condition_id,issue_no,prediction,actual,outcome,created_at) VALUES (?,?,?,?,?,?)",
                       (condition.condition_id, str(issue), '["大"]', "大单", "命中", "old"))
    adapter = SimpleNamespace(history_source=source)
    task = _LibraryLoadTask(storage, adapter, 1, "最近3期")
    completed, failed = [], []
    task.signals.completed.connect(completed.append)
    task.signals.failed.connect(failed.append)
    task.run()
    assert not failed
    assert len(completed[0]["stored"]) == 1
    assert completed[0]["metrics"][condition.condition_id] == expected
