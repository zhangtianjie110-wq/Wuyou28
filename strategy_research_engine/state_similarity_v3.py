from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import heapq
import json
import math
from pathlib import Path
import sqlite3
import statistics
import time
from typing import Sequence

from .large_sample_v1 import (
    COMBINATIONS,
    DEFAULT_REPLAY_DB,
    DEFAULT_STRATEGY_DB,
    EXPECTED_ALGORITHM_HASH,
    load_reconstructed_dataset,
)


ENGINE_ROOT = Path(__file__).resolve().parents[2]
RESEARCH_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PRODUCTION_DIR = ENGINE_ROOT / "data" / "vip100_production_v2" / "predictions"
DEFAULT_REPORT = RESEARCH_ROOT / "data" / "reports" / "state_similarity_v3_latest.json"

SCHEMA_VERSION = "strategy-state-similarity-v3"
SOURCE_TYPE = "RECONSTRUCTED"
WARMUP_ISSUES = 500
MIN_SIMILAR_SAMPLES = 30
SEGMENT_SIZE = 250
DISTANCE_PERCENTILE = 0.95
RECENCY_SCALE = 500.0
MAX_TRAIN_CANDIDATES = 10
MAX_VALIDATION_SURVIVORS = 5
MAX_TESTED_METHODS = 5
MAX_FINAL_CANDIDATES = 5
K_VALUES = (20, 30, 50, 100, 200)
DISTANCE_METHODS = ("EUCLIDEAN", "MANHATTAN")
STATE_REPRESENTATIONS = ("RAW_DISTRIBUTION", "RANK_DISTRIBUTION")
TIME_DECAYS = ("EQUAL", "RECENCY_DECAY")
PAIR_OPTIONS = tuple(
    (left, right)
    for index, left in enumerate(COMBINATIONS)
    for right in COMBINATIONS[index + 1 :]
)
PAIR_KEYS = tuple("+".join(pair) for pair in PAIR_OPTIONS)


SCHEMA = """
CREATE TABLE IF NOT EXISTS state_v3_runs (
    run_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type='RECONSTRUCTED'),
    dataset_hash TEXT NOT NULL,
    total_issues INTEGER NOT NULL,
    warmup_issues INTEGER NOT NULL,
    strict_replay_issues INTEGER NOT NULL,
    train_start INTEGER NOT NULL,
    train_end INTEGER NOT NULL,
    validation_start INTEGER NOT NULL,
    validation_end INTEGER NOT NULL,
    test_start INTEGER NOT NULL,
    test_end INTEGER NOT NULL,
    generated_methods INTEGER NOT NULL,
    train_eligible INTEGER NOT NULL,
    validation_survivors INTEGER NOT NULL,
    tested_methods INTEGER NOT NULL,
    final_candidates INTEGER NOT NULL,
    best_method_id TEXT,
    evidence TEXT NOT NULL,
    best_summary_json TEXT NOT NULL,
    baseline_json TEXT NOT NULL,
    timing_json TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status='COMPLETE'),
    UNIQUE(dataset_hash, schema_version)
);
CREATE TABLE IF NOT EXISTS state_v3_methods (
    run_id TEXT NOT NULL REFERENCES state_v3_runs(run_id),
    method_id TEXT NOT NULL,
    method_version TEXT NOT NULL,
    rule_hash TEXT NOT NULL,
    representation TEXT NOT NULL,
    distance_method TEXT NOT NULL,
    k_value INTEGER NOT NULL,
    time_decay TEXT NOT NULL,
    min_similar_samples INTEGER NOT NULL,
    distance_threshold REAL,
    train_metrics_json TEXT NOT NULL,
    validation_metrics_json TEXT NOT NULL,
    test_metrics_json TEXT NOT NULL,
    strict_metrics_json TEXT NOT NULL,
    recent_metrics_json TEXT NOT NULL,
    stage_status TEXT NOT NULL,
    lifecycle TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id, method_id),
    UNIQUE(run_id, rule_hash)
);
CREATE TABLE IF NOT EXISTS state_v3_replay (
    run_id TEXT NOT NULL,
    method_id TEXT NOT NULL,
    target_issue INTEGER NOT NULL,
    dataset_split TEXT NOT NULL CHECK(dataset_split IN ('TRAIN','VALIDATION','TEST')),
    source_type TEXT NOT NULL CHECK(source_type='RECONSTRUCTED'),
    historical_pool_size INTEGER NOT NULL,
    historical_max_issue INTEGER NOT NULL,
    similar_sample_count INTEGER NOT NULL,
    average_distance REAL NOT NULL,
    maximum_distance REAL NOT NULL,
    selected_pair_json TEXT,
    actual_combination TEXT NOT NULL,
    triggered INTEGER NOT NULL CHECK(triggered IN (0,1)),
    hit INTEGER,
    PRIMARY KEY(run_id, method_id, target_issue),
    FOREIGN KEY(run_id, method_id) REFERENCES state_v3_methods(run_id, method_id)
);
CREATE TABLE IF NOT EXISTS state_v3_segments (
    run_id TEXT NOT NULL,
    method_id TEXT NOT NULL,
    segment_index INTEGER NOT NULL,
    start_issue INTEGER NOT NULL,
    end_issue INTEGER NOT NULL,
    triggers INTEGER NOT NULL,
    hits INTEGER NOT NULL,
    misses INTEGER NOT NULL,
    accuracy REAL,
    ci_low REAL,
    ci_high REAL,
    max_consecutive_misses INTEGER NOT NULL,
    PRIMARY KEY(run_id, method_id, segment_index)
);
CREATE TABLE IF NOT EXISTS state_v3_current_state (
    run_id TEXT PRIMARY KEY REFERENCES state_v3_runs(run_id),
    target_issue INTEGER NOT NULL,
    algorithm_hash TEXT NOT NULL,
    prediction_count INTEGER NOT NULL,
    generated_at TEXT,
    features_json TEXT NOT NULL,
    state_label TEXT NOT NULL,
    similar_sample_count INTEGER NOT NULL,
    average_distance REAL NOT NULL,
    maximum_distance REAL NOT NULL,
    selected_pair_json TEXT,
    pair_statistics_json TEXT NOT NULL,
    recent_state TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS state_v3_current_neighbors (
    run_id TEXT NOT NULL REFERENCES state_v3_runs(run_id),
    neighbor_rank INTEGER NOT NULL,
    historical_issue INTEGER NOT NULL,
    distance REAL NOT NULL,
    similarity REAL NOT NULL,
    counts_json TEXT NOT NULL,
    actual_combination TEXT NOT NULL,
    hit_pairs_json TEXT NOT NULL,
    PRIMARY KEY(run_id, neighbor_rank)
);
"""


