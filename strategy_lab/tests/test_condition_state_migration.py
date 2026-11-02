from __future__ import annotations

import json
import sqlite3

from strategy_lab.models import StrategyCondition
from strategy_lab.rules import evaluate_combo_prediction
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.ui_tokens import (
    format_accuracy,
    format_hit,
    format_loss_streak,
    format_miss,
    format_participation,
    format_win_streak,
)


def test_additive_state_migration_is_idempotent_and_preserves_observations(tmp_path):
    path = tmp_path / "strategy_lab.db"
    storage = StrategyLabStorage(path)
    condition = StrategyCondition("LAB-1", "条件1", {"condition_type": "SINGLE_COMBINATION", "prediction": "大单", "rule_version": 2})
    storage.save_generated_conditions([condition], test_period="最近20期")
    storage.rewrite_condition_observations(
        "LAB-1", [{"issue_no": "1", "prediction": "大单", "actual": "小双", "outcome": "旧语义"}]
    )
    before = sqlite3.connect(path).execute(
        "SELECT condition_id, issue_no, prediction, actual, outcome FROM condition_observations"
    ).fetchall()
    StrategyLabStorage(path)
    StrategyLabStorage(path)
    with sqlite3.connect(path) as connection:
        after = connection.execute(
            "SELECT condition_id, issue_no, prediction, actual, outcome FROM condition_observations"
        ).fetchall()
        assert connection.execute("PRAGMA user_version").fetchone()[0] == StrategyLabStorage.SCHEMA_VERSION
        assert connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 2
        assert {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")} >= {
            "condition_state", "condition_predictions", "condition_settlements", "condition_statistics"
        }
    assert before == after
    assert storage.integrity_check(path) == "ok"


def test_existing_database_is_backed_up_before_version_migration(tmp_path):
    path = tmp_path / "strategy_lab.db"
    StrategyLabStorage(path)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 1")
    before = StrategyLabStorage.sha256(path)
    migrated = StrategyLabStorage(path)
    assert migrated.pre_migration_integrity == "ok"
    assert migrated.pre_migration_sha256 == before
    assert migrated.migration_backup_path is not None
    assert migrated.migration_backup_path.is_file()
    assert StrategyLabStorage.integrity_check(migrated.migration_backup_path) == "ok"


