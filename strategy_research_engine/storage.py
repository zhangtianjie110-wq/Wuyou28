from __future__ import annotations

import json
from pathlib import Path
import sqlite3


SCHEMA_VERSION = "3"


SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS raw_periods (
    issue INTEGER PRIMARY KEY,
    timestamp TEXT NOT NULL,
    actual_result TEXT NOT NULL,
    actual_sum INTEGER NOT NULL CHECK(actual_sum BETWEEN 0 AND 27),
    actual_big_small TEXT NOT NULL CHECK(actual_big_small IN ('大','小')),
    actual_odd_even TEXT NOT NULL CHECK(actual_odd_even IN ('单','双')),
    actual_combination TEXT NOT NULL CHECK(actual_combination IN ('大单','大双','小单','小双')),
    validation_status TEXT NOT NULL CHECK(validation_status IN ('PASS','FAIL')),
    algorithm_set_sha256 TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    inserted_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS raw_predictions (
    issue INTEGER NOT NULL REFERENCES raw_periods(issue),
    position INTEGER NOT NULL CHECK(position BETWEEN 1 AND 100),
    algorithm_id TEXT NOT NULL,
    formula TEXT NOT NULL,
    prediction INTEGER NOT NULL CHECK(prediction BETWEEN 0 AND 27),
    le28_prediction INTEGER NOT NULL CHECK(le28_prediction BETWEEN 0 AND 27),
    hit INTEGER NOT NULL CHECK(hit IN (0,1)),
    le28_match INTEGER NOT NULL CHECK(le28_match IN (0,1)),
    PRIMARY KEY(issue, algorithm_id),
    UNIQUE(issue, position)
);
CREATE TABLE IF NOT EXISTS analysis_periods (
    issue INTEGER PRIMARY KEY REFERENCES raw_periods(issue),
    big_odd_count INTEGER NOT NULL,
    big_even_count INTEGER NOT NULL,
    small_odd_count INTEGER NOT NULL,
    small_even_count INTEGER NOT NULL,
    big_count INTEGER NOT NULL,
    small_count INTEGER NOT NULL,
    odd_count INTEGER NOT NULL,
    even_count INTEGER NOT NULL,
    minimum_count INTEGER NOT NULL,
    maximum_count INTEGER NOT NULL,
    max_min_spread INTEGER NOT NULL,
    lowest_combination TEXT NOT NULL,
    second_lowest_combination TEXT NOT NULL,
    highest_combination TEXT NOT NULL,
    second_highest_combination TEXT NOT NULL,
    lowest_is_unique INTEGER NOT NULL CHECK(lowest_is_unique IN (0,1)),
    highest_is_unique INTEGER NOT NULL CHECK(highest_is_unique IN (0,1)),
    lowest_gap INTEGER NOT NULL,
    highest_gap INTEGER NOT NULL,
    four_combo_concentration REAL NOT NULL,
    prediction_concentration REAL NOT NULL,
    prediction_dispersion REAL NOT NULL,
    prediction_stddev REAL NOT NULL,
    analysis_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS analysis_combo_counts (
    issue INTEGER NOT NULL REFERENCES analysis_periods(issue),
    combination TEXT NOT NULL CHECK(combination IN ('大单','大双','小单','小双')),
    count INTEGER NOT NULL,
    low_rank INTEGER NOT NULL,
    high_rank INTEGER NOT NULL,
    PRIMARY KEY(issue, combination)
);
CREATE INDEX IF NOT EXISTS idx_raw_predictions_algorithm ON raw_predictions(algorithm_id, issue);
CREATE TABLE IF NOT EXISTS research_runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    completed_at TEXT NOT NULL,
    first_issue INTEGER,
    last_issue INTEGER,
    historical_samples INTEGER NOT NULL,
    strategies_tested INTEGER NOT NULL,
    candidate_count INTEGER NOT NULL,
    reliable_65_count INTEGER NOT NULL,
    dataset_sha256 TEXT NOT NULL,
    config_sha256 TEXT NOT NULL,
    status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS strategy_results (
    run_id TEXT NOT NULL REFERENCES research_runs(run_id),
    strategy_id TEXT NOT NULL,
    strategy_hash TEXT NOT NULL,
    predictor TEXT NOT NULL,
    condition_json TEXT NOT NULL,
    condition_count INTEGER NOT NULL,
    status TEXT NOT NULL,
    train_samples INTEGER NOT NULL,
    validation_samples INTEGER NOT NULL,
    test_samples INTEGER NOT NULL,
    trigger_count INTEGER NOT NULL,
    hit_count INTEGER NOT NULL,
    miss_count INTEGER NOT NULL,
    accuracy REAL,
    validation_accuracy REAL,
    test_accuracy REAL,
    walk_forward_accuracy REAL,
    max_consecutive_hits INTEGER NOT NULL,
    max_consecutive_misses INTEGER NOT NULL,
    recent_20_accuracy REAL,
    recent_50_accuracy REAL,
    recent_100_accuracy REAL,
    stability_gap REAL,
    PRIMARY KEY(run_id, strategy_id)
);
CREATE TABLE IF NOT EXISTS strategy_triggers (
    run_id TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    issue INTEGER NOT NULL,
    dataset_split TEXT NOT NULL,
    predicted_combinations TEXT NOT NULL,
    actual_combination TEXT NOT NULL,
    hit INTEGER NOT NULL CHECK(hit IN (0,1)),
    PRIMARY KEY(run_id, strategy_id, issue),
    FOREIGN KEY(run_id, strategy_id) REFERENCES strategy_results(run_id, strategy_id)
);
CREATE TABLE IF NOT EXISTS candidate_strategies (
    strategy_id TEXT PRIMARY KEY,
    strategy_hash TEXT NOT NULL UNIQUE,
    predictor TEXT NOT NULL,
    condition_json TEXT NOT NULL,
    condition_count INTEGER NOT NULL,
    created_run_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status = 'RESEARCH_ONLY')
);
CREATE TABLE IF NOT EXISTS candidate_evaluations (
    run_id TEXT NOT NULL,
    strategy_id TEXT NOT NULL REFERENCES candidate_strategies(strategy_id),
    trigger_count INTEGER NOT NULL,
    hit_count INTEGER NOT NULL,
    miss_count INTEGER NOT NULL,
    accuracy REAL,
    walk_forward_accuracy REAL,
    max_consecutive_misses INTEGER NOT NULL,
    PRIMARY KEY(run_id, strategy_id)
);
CREATE TABLE IF NOT EXISTS forward_strategies (
    strategy_id TEXT PRIMARY KEY,
    strategy_hash TEXT NOT NULL UNIQUE,
    predictor TEXT NOT NULL,
    condition_json TEXT NOT NULL,
    frozen_at TEXT NOT NULL,
    frozen_after_issue INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status = 'RESEARCH_ONLY')
);
CREATE TABLE IF NOT EXISTS forward_evaluations (
    strategy_id TEXT NOT NULL REFERENCES forward_strategies(strategy_id),
    issue INTEGER NOT NULL,
    evaluated_at TEXT NOT NULL,
    triggered INTEGER NOT NULL CHECK(triggered IN (0,1)),
    predicted_combinations TEXT NOT NULL,
    actual_combination TEXT NOT NULL,
    hit INTEGER CHECK(hit IN (0,1)),
    PRIMARY KEY(strategy_id, issue)
);
CREATE TABLE IF NOT EXISTS production_periods (
    issue INTEGER PRIMARY KEY,
    timestamp TEXT NOT NULL,
    actual_result TEXT NOT NULL,
    actual_sum INTEGER NOT NULL CHECK(actual_sum BETWEEN 0 AND 27),
    actual_big_small TEXT NOT NULL CHECK(actual_big_small IN ('大','小')),
    actual_odd_even TEXT NOT NULL CHECK(actual_odd_even IN ('单','双')),
    actual_combination TEXT NOT NULL CHECK(actual_combination IN ('大单','大双','小单','小双')),
    generated_at TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    algorithm_set_sha256 TEXT NOT NULL,
    prediction_count INTEGER NOT NULL CHECK(prediction_count = 100),
    source TEXT NOT NULL CHECK(source = 'VIP100_LOCAL_V2'),
    prediction_sha256 TEXT NOT NULL,
    outcome_sha256 TEXT NOT NULL,
    inserted_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS production_predictions (
    issue INTEGER NOT NULL REFERENCES production_periods(issue),
    position INTEGER NOT NULL CHECK(position BETWEEN 1 AND 100),
    algorithm_id TEXT NOT NULL,
    formula TEXT NOT NULL,
    prediction INTEGER NOT NULL CHECK(prediction BETWEEN 0 AND 27),
    hit INTEGER NOT NULL CHECK(hit IN (0,1)),
    source TEXT NOT NULL CHECK(source = 'VIP100_LOCAL_V2'),
    PRIMARY KEY(issue, algorithm_id),
    UNIQUE(issue, position)
);
CREATE TABLE IF NOT EXISTS production_analysis_periods (
    issue INTEGER PRIMARY KEY REFERENCES production_periods(issue),
    big_odd_count INTEGER NOT NULL,
    big_even_count INTEGER NOT NULL,
    small_odd_count INTEGER NOT NULL,
    small_even_count INTEGER NOT NULL,
    big_count INTEGER NOT NULL,
    small_count INTEGER NOT NULL,
    odd_count INTEGER NOT NULL,
    even_count INTEGER NOT NULL,
    minimum_count INTEGER NOT NULL,
    maximum_count INTEGER NOT NULL,
    max_min_spread INTEGER NOT NULL,
    lowest_combination TEXT NOT NULL,
    second_lowest_combination TEXT NOT NULL,
    highest_combination TEXT NOT NULL,
    second_highest_combination TEXT NOT NULL,
    lowest_is_unique INTEGER NOT NULL CHECK(lowest_is_unique IN (0,1)),
    highest_is_unique INTEGER NOT NULL CHECK(highest_is_unique IN (0,1)),
    lowest_gap INTEGER NOT NULL,
    highest_gap INTEGER NOT NULL,
    four_combo_concentration REAL NOT NULL,
    prediction_concentration REAL NOT NULL,
    prediction_dispersion REAL NOT NULL,
    prediction_stddev REAL NOT NULL,
    analysis_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS production_analysis_combo_counts (
    issue INTEGER NOT NULL REFERENCES production_analysis_periods(issue),
    combination TEXT NOT NULL CHECK(combination IN ('大单','大双','小单','小双')),
    count INTEGER NOT NULL,
    low_rank INTEGER NOT NULL,
    high_rank INTEGER NOT NULL,
    PRIMARY KEY(issue, combination)
);
CREATE TABLE IF NOT EXISTS production_audits (
    issue INTEGER PRIMARY KEY,
    local_count INTEGER NOT NULL,
    reference_count INTEGER NOT NULL,
    match_count INTEGER NOT NULL,
    mismatch_count INTEGER NOT NULL,
    capture_stable INTEGER NOT NULL CHECK(capture_stable IN (0,1)),
    status TEXT NOT NULL CHECK(status IN ('MATCH','AUDIT_MISMATCH','LE28_REFERENCE_UNAVAILABLE')),
    audited_at TEXT NOT NULL,
    evidence_sha256 TEXT
);
CREATE TABLE IF NOT EXISTS production_audit_corrections (
    issue INTEGER PRIMARY KEY REFERENCES production_audits(issue),
    original_status TEXT NOT NULL,
    corrected_status TEXT NOT NULL CHECK(corrected_status IN ('MATCH','AUDIT_MISMATCH')),
    corrected_capture_stable INTEGER NOT NULL CHECK(corrected_capture_stable IN (0,1)),
    reason TEXT NOT NULL,
    corrected_at TEXT NOT NULL,
    evidence_sha256 TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_production_predictions_algorithm
ON production_predictions(algorithm_id, issue);
CREATE TABLE IF NOT EXISTS strategy_rule_versions (
    strategy_id TEXT NOT NULL,
    strategy_name TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    rule_hash TEXT NOT NULL,
    predictor TEXT NOT NULL,
    condition_json TEXT NOT NULL,
    frozen_at TEXT NOT NULL,
    PRIMARY KEY(strategy_id, strategy_version),
    UNIQUE(strategy_id, rule_hash)
);
CREATE TABLE IF NOT EXISTS strategy_prediction_history (
    target_issue INTEGER NOT NULL,
    strategy_id TEXT NOT NULL,
    strategy_name TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    rule_hash TEXT NOT NULL,
    triggered INTEGER NOT NULL CHECK(triggered IN (0,1)),
    current_prediction TEXT,
    prediction_status TEXT NOT NULL CHECK(prediction_status IN (
        'READY','NOT_TRIGGERED','WAITING_DATA','INVALID_INPUT','MISSED_FORWARD'
    )),
    generated_at TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('FORWARD','RECONSTRUCTED')),
    vip100_source TEXT NOT NULL,
    vip100_prediction_sha256 TEXT NOT NULL,
    PRIMARY KEY(target_issue, strategy_id, strategy_version, source),
    FOREIGN KEY(strategy_id, strategy_version)
        REFERENCES strategy_rule_versions(strategy_id, strategy_version),
    CHECK(
        (prediction_status='READY' AND triggered=1 AND current_prediction IS NOT NULL)
        OR (prediction_status!='READY' AND triggered=0 AND current_prediction IS NULL)
    )
);
CREATE TABLE IF NOT EXISTS strategy_prediction_settlements (
    target_issue INTEGER NOT NULL,
    strategy_id TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('FORWARD','RECONSTRUCTED')),
    actual_result TEXT NOT NULL,
    validation_status TEXT NOT NULL CHECK(validation_status IN (
        'PASS','FAIL','NOT_TRIGGERED','INVALID_INPUT','MISSED_FORWARD'
    )),
    settled_at TEXT NOT NULL,
    PRIMARY KEY(target_issue, strategy_id, strategy_version, source),
    FOREIGN KEY(target_issue, strategy_id, strategy_version, source)
        REFERENCES strategy_prediction_history(
            target_issue, strategy_id, strategy_version, source
        )
);
CREATE INDEX IF NOT EXISTS idx_strategy_prediction_history_strategy
ON strategy_prediction_history(strategy_id, target_issue, source);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    connection.execute(
        "INSERT INTO metadata(key, value) VALUES('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE metadata.value<>excluded.value",
        (SCHEMA_VERSION,),
    )
    connection.commit()
    return connection


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def insert_exact(connection: sqlite3.Connection, table: str, key: dict, values: dict) -> bool:
    where = " AND ".join(f"{column} = ?" for column in key)
    existing = connection.execute(
        f"SELECT * FROM {table} WHERE {where}", tuple(key.values())
    ).fetchone()
    expected = {**key, **values}
    if existing is not None:
        observed = {column: existing[column] for column in expected}
        if observed != expected:
            raise ValueError(f"immutable duplicate differs in {table}: {key}")
        return False
    columns = list(expected)
    placeholders = ",".join("?" for _ in columns)
    connection.execute(
        f"INSERT INTO {table}({','.join(columns)}) VALUES({placeholders})",
        tuple(expected[column] for column in columns),
    )
    return True