@dataclass(frozen=True)
class SimilarityMethod:
    method_id: str
    method_version: str
    rule_hash: str
    representation: str
    distance_method: str
    k_value: int
    time_decay: str
    min_similar_samples: int = MIN_SIMILAR_SAMPLES

    @property
    def definition(self) -> dict:
        return {
            "representation": self.representation,
            "distance_method": self.distance_method,
            "k_value": self.k_value,
            "time_decay": self.time_decay,
            "min_similar_samples": self.min_similar_samples,
            "distance_percentile": DISTANCE_PERCENTILE,
            "recency_scale": RECENCY_SCALE,
        }


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha(value: object) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def build_state(counts: dict[str, int]) -> dict:
    """Build pre-draw state features from VIP100 counts only."""

    normalized = tuple(int(counts[name]) / 100.0 for name in COMBINATIONS)
    ranking = tuple(sorted(COMBINATIONS, key=lambda name: (int(counts[name]), COMBINATIONS.index(name))))
    ranked_counts = tuple(int(counts[name]) for name in ranking)
    ranked_distribution = tuple(value / 100.0 for value in ranked_counts)
    minimum = ranked_counts[0]
    maximum = ranked_counts[-1]
    return {
        "counts": {name: int(counts[name]) for name in COMBINATIONS},
        "normalized_distribution": normalized,
        "rank_distribution": ranked_distribution,
        "ranking": ranking,
        "r1": ranking[0],
        "r2": ranking[1],
        "r3": ranking[2],
        "r4": ranking[3],
        "r1_count": ranked_counts[0],
        "r2_count": ranked_counts[1],
        "r3_count": ranked_counts[2],
        "r4_count": ranked_counts[3],
        "r1_r2_gap": ranked_counts[1] - ranked_counts[0],
        "r2_r3_gap": ranked_counts[2] - ranked_counts[1],
        "r3_r4_gap": ranked_counts[3] - ranked_counts[2],
        "spread": maximum - minimum,
        "standard_deviation": statistics.pstdev(normalized),
        "concentration": sum(value * value for value in normalized),
        "lowest_tied": ranked_counts.count(minimum) > 1,
        "highest_tied": ranked_counts.count(maximum) > 1,
        "lowest_tie_count": ranked_counts.count(minimum),
        "highest_tie_count": ranked_counts.count(maximum),
    }


def state_distance(left: Sequence[float], right: Sequence[float], method: str) -> float:
    """Distance accepts state vectors only; draw results cannot be supplied."""

    if len(left) != len(right):
        raise ValueError("state vector length mismatch")
    differences = [abs(float(a) - float(b)) for a, b in zip(left, right)]
    if method == "MANHATTAN":
        return sum(differences)
    if method == "EUCLIDEAN":
        return math.sqrt(sum(value * value for value in differences))
    raise ValueError(f"unsupported distance method: {method}")