def test_real_v2_shape_upgrades_additively_to_v3(tmp_path):
    path = tmp_path / "strategy_lab-v2.db"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE experiments (
                experiment_id TEXT PRIMARY KEY,
                data_source TEXT NOT NULL,
                train_ratio REAL NOT NULL,
                train_issue_range TEXT,
                validation_issue_range TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE experiment_candidates (
                experiment_id TEXT NOT NULL,
                rank_no INTEGER NOT NULL,
                condition_id TEXT NOT NULL,
                condition_name TEXT NOT NULL,
                condition_params TEXT NOT NULL,
                training_result TEXT NOT NULL,
                validation_result TEXT NOT NULL,
                overall_result TEXT NOT NULL,
                walk_forward_result TEXT NOT NULL,
                score REAL NOT NULL,
                status TEXT NOT NULL,
                PRIMARY KEY (experiment_id, condition_id)
            );
            CREATE TABLE generated_conditions (
                condition_id TEXT PRIMARY KEY,
                condition_name TEXT NOT NULL,
                condition_params TEXT NOT NULL,
                test_period TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE condition_observations (
                observation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                condition_id TEXT NOT NULL,
                issue_no TEXT NOT NULL,
                prediction TEXT NOT NULL,
                actual TEXT NOT NULL,
                outcome TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            INSERT INTO generated_conditions VALUES (
                'LAB-V2', '旧条件',
                '{"condition_type":"SINGLE_COMBINATION","prediction":"大单","rule_version":2}',
                '最近20期', 'PASS', '2026-01-01T00:00:00+08:00', '2026-01-01T00:00:00+08:00'
            );
            INSERT INTO condition_observations
                (condition_id, issue_no, prediction, actual, outcome, created_at)
            VALUES ('LAB-V2', '1', '"大单"', '小双', '旧语义', '2026-01-01T00:00:00+08:00');
            PRAGMA user_version = 2;
            """
        )

    with sqlite3.connect(path) as connection:
        before_rows = connection.execute(
            "SELECT condition_id, issue_no, prediction, actual, outcome FROM condition_observations"
        ).fetchall()
    migrated = StrategyLabStorage(path)
    reopened = StrategyLabStorage(path)
    with sqlite3.connect(path) as connection:
        after_rows = connection.execute(
            "SELECT condition_id, issue_no, prediction, actual, outcome FROM condition_observations"
        ).fetchall()
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
        assert connection.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE migration_id='strategy_lab_period_statistics_v3'"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM condition_state WHERE condition_id='LAB-V2'"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='condition_statistics'"
        ).fetchone()[0] == 1
    assert before_rows == after_rows
    assert migrated.migration_backup_path is not None
    assert migrated.pre_migration_integrity == "ok"
    assert reopened.migration_backup_path is None
    assert reopened.integrity_check(path) == "ok"


def test_prediction_and_settlement_are_idempotent(tmp_path):
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    first = storage.save_prediction("LAB-1", "100", ("大单",), params_signature="sig")
    second = storage.save_prediction("LAB-1", "100", ("大单",), params_signature="sig")
    assert first == second
    storage.settle_prediction("LAB-1", "100", prediction="大单", actual="小双", outcome="MISS")
    storage.settle_prediction("LAB-1", "100", prediction="大单", actual="小双", outcome="MISS")
    with sqlite3.connect(storage.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM condition_predictions").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM condition_settlements").fetchone()[0] == 1
    assert storage.get_condition_state("LAB-1")["last_settled_issue"] == "100"


def test_period_statistics_cache_isolated_and_invalidated_by_source_version(tmp_path):
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    condition = StrategyCondition(
        "LAB-1", "条件1",
        {"condition_type": "SINGLE_COMBINATION", "prediction": "大单", "rule_version": 2},
    )
    storage.save_generated_conditions([condition], test_period="最近20期")
    signature = storage.params_signature(dict(condition.params))

    for period, participation in (("最近20期", 20), ("最近100期", 100)):
        storage.save_statistics_batch(
            [condition],
            {"LAB-1": {
                "participation_count": participation,
                "hit_count": participation * 3 // 4,
                "miss_count": participation // 4,
                "accuracy": 75.0,
                "max_hit_streak": 3,
                "max_miss_streak": 1,
                "records": [],
            }},
            period=period,
            source_version="source-a",
        )

    def read(period, source_version="source-a"):
        return storage.statistics_cache_many([{
            "condition_id": "LAB-1",
            "period": period,
            "source_version": source_version,
            "params_signature": signature,
            "rule_version": 2,
        }])

    assert read(20)["LAB-1"]["participation_count"] == 20
    assert read(100)["LAB-1"]["participation_count"] == 100
    assert read("最近20期")["LAB-1"]["participation_count"] == 20
    assert read(20, "source-b") == {}


def test_combo_rule_matrix_and_numeric_formatter():
    opposites = {"大单": "小双", "小双": "大单", "大双": "小单", "小单": "大双"}
    assert sum(evaluate_combo_prediction(prediction, actual) is True for prediction in opposites for actual in opposites) == 12
    assert all(evaluate_combo_prediction(prediction, actual) is False for prediction, actual in opposites.items())
    assert format_participation(None) == "0"
    assert format_hit(None) == "0"
    assert format_miss(None) == "0"
    assert format_accuracy(None, 0) == "—"
    assert format_accuracy(75, 4) == "75.0%"
    assert format_win_streak(0, 0) == "—"
    assert format_loss_streak(2, 4) == "2"
