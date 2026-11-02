import hashlib
import sqlite3

from app.auto_backtest import run_walk_forward, split_train_validation
from strategy_lab.search import SearchConfig, SearchSpace
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.v2 import (
    ExperimentAuditStore,
    SnapshotBuilder,
    V2ExperimentRunner,
    ValidationConfig,
    canonical_config_hash,
    experiment_signature,
    sha256_file,
    split_time_series,
)

from .helpers import make_records


def _history(path):
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE vip100_reconstructed_runs (
                target_issue TEXT PRIMARY KEY,
                engine_version TEXT,
                replay_version TEXT,
                prediction_count INTEGER,
                actual_result TEXT,
                actual_combination TEXT
            );
            CREATE TABLE vip100_reconstructed_predictions (
                target_issue TEXT,
                algorithm_id TEXT,
                prediction TEXT,
                hit INTEGER
            );
            """
        )
        connection.execute(
            "INSERT INTO vip100_reconstructed_runs VALUES (?, ?, ?, ?, ?, ?)",
            ("202609280001", "engine-1", "algo-1", 100, "", "大单"),
        )
        connection.executemany(
            "INSERT INTO vip100_reconstructed_predictions VALUES (?, ?, ?, ?)",
            [("202609280001", f"A{i}", "大单", i % 2) for i in range(100)],
        )


def test_signature_is_stable_and_sensitive_to_scope():
    base = {"data_version": "sha", "data_range": "all", "params": {"min": 1}}
    assert experiment_signature(base) == experiment_signature({"params": {"min": 1}, "data_range": "all", "data_version": "sha"})
    assert experiment_signature(base) != experiment_signature({**base, "params": {"min": 2}})
    assert experiment_signature(base) != experiment_signature({**base, "data_range": "recent-1000"})
    assert canonical_config_hash({"b": 2, "a": 1}) == canonical_config_hash({"a": 1, "b": 2})


def test_snapshot_contains_scope_and_source_fingerprint(tmp_path):
    history = tmp_path / "vip100_history.sqlite3"
    _history(history)
    records = make_records(30)
    before = sha256_file(history)
    snapshot = SnapshotBuilder(history).build(
        SearchConfig(max_candidates=50).to_dict(),
        records=records,
        metadata={"data_range": "recent-30", "train_range": ("1", "21"), "validation_range": ("22", "27"), "test_range": ("28", "30")},
    )
    assert snapshot.data_source == "VIP100_HISTORY"
    assert snapshot.sample_count == 30
    assert snapshot.start_issue == records[0]["issue_no"]
    assert snapshot.end_issue == records[-1]["issue_no"]
    assert snapshot.signature
    assert sha256_file(history) == before


def test_duplicate_runs_and_reproduce_are_audited(tmp_path):
    history = tmp_path / "vip100_history.sqlite3"
    _history(history)
    lab_db = tmp_path / "strategy_lab.db"
    storage = StrategyLabStorage(lab_db)
    audit = ExperimentAuditStore(lab_db)
    runner = V2ExperimentRunner(
        storage=storage,
        audit_store=audit,
        snapshot_builder=SnapshotBuilder(history),
    )
    config = SearchConfig(max_candidates=50, min_sample_size=1)
    records = make_records(40)
    first = runner.run(records, config=config)
    second = runner.run(records, config=config)
    assert first.signature == second.signature
    assert first.duplicate_experiment is False
    assert second.duplicate_experiment is True
    replay = runner.reproduce(first.run_id, records)
    assert replay["reproducible"] is True
    assert replay["differences"] == []
    assert audit.get_run(first.run_id)["reproducible_status"] == "YES"
    audit_row = audit.list_audit(first.run_id)[-1]
    assert audit_row["signature"] == first.signature
    assert audit_row["data_version"] == first.snapshot.source_sha256
    assert audit_row["sample_count"] == 39  # first target has no preceding input
    assert audit_row["reproducible_status"] == "YES"


def test_reproduce_restores_custom_search_space(tmp_path):
    history = tmp_path / "vip100_history.sqlite3"
    _history(history)
    lab_db = tmp_path / "strategy_lab_custom_space.db"
    storage = StrategyLabStorage(lab_db)
    audit = ExperimentAuditStore(lab_db)
    runner = V2ExperimentRunner(
        storage=storage,
        audit_store=audit,
        snapshot_builder=SnapshotBuilder(history),
    )
    space = SearchSpace(
        minimum_ranges=((8, 10),),
        lowest_difference_ranges=((0, 0),),
        spread_ranges=((0, 12),),
        rank_relations=(None,),
        allow_ties=(False,),
        trigger_intervals=((0, None),),
        combination_pairs=(("SS", "BD"),),
    )
    first = runner.run_v21(
        make_records(40),
        config=SearchConfig(max_candidates=50, min_sample_size=1),
        space=space,
        validation_config=ValidationConfig(),
    )
    replay = runner.reproduce(first.run_id, make_records(40))
    assert replay["reproducible"] is True
    assert replay["differences"] == []


def test_three_way_split_is_time_ordered_without_leakage():
    records = make_records(100)
    split = split_time_series(records, ValidationConfig())
    assert [len(split.train), len(split.validation), len(split.test)] == [70, 20, 10]
    assert split.train[-1]["issue_no"] < split.validation[0]["issue_no"]
    assert split.validation[-1]["issue_no"] < split.test[0]["issue_no"]


def test_existing_70_30_split_is_time_ordered():
    train, validation = split_train_validation(make_records(100), 0.7, source_type="VIP")
    assert [len(train), len(validation)] == [70, 30]
    assert train[-1]["issue_no"] < validation[0]["issue_no"]


def test_walk_forward_windows_are_non_overlapping_and_forward_only():
    result = run_walk_forward(
        make_records(300),
        {"selected_groups": ["大单", "大双"]},
        train_window=200,
        validation_window=50,
        step=50,
        source_type="VIP",
        min_sample_size=1,
    )
    assert len(result["windows"]) == 2
    first, second = result["windows"]
    assert first["train_issue_range"][1] < first["validation_issue_range"][0]
    assert first["train_issue_range"][0] < second["train_issue_range"][0]
    assert first["validation_issue_range"][0] < second["validation_issue_range"][0]
    assert second["train_issue_range"][1] < second["validation_issue_range"][0]


def test_existing_v2_schema_is_migrated_additively(tmp_path):
    lab_db = tmp_path / "strategy_lab.db"
    with sqlite3.connect(lab_db) as connection:
        connection.executescript(
            """
            CREATE TABLE experiment_run_v2 (
                run_id TEXT PRIMARY KEY,
                snapshot_id TEXT NOT NULL,
                config_json TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                candidate_count INTEGER NOT NULL DEFAULT 0,
                success_count INTEGER NOT NULL DEFAULT 0,
                failure_reason TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE experiment_audit_log (
                audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                snapshot_id TEXT NOT NULL,
                stage TEXT NOT NULL,
                status TEXT NOT NULL,
                candidate_count INTEGER NOT NULL DEFAULT 0,
                reason TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                ended_at TEXT NOT NULL DEFAULT ''
            );
            """
        )
    ExperimentAuditStore(lab_db)
    with sqlite3.connect(lab_db) as connection:
        run_columns = {row[1] for row in connection.execute("PRAGMA table_info(experiment_run_v2)")}
        audit_columns = {row[1] for row in connection.execute("PRAGMA table_info(experiment_audit_log)")}
    assert {"signature", "duplicate_experiment", "result_summary"} <= run_columns
    assert {"experiment_id", "data_version", "hit_rate", "reproducible_status"} <= audit_columns