def wilson_interval(hits: int, samples: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if samples <= 0:
        return 0.0, 0.0
    rate = hits / samples
    denominator = 1.0 + z * z / samples
    center = (rate + z * z / (2.0 * samples)) / denominator
    margin = z * math.sqrt((rate * (1.0 - rate) + z * z / (4.0 * samples)) / samples) / denominator
    return max(0.0, center - margin), min(1.0, center + margin)


def generate_methods() -> list[SimilarityMethod]:
    methods = []
    for representation in STATE_REPRESENTATIONS:
        for distance_method in DISTANCE_METHODS:
            for k_value in K_VALUES:
                for time_decay in TIME_DECAYS:
                    definition = {
                        "representation": representation,
                        "distance_method": distance_method,
                        "k_value": k_value,
                        "time_decay": time_decay,
                        "min_similar_samples": MIN_SIMILAR_SAMPLES,
                        "distance_percentile": DISTANCE_PERCENTILE,
                        "recency_scale": RECENCY_SCALE,
                    }
                    rule_hash = _sha({"schema": SCHEMA_VERSION, "method": definition})
                    methods.append(
                        SimilarityMethod(
                            method_id=f"SSV3_{rule_hash[:12]}",
                            method_version=f"v3-{rule_hash[:12]}",
                            rule_hash=rule_hash,
                            representation=representation,
                            distance_method=distance_method,
                            k_value=k_value,
                            time_decay=time_decay,
                        )
                    )
    return methods


def _vector(state: dict, representation: str) -> tuple[float, ...]:
    key = "normalized_distribution" if representation == "RAW_DISTRIBUTION" else "rank_distribution"
    return tuple(state[key])


def build_feature_matrices(states: Sequence[dict]) -> dict[str, tuple[tuple[float, ...], ...]]:
    return {
        representation: tuple(_vector(state, representation) for state in states)
        for representation in STATE_REPRESENTATIONS
    }


def _neighbor_order(matrix: Sequence[Sequence[float]], target_index: int, method: str, limit: int) -> list[tuple[float, int]]:
    target = matrix[target_index]
    return heapq.nsmallest(
        min(limit, target_index),
        ((state_distance(target, matrix[index], method), index) for index in range(target_index)),
        key=lambda item: (item[0], item[1]),
    )


def _pair_key(pair: Sequence[str]) -> str:
    return "+".join(sorted(pair, key=COMBINATIONS.index))


def select_pair_from_neighbors(neighbors: Sequence[tuple[float, int]], rows: Sequence[dict], target_index: int, time_decay: str) -> tuple[str, str]:
    """Use only outcomes from neighbor issues earlier than the target issue."""

    scores = {key: 0.0 for key in PAIR_KEYS}
    total_weight = 0.0
    for _distance, index in neighbors:
        age = target_index - index
        weight = 1.0 if time_decay == "EQUAL" else 1.0 / (1.0 + age / RECENCY_SCALE)
        total_weight += weight
        actual = str(rows[index]["actual_combination"])
        for pair, key in zip(PAIR_OPTIONS, PAIR_KEYS):
            if actual in pair:
                scores[key] += weight
    if not neighbors or total_weight <= 0:
        raise ValueError("neighbor set is empty")
    best_key = max(PAIR_KEYS, key=lambda key: (scores[key] / total_weight, -PAIR_KEYS.index(key)))
    return tuple(best_key.split("+"))  # type: ignore[return-value]


def _percentile(values: Sequence[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(value) for value in values)
    position = (len(ordered) - 1) * percentile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def _stage_records(rows: Sequence[dict], matrices: dict[str, Sequence[Sequence[float]]], methods: Sequence[SimilarityMethod], start_index: int, end_index: int, thresholds: dict[str, float] | None = None) -> dict[str, list[dict]]:
    records = {method.method_id: [] for method in methods}
    grouped: dict[tuple[str, str], list[SimilarityMethod]] = {}
    for method in methods:
        grouped.setdefault((method.representation, method.distance_method), []).append(method)
    for target_index in range(start_index, end_index):
        target_issue = int(rows[target_index]["issue"])
        target_actual = str(rows[target_index]["actual_combination"])
        for (representation, distance_method), group in grouped.items():
            ordered_neighbors = _neighbor_order(
                matrices[representation], target_index, distance_method,
                max(method.k_value for method in group),
            )
            for method in group:
                neighbors = ordered_neighbors[: method.k_value]
                distances = [item[0] for item in neighbors]
                pair = select_pair_from_neighbors(neighbors, rows, target_index, method.time_decay)
                average_distance = statistics.fmean(distances)
                threshold = thresholds.get(method.method_id) if thresholds is not None else None
                triggered = (
                    len(neighbors) >= method.min_similar_samples
                    and (threshold is None or average_distance <= threshold)
                )
                records[method.method_id].append(
                    {
                        "target_issue": target_issue,
                        "dataset_split": "TRAIN" if target_index < 3500 else "VALIDATION" if target_index < 4250 else "TEST",
                        "historical_pool_size": target_index,
                        "historical_max_issue": int(rows[target_index - 1]["issue"]),
                        "similar_sample_count": len(neighbors),
                        "average_distance": average_distance,
                        "maximum_distance": max(distances),
                        "selected_pair": pair,
                        "actual_combination": target_actual,
                        "triggered": triggered,
                        "hit": target_actual in pair if triggered else None,
                    }
                )
    return records


def _apply_train_threshold(records: Sequence[dict], threshold: float, min_samples: int) -> list[dict]:
    values = []
    for record in records:
        triggered = record["similar_sample_count"] >= min_samples and record["average_distance"] <= threshold
        values.append({**record, "triggered": triggered, "hit": record["actual_combination"] in record["selected_pair"] if triggered else None})
    return values


def replay_metrics(records: Sequence[dict]) -> dict:
    triggered = [record for record in records if record.get("triggered")]
    hits = sum(bool(record.get("hit")) for record in triggered)
    samples = len(triggered)
    misses = samples - hits
    ci_low, ci_high = wilson_interval(hits, samples)
    max_hits = max_misses = current_hits = current_misses = 0
    for record in triggered:
        if record["hit"]:
            current_hits += 1
            current_misses = 0
            max_hits = max(max_hits, current_hits)
        else:
            current_misses += 1
            current_hits = 0
            max_misses = max(max_misses, current_misses)
    issues = [int(record["target_issue"]) for record in triggered]
    intervals = [right - left for left, right in zip(issues, issues[1:])]
    return {
        "targets": len(records),
        "triggers": samples,
        "hits": hits,
        "misses": misses,
        "accuracy": hits / samples if samples else None,
        "ci_low": ci_low if samples else None,
        "ci_high": ci_high if samples else None,
        "max_consecutive_hits": max_hits,
        "max_consecutive_misses": max_misses,
        "average_trigger_interval": statistics.fmean(intervals) if intervals else None,
    }


def _recent_metrics(records: Sequence[dict]) -> dict:
    return {str(window): replay_metrics(records[-window:]) for window in (30, 50, 100, 200, 500)}


def _recent_state(recent: dict, long_rate: float | None) -> str:
    if long_rate is None:
        return "INSUFFICIENT_SAMPLE"
    fifty = recent["50"]
    hundred = recent["100"]
    if min(fifty["triggers"], hundred["triggers"]) < MIN_SIMILAR_SAMPLES:
        return "INSUFFICIENT_SAMPLE"
    differences = (fifty["accuracy"] - long_rate, hundred["accuracy"] - long_rate)
    if all(value >= 0.03 for value in differences):
        return "RECENT_STRENGTHENING"
    if all(value <= -0.03 for value in differences):
        return "RECENT_WEAKENING"
    return "BASICALLY_STABLE"


def segment_metrics(records: Sequence[dict]) -> list[dict]:
    segments = []
    for start in range(0, len(records), SEGMENT_SIZE):
        block = list(records[start : start + SEGMENT_SIZE])
        metrics = replay_metrics(block)
        segments.append(
            {
                "segment_index": len(segments) + 1,
                "start_issue": int(block[0]["target_issue"]),
                "end_issue": int(block[-1]["target_issue"]),
                **metrics,
            }
        )
    return segments


def _fixed_baselines(rows: Sequence[dict]) -> dict:
    strict = rows[WARMUP_ISSUES:]
    result = {}
    for pair, key in zip(PAIR_OPTIONS, PAIR_KEYS):
        records = [
            {"target_issue": row["issue"], "triggered": True, "hit": row["actual_combination"] in pair}
            for row in strict
        ]
        result[key] = replay_metrics(records)
    return result


def _table_exists(connection, name: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _historical_strategy_baseline(database_path: Path, prefix: str, replay_start: int, replay_end: int) -> dict:
    if not Path(database_path).is_file():
        return {}
    connection = sqlite3.connect(f"file:{Path(database_path).resolve().as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    try:
        candidate_table = f"{prefix}_candidates"
        trigger_table = f"{prefix}_triggers"
        if not _table_exists(connection, candidate_table) or not _table_exists(connection, trigger_table):
            return {}
        candidates = connection.execute(f"SELECT * FROM {candidate_table}").fetchall()
        if not candidates:
            return {}
        best = max(candidates, key=lambda row: json.loads(str(row["full_metrics_json"])).get("accuracy") or 0.0)
        issue_column = "target_issue" if prefix == "dynamic_v2" else "issue"
        rows = connection.execute(
            f"SELECT * FROM {trigger_table} WHERE run_id=? AND strategy_id=? AND {issue_column} BETWEEN ? AND ? ORDER BY {issue_column}",
            (best["run_id"], best["strategy_id"], replay_start, replay_end),
        ).fetchall()
        records = [
            {"target_issue": int(row[issue_column]), "triggered": True, "hit": bool(row["hit"])}
            for row in rows
        ]
        return {"strategy_id": str(best["strategy_id"]), **replay_metrics(records)}
    finally:
        connection.close()


def _rank_train(method: SimilarityMethod, metrics: dict) -> tuple:
    return (
        metrics.get("ci_low") or 0.0,
        metrics.get("accuracy") or 0.0,
        metrics.get("triggers") or 0,
        -method.k_value,
        method.time_decay == "EQUAL",
    )


def _validation_pass(train: dict, validation: dict) -> bool:
    return (
        validation["triggers"] >= 100
        and validation["accuracy"] is not None
        and train["accuracy"] is not None
        and abs(validation["accuracy"] - train["accuracy"]) <= 0.05
    )


def _current_row(production_dir: Path) -> tuple[dict, dict]:
    files = sorted(
        (path for path in Path(production_dir).glob("*.json") if path.stem.isdigit()),
        key=lambda path: int(path.stem),
    )
    if not files:
        raise FileNotFoundError("no VIP100 production prediction available")
    document = json.loads(files[-1].read_text(encoding="utf-8-sig"))
    records = document.get("records") or []
    if len(records) != 100 or int(document.get("prediction_count", 0)) != 100:
        raise ValueError("current VIP100 prediction is not 100/100")
    if str(document.get("algorithm_hash")) != EXPECTED_ALGORITHM_HASH:
        raise ValueError("current VIP100 algorithm hash mismatch")
    counts = {name: 0 for name in COMBINATIONS}
    for record in records:
        counts[str(record["combination"])] += 1
    if sum(counts.values()) != 100:
        raise ValueError("current VIP100 four-combination total is not 100")
    return {
        "issue": int(document.get("target_issue") or document["issue"]),
        "counts": counts,
    }, document


def _current_analysis(rows: Sequence[dict], matrices: dict[str, Sequence[Sequence[float]]], method: SimilarityMethod, threshold: float, production_dir: Path) -> dict:
    current_row, document = _current_row(production_dir)
    current_state = build_state(current_row["counts"])
    vector = _vector(current_state, method.representation)
    neighbors = heapq.nsmallest(
        method.k_value,
        ((state_distance(vector, historical, method.distance_method), index) for index, historical in enumerate(matrices[method.representation])),
        key=lambda item: (item[0], int(rows[item[1]]["issue"])),
    )
    pair = select_pair_from_neighbors(neighbors, rows, len(rows), method.time_decay)
    distances = [item[0] for item in neighbors]
    average_distance = statistics.fmean(distances)
    state_label = "HISTORICALLY_SIMILAR"
    if len(neighbors) < method.min_similar_samples or average_distance > threshold:
        state_label = "INSUFFICIENT_HISTORICAL_SIMILARITY"
    pair_statistics = {}
    for pair_option, key in zip(PAIR_OPTIONS, PAIR_KEYS):
        hits = sum(rows[index]["actual_combination"] in pair_option for _distance, index in neighbors)
        low, high = wilson_interval(hits, len(neighbors))
        pair_statistics[key] = {
            "samples": len(neighbors),
            "hits": hits,
            "misses": len(neighbors) - hits,
            "accuracy": hits / len(neighbors) if neighbors else None,
            "ci_low": low if neighbors else None,
            "ci_high": high if neighbors else None,
        }
    normalized_neighbors = []
    for rank, (distance, index) in enumerate(neighbors, start=1):
        actual = str(rows[index]["actual_combination"])
        normalized_neighbors.append(
            {
                "rank": rank,
                "historical_issue": int(rows[index]["issue"]),
                "distance": distance,
                "similarity": 1.0 / (1.0 + distance),
                "counts": dict(rows[index]["counts"]),
                "actual_combination": actual,
                "hit_pairs": [key for pair_option, key in zip(PAIR_OPTIONS, PAIR_KEYS) if actual in pair_option],
            }
        )
    return {
        "target_issue": current_row["issue"],
        "algorithm_hash": str(document["algorithm_hash"]),
        "prediction_count": 100,
        "generated_at": document.get("generated_at"),
        "features": current_state,
        "state_label": state_label,
        "similar_sample_count": len(neighbors),
        "average_distance": average_distance,
        "maximum_distance": max(distances),
        "selected_pair": pair,
        "pair_statistics": pair_statistics,
        "neighbors": normalized_neighbors,
    }


def run_smoke(rows: Sequence[dict], replay_issues: int = 200) -> dict:
    ordered = sorted(rows, key=lambda row: int(row["issue"]))
    if len(ordered) < WARMUP_ISSUES + replay_issues:
        raise ValueError("smoke replay requires warmup plus replay issues")
    states = [build_state(row["counts"]) for row in ordered]
    matrices = build_feature_matrices(states)
    methods = generate_methods()
    records = _stage_records(
        ordered, matrices, methods, WARMUP_ISSUES, WARMUP_ISSUES + replay_issues
    )
    leakage = any(
        row["historical_max_issue"] >= row["target_issue"]
        for values in records.values()
        for row in values
    )
    return {
        "warmup_issues": WARMUP_ISSUES,
        "replay_issues": replay_issues,
        "generated_methods": len(methods),
        "feature_rows": len(states),
        "future_data_leakage": leakage,
    }


def run_pipeline(rows: Sequence[dict], strategy_db: Path = DEFAULT_STRATEGY_DB, production_dir: Path = DEFAULT_PRODUCTION_DIR) -> dict:
    started = time.perf_counter()
    ordered = sorted(rows, key=lambda row: int(row["issue"]))
    if len(ordered) != 5000:
        raise ValueError(f"state v3 requires exactly 5000 issues, got {len(ordered)}")
    if (ordered[0]["issue"], ordered[-1]["issue"]) != (3481908, 3486907):
        raise ValueError("state v3 dataset boundaries do not match frozen v1/v2 boundaries")
    states = [build_state(row["counts"]) for row in ordered]
    matrices = build_feature_matrices(states)
    methods = generate_methods()

    train_raw = _stage_records(ordered, matrices, methods, WARMUP_ISSUES, 3500)
    thresholds = {
        method.method_id: _percentile(
            [record["average_distance"] for record in train_raw[method.method_id]],
            DISTANCE_PERCENTILE,
        )
        for method in methods
    }
    train_records = {
        method.method_id: _apply_train_threshold(
            train_raw[method.method_id], thresholds[method.method_id], method.min_similar_samples
        )
        for method in methods
    }
    train_metrics = {key: replay_metrics(value) for key, value in train_records.items()}
    eligible = [
        method for method in methods
        if train_metrics[method.method_id]["triggers"] >= 100
    ]
    train_candidates = sorted(
        eligible, key=lambda method: _rank_train(method, train_metrics[method.method_id]), reverse=True
    )[:MAX_TRAIN_CANDIDATES]

    validation_records = _stage_records(ordered, matrices, train_candidates, 3500, 4250, thresholds)
    validation_metrics = {key: replay_metrics(value) for key, value in validation_records.items()}
    validation_survivors = [
        method for method in train_candidates
        if _validation_pass(train_metrics[method.method_id], validation_metrics[method.method_id])
    ]
    validation_survivors.sort(
        key=lambda method: (
            min(train_metrics[method.method_id]["ci_low"], validation_metrics[method.method_id]["ci_low"]),
            -abs(train_metrics[method.method_id]["accuracy"] - validation_metrics[method.method_id]["accuracy"]),
        ),
        reverse=True,
    )
    validation_survivors = validation_survivors[:MAX_VALIDATION_SURVIVORS]
    tested_methods = validation_survivors[:MAX_TESTED_METHODS]

    test_records = _stage_records(ordered, matrices, tested_methods, 4250, 5000, thresholds)
    test_metrics = {key: replay_metrics(value) for key, value in test_records.items()}
    strict_records = {
        method.method_id: train_records[method.method_id]
        + validation_records[method.method_id]
        + test_records[method.method_id]
        for method in tested_methods
    }
    strict_metrics = {key: replay_metrics(value) for key, value in strict_records.items()}
    recent_metrics = {key: _recent_metrics(value) for key, value in strict_records.items()}

    fixed = _fixed_baselines(ordered)
    fixed_best_key = max(PAIR_KEYS, key=lambda key: fixed[key]["accuracy"])
    fixed_best = fixed[fixed_best_key]
    replay_start, replay_end = int(ordered[WARMUP_ISSUES]["issue"]), int(ordered[-1]["issue"])
    v1 = _historical_strategy_baseline(strategy_db, "large_sample", replay_start, replay_end)
    v2 = _historical_strategy_baseline(strategy_db, "dynamic_v2", replay_start, replay_end)
    baselines = {
        "replay_start": replay_start,
        "replay_end": replay_end,
        "fixed_pairs": fixed,
        "fixed_best_pair": fixed_best_key,
        "fixed_best": fixed_best,
        "v1": v1,
        "v2": v2,
        "simple_no_state": {"accuracy": 0.5},
    }

    def clear_improvement(method: SimilarityMethod) -> bool:
        metrics = strict_metrics[method.method_id]
        return (
            metrics["ci_low"] is not None
            and fixed_best["ci_high"] is not None
            and metrics["ci_low"] > fixed_best["ci_high"]
        )

    final_candidates = [method for method in tested_methods if clear_improvement(method)][
        :MAX_FINAL_CANDIDATES
    ]
    best_method = tested_methods[0] if tested_methods else None
    segments = segment_metrics(strict_records[best_method.method_id]) if best_method else []
    recent_state = (
        _recent_state(recent_metrics[best_method.method_id], strict_metrics[best_method.method_id]["accuracy"])
        if best_method else "INSUFFICIENT_SAMPLE"
    )
    current = (
        _current_analysis(ordered, matrices, best_method, thresholds[best_method.method_id], production_dir)
        if best_method else {}
    )
    if current:
        current["recent_state"] = recent_state

    stable_60 = any(
        all(
            metrics[method.method_id]["accuracy"] is not None
            and metrics[method.method_id]["accuracy"] >= 0.60
            for metrics in (train_metrics, validation_metrics, test_metrics)
        )
        for method in tested_methods
    )
    stable_65 = any(
        all(
            metrics[method.method_id]["accuracy"] is not None
            and metrics[method.method_id]["accuracy"] >= 0.65
            for metrics in (train_metrics, validation_metrics, test_metrics)
        )
        for method in tested_methods
    )
    segment_rates = [item["accuracy"] for item in segments if item["accuracy"] is not None]
    evidence = "WEAK"
    if final_candidates:
        evidence = "STRONG"
    elif best_method and strict_metrics[best_method.method_id]["accuracy"] > fixed_best["accuracy"]:
        evidence = "MODERATE"
    dataset_hash = _sha(
        [{"issue": row["issue"], "counts": row["counts"], "actual": row["actual_combination"]} for row in ordered]
    )
    best_summary = {}
    if best_method:
        method_id = best_method.method_id
        best_summary = {
            "method_id": method_id,
            "method_version": best_method.method_version,
            "rule_hash": best_method.rule_hash,
            "definition": best_method.definition,
            "distance_threshold": thresholds[method_id],
            "train": train_metrics[method_id],
            "validation": validation_metrics[method_id],
            "test": test_metrics[method_id],
            "strict": strict_metrics[method_id],
            "recent": recent_metrics[method_id],
            "recent_state": recent_state,
            "segments": {
                "count": len(segments),
                "minimum_accuracy": min(segment_rates) if segment_rates else None,
                "maximum_accuracy": max(segment_rates) if segment_rates else None,
                "median_accuracy": statistics.median(segment_rates) if segment_rates else None,
            },
            "gains": {
                "fixed": strict_metrics[method_id]["accuracy"] - fixed_best["accuracy"],
                "v1": strict_metrics[method_id]["accuracy"] - v1["accuracy"] if v1.get("accuracy") is not None else None,
                "v2": strict_metrics[method_id]["accuracy"] - v2["accuracy"] if v2.get("accuracy") is not None else None,
            },
            "clear_improvement": clear_improvement(best_method),
        }
    return {
        "run_id": f"SSV3_{dataset_hash[:16]}",
        "dataset_hash": dataset_hash,
        "rows": ordered,
        "methods": methods,
        "thresholds": thresholds,
        "train_records": train_records,
        "train_metrics": train_metrics,
        "eligible": eligible,
        "train_candidates": train_candidates,
        "validation_records": validation_records,
        "validation_metrics": validation_metrics,
        "validation_survivors": validation_survivors,
        "test_records": test_records,
        "test_metrics": test_metrics,
        "tested_methods": tested_methods,
        "strict_records": strict_records,
        "strict_metrics": strict_metrics,
        "recent_metrics": recent_metrics,
        "segments": segments,
        "final_candidates": final_candidates,
        "best_method": best_method,
        "best_summary": best_summary,
        "baselines": baselines,
        "current": current,
        "stable_60": stable_60,
        "stable_65": stable_65,
        "evidence": evidence,
        "timing": {"total_seconds": time.perf_counter() - started},
    }


def persist_pipeline(result: dict, database_path: Path = DEFAULT_STRATEGY_DB) -> bool:
    database_path = Path(database_path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path, timeout=60)
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        connection.executescript(SCHEMA)
        if connection.execute("SELECT 1 FROM state_v3_runs WHERE run_id=?", (result["run_id"],)).fetchone():
            return False
        now = datetime.now(timezone.utc).isoformat()
        best_method = result["best_method"]
        with connection:
            connection.execute(
                "INSERT INTO state_v3_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    result["run_id"], SCHEMA_VERSION, SOURCE_TYPE, result["dataset_hash"], 5000,
                    WARMUP_ISSUES, 4500, 3481908, 3485407, 3485408, 3486157,
                    3486158, 3486907, len(result["methods"]), len(result["eligible"]),
                    len(result["validation_survivors"]), len(result["tested_methods"]),
                    len(result["final_candidates"]), best_method.method_id if best_method else None,
                    result["evidence"], _canonical(result["best_summary"]),
                    _canonical(result["baselines"]), _canonical(result["timing"]), now, now, "COMPLETE",
                ),
            )
            train_candidate_ids = {method.method_id for method in result["train_candidates"]}
            validation_ids = {method.method_id for method in result["validation_survivors"]}
            tested_ids = {method.method_id for method in result["tested_methods"]}
            final_ids = {method.method_id for method in result["final_candidates"]}
            for method in result["methods"]:
                method_id = method.method_id
                if method_id in final_ids:
                    stage, lifecycle = "FINAL_CANDIDATE", "OBSERVATION"
                elif method_id in tested_ids:
                    stage, lifecycle = "TESTED", "OBSERVATION"
                elif method_id in validation_ids:
                    stage, lifecycle = "VALIDATION_SURVIVOR", "RESEARCH_ONLY"
                elif method_id in train_candidate_ids:
                    stage, lifecycle = "TRAIN_CANDIDATE", "RESEARCH_ONLY"
                elif method_id in {item.method_id for item in result["eligible"]}:
                    stage, lifecycle = "TRAIN_ELIGIBLE", "RESEARCH_ONLY"
                else:
                    stage, lifecycle = "TRAIN_REJECTED", "RESEARCH_ONLY"
                connection.execute(
                    "INSERT INTO state_v3_methods VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        result["run_id"], method_id, method.method_version, method.rule_hash,
                        method.representation, method.distance_method, method.k_value,
                        method.time_decay, method.min_similar_samples,
                        result["thresholds"][method_id],
                        _canonical(result["train_metrics"].get(method_id, {})),
                        _canonical(result["validation_metrics"].get(method_id, {})),
                        _canonical(result["test_metrics"].get(method_id, {})),
                        _canonical(result["strict_metrics"].get(method_id, {})),
                        _canonical(result["recent_metrics"].get(method_id, {})),
                        stage, lifecycle, now,
                    ),
                )
            for method in result["tested_methods"]:
                for record in result["strict_records"][method.method_id]:
                    connection.execute(
                        "INSERT INTO state_v3_replay VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            result["run_id"], method.method_id, record["target_issue"],
                            record["dataset_split"], SOURCE_TYPE, record["historical_pool_size"],
                            record["historical_max_issue"], record["similar_sample_count"],
                            record["average_distance"], record["maximum_distance"],
                            _canonical(record["selected_pair"]), record["actual_combination"],
                            int(record["triggered"]), None if record["hit"] is None else int(record["hit"]),
                        ),
                    )
            if best_method:
                for segment in result["segments"]:
                    connection.execute(
                        "INSERT INTO state_v3_segments VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            result["run_id"], best_method.method_id, segment["segment_index"],
                            segment["start_issue"], segment["end_issue"], segment["triggers"],
                            segment["hits"], segment["misses"], segment["accuracy"],
                            segment["ci_low"], segment["ci_high"], segment["max_consecutive_misses"],
                        ),
                    )
            current = result["current"]
            if current:
                connection.execute(
                    "INSERT INTO state_v3_current_state VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        result["run_id"], current["target_issue"], current["algorithm_hash"],
                        current["prediction_count"], current["generated_at"],
                        _canonical(current["features"]), current["state_label"],
                        current["similar_sample_count"], current["average_distance"],
                        current["maximum_distance"], _canonical(current["selected_pair"]),
                        _canonical(current["pair_statistics"]), current["recent_state"],
                    ),
                )
                for neighbor in current["neighbors"]:
                    connection.execute(
                        "INSERT INTO state_v3_current_neighbors VALUES(?,?,?,?,?,?,?,?)",
                        (
                            result["run_id"], neighbor["rank"], neighbor["historical_issue"],
                            neighbor["distance"], neighbor["similarity"],
                            _canonical(neighbor["counts"]), neighbor["actual_combination"],
                            _canonical(neighbor["hit_pairs"]),
                        ),
                    )
        return True
    finally:
        connection.close()


def summary(result: dict) -> dict:
    return {
        "run_id": result["run_id"],
        "total_issues": 5000,
        "warmup_issues": WARMUP_ISSUES,
        "strict_replay_issues": 4500,
        "state_features": 18,
        "distance_methods": list(DISTANCE_METHODS),
        "k_values_tested": list(K_VALUES),
        "generated_methods": len(result["methods"]),
        "train_eligible": len(result["eligible"]),
        "validation_survivors": len(result["validation_survivors"]),
        "tested_methods": len(result["tested_methods"]),
        "final_v3_candidates": len(result["final_candidates"]),
        "best_method": result["best_summary"],
        "current_state": result["current"],
        "stable_60": result["stable_60"],
        "stable_65": result["stable_65"],
        "evidence": result["evidence"],
        "baselines": result["baselines"],
        "timing": result["timing"],
    }


def run_state_similarity_research(
    replay_db: Path = DEFAULT_REPLAY_DB,
    strategy_db: Path = DEFAULT_STRATEGY_DB,
    production_dir: Path = DEFAULT_PRODUCTION_DIR,
    report_path: Path = DEFAULT_REPORT,
) -> dict:
    rows, invalid = load_reconstructed_dataset(replay_db)
    if invalid:
        raise ValueError(f"state v3 found {len(invalid)} invalid reconstructed issues")
    result = run_pipeline(rows, strategy_db, production_dir)
    inserted = persist_pipeline(result, strategy_db)
    value = {**summary(result), "inserted": inserted}
    report_value = {**value, "current_state": {key: item for key, item in value["current_state"].items() if key != "neighbors"}}
    report_path = Path(report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = report_path.with_suffix(report_path.suffix + ".tmp")
    temporary.write_text(json.dumps(report_value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(report_path)
    return report_value


if __name__ == "__main__":
    print(json.dumps(run_state_similarity_research(), ensure_ascii=False, indent=2))
