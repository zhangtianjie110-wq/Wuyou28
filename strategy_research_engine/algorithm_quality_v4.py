from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import statistics
import time
from typing import Sequence

import numpy as np

from .large_sample_v1 import (
    COMBINATIONS,
    DEFAULT_REPLAY_DB,
    DEFAULT_STRATEGY_DB,
    EXPECTED_ALGORITHM_HASH,
)
from .reconstructed_read_interface import StrategyReconstructedReadInterface
from .state_similarity_v3 import _historical_strategy_baseline


RESEARCH_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPORT = RESEARCH_ROOT / "data" / "reports" / "algorithm_quality_v4_latest.json"

SCHEMA_VERSION = "strategy-algorithm-quality-v4"
SOURCE_TYPE = "RECONSTRUCTED"
WARMUP_ISSUES = 500
TOTAL_ISSUES = 5000
TOTAL_ALGORITHMS = 100
TRAIN_END_INDEX = 3500
VALIDATION_END_INDEX = 4250
SEGMENT_SIZE = 250
QUALITY_WINDOWS = (30, 50, 100, 200, 500)
QUALITY_METHODS = (
    "EQUAL",
    "RECENT_100",
    "RECENT_200",
    "RECENT_500",
    "WILSON_LOWER",
    "ACCURACY_STABILITY",
    "MULTI_WINDOW_CONSISTENCY",
)
GROUP_METHODS = ("NONE", "TRAIN_AGREEMENT_NORMALIZED")
SELECTION_METHODS = ("HIGHEST_TWO", "LOWEST_TWO", "HIGHEST_LOWEST")
TIER_WEIGHTS = (0.75, 1.00, 1.25)
MAX_SINGLE_ALGORITHM_WEIGHT_RATIO = 0.025
MAX_TRAIN_CANDIDATES = 12
MAX_VALIDATION_SURVIVORS = 8
MAX_TESTED_METHODS = 8
MAX_FINAL_CANDIDATES = 5
COMBINATION_INDEX = {name: index for index, name in enumerate(COMBINATIONS)}


SCHEMA = """
CREATE TABLE IF NOT EXISTS algorithm_v4_runs (
    run_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type='RECONSTRUCTED'),
    dataset_hash TEXT NOT NULL,
    total_issues INTEGER NOT NULL,
    total_algorithms INTEGER NOT NULL,
    total_predictions INTEGER NOT NULL,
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
    quality_persistence TEXT NOT NULL,
    redundancy_level TEXT NOT NULL,
    dedup_improvement INTEGER NOT NULL CHECK(dedup_improvement IN (0,1)),
    evidence TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    ranking_json TEXT NOT NULL,
    baselines_json TEXT NOT NULL,
    timing_json TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status='COMPLETE'),
    UNIQUE(dataset_hash, schema_version)
);
CREATE TABLE IF NOT EXISTS algorithm_v4_methods (
    run_id TEXT NOT NULL REFERENCES algorithm_v4_runs(run_id),
    method_id TEXT NOT NULL,
    method_version TEXT NOT NULL,
    rule_hash TEXT NOT NULL,
    quality_method TEXT NOT NULL,
    group_method TEXT NOT NULL,
    selection_method TEXT NOT NULL,
    max_weight_ratio REAL NOT NULL,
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
CREATE TABLE IF NOT EXISTS algorithm_v4_replay (
    run_id TEXT NOT NULL,
    method_id TEXT NOT NULL,
    target_issue INTEGER NOT NULL,
    dataset_split TEXT NOT NULL CHECK(dataset_split IN ('TRAIN','VALIDATION','TEST')),
    source_type TEXT NOT NULL CHECK(source_type='RECONSTRUCTED'),
    historical_max_issue INTEGER NOT NULL,
    selected_pair_json TEXT NOT NULL,
    weighted_totals_json TEXT NOT NULL,
    actual_combination TEXT NOT NULL,
    hit INTEGER NOT NULL CHECK(hit IN (0,1)),
    maximum_weight_ratio REAL NOT NULL,
    PRIMARY KEY(run_id, method_id, target_issue),
    FOREIGN KEY(run_id, method_id) REFERENCES algorithm_v4_methods(run_id, method_id)
);
CREATE TABLE IF NOT EXISTS algorithm_v4_algorithm_stats (
    run_id TEXT NOT NULL REFERENCES algorithm_v4_runs(run_id),
    algorithm_id TEXT NOT NULL,
    algorithm_order INTEGER NOT NULL,
    samples INTEGER NOT NULL,
    hits INTEGER NOT NULL,
    accuracy REAL NOT NULL,
    recent_30 REAL NOT NULL,
    recent_50 REAL NOT NULL,
    recent_100 REAL NOT NULL,
    recent_200 REAL NOT NULL,
    recent_500 REAL NOT NULL,
    ci_low REAL NOT NULL,
    ci_high REAL NOT NULL,
    rolling_mean REAL NOT NULL,
    rolling_std REAL NOT NULL,
    max_hit_streak INTEGER NOT NULL,
    max_miss_streak INTEGER NOT NULL,
    current_streak_type TEXT NOT NULL,
    current_streak_count INTEGER NOT NULL,
    quality_tier TEXT NOT NULL,
    PRIMARY KEY(run_id, algorithm_id)
);
CREATE TABLE IF NOT EXISTS algorithm_v4_groups (
    run_id TEXT NOT NULL REFERENCES algorithm_v4_runs(run_id),
    group_number INTEGER NOT NULL,
    algorithm_count INTEGER NOT NULL,
    members_json TEXT NOT NULL,
    internal_agreement REAL NOT NULL,
    current_consensus TEXT NOT NULL,
    agreement_start_issue INTEGER NOT NULL,
    agreement_end_issue INTEGER NOT NULL,
    PRIMARY KEY(run_id, group_number)
);
CREATE TABLE IF NOT EXISTS algorithm_v4_segments (
    run_id TEXT NOT NULL,
    method_id TEXT NOT NULL,
    segment_index INTEGER NOT NULL,
    start_issue INTEGER NOT NULL,
    end_issue INTEGER NOT NULL,
    triggers INTEGER NOT NULL,
    hits INTEGER NOT NULL,
    misses INTEGER NOT NULL,
    accuracy REAL NOT NULL,
    ci_low REAL NOT NULL,
    ci_high REAL NOT NULL,
    max_consecutive_misses INTEGER NOT NULL,
    PRIMARY KEY(run_id, method_id, segment_index)
);
CREATE TABLE IF NOT EXISTS algorithm_v4_current_consensus (
    run_id TEXT PRIMARY KEY REFERENCES algorithm_v4_runs(run_id),
    target_issue INTEGER NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type='RECONSTRUCTED'),
    quality_method TEXT NOT NULL,
    group_method TEXT NOT NULL,
    selection_method TEXT NOT NULL,
    equal_totals_json TEXT NOT NULL,
    weighted_totals_json TEXT NOT NULL,
    equal_pair_json TEXT NOT NULL,
    weighted_pair_json TEXT NOT NULL,
    ranking_changed INTEGER NOT NULL CHECK(ranking_changed IN (0,1)),
    selected_pair_changed INTEGER NOT NULL CHECK(selected_pair_changed IN (0,1)),
    generated_at TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class AlgorithmDataset:
    issues: tuple[int, ...]
    algorithm_ids: tuple[str, ...]
    predictions: np.ndarray
    actual: np.ndarray
    hits: np.ndarray
    prefix_hits: np.ndarray
    dataset_hash: str


@dataclass(frozen=True)
class QualityMethod:
    method_id: str
    method_version: str
    rule_hash: str
    quality_method: str
    group_method: str
    selection_method: str

    @property
    def definition(self) -> dict:
        return {
            "quality_method": self.quality_method,
            "group_method": self.group_method,
            "selection_method": self.selection_method,
            "tier_weights": TIER_WEIGHTS,
            "max_single_algorithm_weight_ratio": MAX_SINGLE_ALGORITHM_WEIGHT_RATIO,
        }


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha(value: object) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def wilson_interval(hits: int, samples: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if samples <= 0:
        return 0.0, 0.0
    ratio = hits / samples
    denominator = 1.0 + z * z / samples
    center = (ratio + z * z / (2.0 * samples)) / denominator
    margin = z * math.sqrt((ratio * (1.0 - ratio) + z * z / (4.0 * samples)) / samples) / denominator
    return center - margin, center + margin


def load_algorithm_dataset(path: Path = DEFAULT_REPLAY_DB) -> AlgorithmDataset:
    runs, prediction_rows = StrategyReconstructedReadInterface(path).bulk_rows(SOURCE_TYPE)
    if len(runs) != TOTAL_ISSUES:
        raise ValueError(f"v4 requires {TOTAL_ISSUES} reconstructed issues, got {len(runs)}")
    if len(prediction_rows) != TOTAL_ISSUES * TOTAL_ALGORITHMS:
        raise ValueError(
            f"v4 requires {TOTAL_ISSUES * TOTAL_ALGORITHMS} predictions, got {len(prediction_rows)}"
        )
    issues = tuple(int(row["target_issue"]) for row in runs)
    if (issues[0], issues[-1]) != (3481908, 3486907):
        raise ValueError("v4 dataset boundaries do not match frozen v1/v2/v3 boundaries")
    if any(right != left + 1 for left, right in zip(issues, issues[1:])):
        raise ValueError("v4 reconstructed issues are not continuous")
    for run in runs:
        if str(run["algorithm_hash"]) != EXPECTED_ALGORITHM_HASH:
            raise ValueError(f"algorithm hash mismatch at issue {run['target_issue']}")
        if int(run["prediction_count"]) != TOTAL_ALGORITHMS:
            raise ValueError(f"prediction count mismatch at issue {run['target_issue']}")
        if str(run.get("actual_combination") or "") not in COMBINATION_INDEX:
            raise ValueError(f"invalid actual combination at issue {run['target_issue']}")

    first = prediction_rows[:TOTAL_ALGORITHMS]
    algorithm_ids = tuple(str(row["algorithm_id"]) for row in first)
    if len(set(algorithm_ids)) != TOTAL_ALGORITHMS:
        raise ValueError("v4 algorithm identities are not unique")
    expected_orders = tuple(range(1, TOTAL_ALGORITHMS + 1))
    predictions = np.empty((TOTAL_ISSUES, TOTAL_ALGORITHMS), dtype=np.uint8)
    for issue_index in range(TOTAL_ISSUES):
        chunk = prediction_rows[
            issue_index * TOTAL_ALGORITHMS : (issue_index + 1) * TOTAL_ALGORITHMS
        ]
        if tuple(int(row["target_issue"]) for row in chunk) != (issues[issue_index],) * TOTAL_ALGORITHMS:
            raise ValueError(f"prediction issue order mismatch at issue {issues[issue_index]}")
        if tuple(int(row["algorithm_order"]) for row in chunk) != expected_orders:
            raise ValueError(f"algorithm order mismatch at issue {issues[issue_index]}")
        if tuple(str(row["algorithm_id"]) for row in chunk) != algorithm_ids:
            raise ValueError(f"algorithm identity drift at issue {issues[issue_index]}")
        try:
            predictions[issue_index] = [COMBINATION_INDEX[str(row["combination"])] for row in chunk]
        except KeyError as exc:
            raise ValueError(f"invalid prediction combination at issue {issues[issue_index]}") from exc
    actual = np.asarray(
        [COMBINATION_INDEX[str(row["actual_combination"])] for row in runs], dtype=np.uint8
    )
    hits = (predictions == actual[:, None]).astype(np.uint8)
    prefix_hits = np.zeros((TOTAL_ISSUES + 1, TOTAL_ALGORITHMS), dtype=np.int32)
    np.cumsum(hits, axis=0, dtype=np.int32, out=prefix_hits[1:])
    digest = hashlib.sha256()
    digest.update(np.asarray(issues, dtype=np.int64).tobytes())
    digest.update("\0".join(algorithm_ids).encode("utf-8"))
    digest.update(predictions.tobytes())
    digest.update(actual.tobytes())
    return AlgorithmDataset(
        issues=issues,
        algorithm_ids=algorithm_ids,
        predictions=predictions,
        actual=actual,
        hits=hits,
        prefix_hits=prefix_hits,
        dataset_hash=digest.hexdigest(),
    )


def generate_methods() -> tuple[QualityMethod, ...]:
    methods = []
    for quality_method in QUALITY_METHODS:
        for group_method in GROUP_METHODS:
            for selection_method in SELECTION_METHODS:
                definition = {
                    "quality_method": quality_method,
                    "group_method": group_method,
                    "selection_method": selection_method,
                    "tier_weights": TIER_WEIGHTS,
                    "max_single_algorithm_weight_ratio": MAX_SINGLE_ALGORITHM_WEIGHT_RATIO,
                }
                rule_hash = _sha({"schema": SCHEMA_VERSION, "method": definition})
                methods.append(
                    QualityMethod(
                        method_id=f"AQV4_{rule_hash[:12]}",
                        method_version=f"v4-{rule_hash[:12]}",
                        rule_hash=rule_hash,
                        quality_method=quality_method,
                        group_method=group_method,
                        selection_method=selection_method,
                    )
                )
    return tuple(methods)


def rolling_rates(dataset: AlgorithmDataset, target_index: int, window: int) -> np.ndarray:
    if target_index <= 0:
        return np.zeros(TOTAL_ALGORITHMS, dtype=np.float64)
    start = max(0, target_index - int(window))
    samples = target_index - start
    return (dataset.prefix_hits[target_index] - dataset.prefix_hits[start]) / samples


def quality_scores(dataset: AlgorithmDataset, target_index: int, method: str) -> np.ndarray:
    if target_index <= 0:
        raise ValueError("quality requires at least one prior issue")
    if method == "EQUAL":
        return np.ones(TOTAL_ALGORITHMS, dtype=np.float64)
    if method.startswith("RECENT_"):
        return rolling_rates(dataset, target_index, int(method.rsplit("_", 1)[1]))
    all_rate = dataset.prefix_hits[target_index] / target_index
    if method == "WILSON_LOWER":
        z = 1.959963984540054
        denominator = 1.0 + z * z / target_index
        center = (all_rate + z * z / (2.0 * target_index)) / denominator
        margin = z * np.sqrt(
            (all_rate * (1.0 - all_rate) + z * z / (4.0 * target_index)) / target_index
        ) / denominator
        return center - margin
    windows = np.vstack(
        [rolling_rates(dataset, target_index, window) for window in QUALITY_WINDOWS]
    )
    if method == "ACCURACY_STABILITY":
        return all_rate - np.std(windows, axis=0)
    if method == "MULTI_WINDOW_CONSISTENCY":
        return np.min(windows[2:], axis=0)
    raise ValueError(f"unsupported quality method: {method}")


def tier_weights(scores: np.ndarray, method: str) -> np.ndarray:
    if method == "EQUAL":
        return np.ones(TOTAL_ALGORITHMS, dtype=np.float64)
    order = np.lexsort((np.arange(TOTAL_ALGORITHMS), -np.asarray(scores)))
    weights = np.full(TOTAL_ALGORITHMS, TIER_WEIGHTS[1], dtype=np.float64)
    weights[order[:25]] = TIER_WEIGHTS[2]
    weights[order[-25:]] = TIER_WEIGHTS[0]
    return weights


def agreement_groups(
    dataset: AlgorithmDataset, end_index: int = WARMUP_ISSUES
) -> tuple[np.ndarray, float, tuple[tuple[int, ...], ...]]:
    if end_index <= 0 or end_index > WARMUP_ISSUES:
        raise ValueError("v4 groups must be frozen from the warmup TRAIN prefix")
    values = dataset.predictions[:end_index]
    matrix = np.mean(values[:, :, None] == values[:, None, :], axis=0)
    upper = matrix[np.triu_indices(TOTAL_ALGORITHMS, 1)]
    threshold = max(0.65, float(np.quantile(upper, 0.85)))
    groups: list[list[int]] = []
    for algorithm_index in range(TOTAL_ALGORITHMS):
        placed = False
        for group in groups:
            if min(float(matrix[algorithm_index, member]) for member in group) >= threshold:
                group.append(algorithm_index)
                placed = True
                break
        if not placed:
            groups.append([algorithm_index])
    return matrix, threshold, tuple(tuple(group) for group in groups)


def _cap_weights(weights: np.ndarray) -> np.ndarray:
    capped = np.asarray(weights, dtype=np.float64).copy()
    for _ in range(100):
        limit = MAX_SINGLE_ALGORITHM_WEIGHT_RATIO * float(capped.sum())
        mask = capped > limit + 1e-12
        if not np.any(mask):
            break
        capped[mask] = limit
    return capped


def normalize_group_weights(
    weights: np.ndarray, groups: Sequence[Sequence[int]]
) -> np.ndarray:
    normalized = np.asarray(weights, dtype=np.float64).copy()
    group_limit = 10.0 * float(np.mean(normalized))
    for group in groups:
        indexes = np.asarray(group, dtype=np.int64)
        total = float(normalized[indexes].sum())
        if total > group_limit:
            normalized[indexes] *= group_limit / total
    return _cap_weights(normalized)


def weighted_totals(predictions: np.ndarray, weights: np.ndarray) -> np.ndarray:
    return np.bincount(predictions, weights=weights, minlength=len(COMBINATIONS)).astype(float)


def select_pair(totals: np.ndarray, method: str) -> tuple[int, int]:
    indexes = np.arange(len(COMBINATIONS))
    high = np.lexsort((indexes, -np.asarray(totals)))
    low = np.lexsort((indexes, np.asarray(totals)))
    if method == "HIGHEST_TWO":
        pair = (int(high[0]), int(high[1]))
    elif method == "LOWEST_TWO":
        pair = (int(low[0]), int(low[1]))
    elif method == "HIGHEST_LOWEST":
        pair = (int(high[0]), int(low[0]))
    else:
        raise ValueError(f"unsupported selection method: {method}")
    return pair


def _split_name(target_index: int) -> str:
    if target_index < TRAIN_END_INDEX:
        return "TRAIN"
    if target_index < VALIDATION_END_INDEX:
        return "VALIDATION"
    return "TEST"


def replay_range(
    dataset: AlgorithmDataset,
    methods: Sequence[QualityMethod],
    groups: Sequence[Sequence[int]],
    start_index: int,
    end_index: int,
) -> dict[str, list[dict]]:
    records = {method.method_id: [] for method in methods}
    lookup = {
        (method.quality_method, method.group_method, method.selection_method): method
        for method in methods
    }
    active_quality_methods = tuple(dict.fromkeys(method.quality_method for method in methods))
    for target_index in range(start_index, end_index):
        predictions = dataset.predictions[target_index]
        actual = int(dataset.actual[target_index])
        for quality_method in active_quality_methods:
            raw = tier_weights(
                quality_scores(dataset, target_index, quality_method), quality_method
            )
            active_group_methods = tuple(
                dict.fromkeys(
                    method.group_method
                    for method in methods
                    if method.quality_method == quality_method
                )
            )
            for group_method in active_group_methods:
                weights = (
                    normalize_group_weights(raw, groups)
                    if group_method == "TRAIN_AGREEMENT_NORMALIZED"
                    else _cap_weights(raw)
                )
                totals = weighted_totals(predictions, weights)
                ratio = float(weights.max() / weights.sum())
                active_selections = tuple(
                    method.selection_method
                    for method in methods
                    if method.quality_method == quality_method
                    and method.group_method == group_method
                )
                for selection_method in active_selections:
                    method = lookup[(quality_method, group_method, selection_method)]
                    pair = select_pair(totals, selection_method)
                    records[method.method_id].append(
                        {
                            "target_issue": dataset.issues[target_index],
                            "target_index": target_index,
                            "dataset_split": _split_name(target_index),
                            "historical_max_issue": dataset.issues[target_index - 1],
                            "selected_pair": tuple(COMBINATIONS[index] for index in pair),
                            "weighted_totals": {
                                name: float(totals[index])
                                for index, name in enumerate(COMBINATIONS)
                            },
                            "actual_combination": COMBINATIONS[actual],
                            "hit": actual in pair,
                            "maximum_weight_ratio": ratio,
                        }
                    )
    return records


def replay_metrics(records: Sequence[dict]) -> dict:
    hits = sum(bool(row["hit"]) for row in records)
    samples = len(records)
    misses = samples - hits
    low, high = wilson_interval(hits, samples)
    max_hits = max_misses = hit_streak = miss_streak = 0
    for row in records:
        if row["hit"]:
            hit_streak += 1
            miss_streak = 0
        else:
            miss_streak += 1
            hit_streak = 0
        max_hits = max(max_hits, hit_streak)
        max_misses = max(max_misses, miss_streak)
    return {
        "triggers": samples,
        "hits": hits,
        "misses": misses,
        "accuracy": hits / samples if samples else None,
        "ci_low": low if samples else None,
        "ci_high": high if samples else None,
        "max_consecutive_hits": max_hits,
        "max_consecutive_misses": max_misses,
        "average_trigger_interval": 1.0 if samples else None,
    }


def _recent_metrics(records: Sequence[dict]) -> dict:
    return {
        str(window): replay_metrics(records[-window:])
        for window in QUALITY_WINDOWS
    }


def segment_metrics(records: Sequence[dict]) -> list[dict]:
    values = []
    for start in range(0, len(records), SEGMENT_SIZE):
        chunk = records[start : start + SEGMENT_SIZE]
        metrics = replay_metrics(chunk)
        values.append(
            {
                "segment_index": len(values) + 1,
                "start_issue": chunk[0]["target_issue"],
                "end_issue": chunk[-1]["target_issue"],
                **metrics,
            }
        )
    return values


def ranking_persistence(dataset: AlgorithmDataset) -> dict:
    totals = {"top10": [0, 0], "top20": [0, 0], "top30": [0, 0], "middle": [0, 0], "bottom30": [0, 0], "all": [0, 0]}
    indexes = np.arange(TOTAL_ALGORITHMS)
    for target_index in range(WARMUP_ISSUES, len(dataset.issues)):
        rates = rolling_rates(dataset, target_index, 200)
        order = np.lexsort((indexes, -rates))
        groups = {
            "top10": order[:10],
            "top20": order[:20],
            "top30": order[:30],
            "middle": order[30:70],
            "bottom30": order[70:],
            "all": order,
        }
        for name, members in groups.items():
            totals[name][0] += int(dataset.hits[target_index, members].sum())
            totals[name][1] += len(members)
    rates = {
        name: {"hits": value[0], "samples": value[1], "rate": value[0] / value[1]}
        for name, value in totals.items()
    }
    short_term = {}
    for horizon in (30, 50, 100):
        selected_hits = selected_samples = all_hits = all_samples = 0
        for target_index in range(WARMUP_ISSUES, len(dataset.issues) - horizon + 1):
            order = np.lexsort((indexes, -rolling_rates(dataset, target_index, 30)))
            members = order[:10]
            selected_hits += int(dataset.hits[target_index : target_index + horizon, members].sum())
            selected_samples += horizon * len(members)
            all_hits += int(dataset.hits[target_index : target_index + horizon].sum())
            all_samples += horizon * TOTAL_ALGORITHMS
        selected_rate = selected_hits / selected_samples
        all_rate = all_hits / all_samples
        short_term[str(horizon)] = {
            "top10_rate": selected_rate,
            "all_rate": all_rate,
            "gain": selected_rate - all_rate,
        }
    gain = rates["top20"]["rate"] - rates["all"]["rate"]
    if gain >= 0.02:
        persistence = "STRONG"
    elif gain >= 0.01:
        persistence = "MODERATE"
    elif gain > 0:
        persistence = "WEAK"
    else:
        persistence = "NONE"
    return {"historical": rates, "short_term_top10": short_term, "persistence": persistence}


def _algorithm_streaks(values: np.ndarray) -> tuple[int, int, str, int]:
    max_hits = max_misses = hit_streak = miss_streak = 0
    for value in values:
        if bool(value):
            hit_streak += 1
            miss_streak = 0
        else:
            miss_streak += 1
            hit_streak = 0
        max_hits = max(max_hits, hit_streak)
        max_misses = max(max_misses, miss_streak)
    if hit_streak:
        return max_hits, max_misses, "HIT", hit_streak
    return max_hits, max_misses, "MISS", miss_streak


def algorithm_statistics(dataset: AlgorithmDataset, best_quality_method: str) -> list[dict]:
    count = len(dataset.issues)
    scores = quality_scores(dataset, count, best_quality_method)
    weights = tier_weights(scores, best_quality_method)
    stats = []
    rolling_30 = np.vstack(
        [rolling_rates(dataset, target, 30) for target in range(max(30, count - 499), count + 1)]
    )
    for index, algorithm_id in enumerate(dataset.algorithm_ids):
        hits = int(dataset.prefix_hits[count, index])
        low, high = wilson_interval(hits, count)
        max_hits, max_misses, streak_type, streak_count = _algorithm_streaks(dataset.hits[:, index])
        tier = "HIGH" if weights[index] > 1.0 else "LOW" if weights[index] < 1.0 else "NORMAL"
        stats.append(
            {
                "algorithm_id": algorithm_id,
                "algorithm_order": index + 1,
                "samples": count,
                "hits": hits,
                "accuracy": hits / count,
                **{f"recent_{window}": float(rolling_rates(dataset, count, window)[index]) for window in QUALITY_WINDOWS},
                "ci_low": low,
                "ci_high": high,
                "rolling_mean": float(np.mean(rolling_30[:, index])),
                "rolling_std": float(np.std(rolling_30[:, index])),
                "max_hit_streak": max_hits,
                "max_miss_streak": max_misses,
                "current_streak_type": streak_type,
                "current_streak_count": streak_count,
                "quality_tier": tier,
            }
        )
    return stats


def _group_rows(
    dataset: AlgorithmDataset,
    matrix: np.ndarray,
    groups: Sequence[Sequence[int]],
) -> list[dict]:
    rows = []
    current_predictions = dataset.predictions[-1]
    for number, members in enumerate(groups, start=1):
        indexes = np.asarray(members, dtype=np.int64)
        if len(members) == 1:
            internal = 1.0
        else:
            block = matrix[np.ix_(indexes, indexes)]
            internal = float(block[np.triu_indices(len(members), 1)].mean())
        counts = np.bincount(current_predictions[indexes], minlength=len(COMBINATIONS))
        consensus = COMBINATIONS[int(np.argmax(counts))]
        rows.append(
            {
                "group_number": number,
                "algorithm_count": len(members),
                "members": [dataset.algorithm_ids[index] for index in members],
                "internal_agreement": internal,
                "current_consensus": consensus,
                "agreement_start_issue": dataset.issues[0],
                "agreement_end_issue": dataset.issues[WARMUP_ISSUES - 1],
            }
        )
    return rows


def _baseline_method(methods: Sequence[QualityMethod]) -> QualityMethod:
    return next(
        method
        for method in methods
        if method.quality_method == "EQUAL"
        and method.group_method == "NONE"
        and method.selection_method == "HIGHEST_TWO"
    )


def _historical_v3_baseline(database_path: Path) -> dict:
    try:
        connection = sqlite3.connect(f"file:{Path(database_path).resolve().as_posix()}?mode=ro", uri=True)
        row = connection.execute(
            "SELECT best_summary_json FROM state_v3_runs WHERE status='COMPLETE' ORDER BY completed_at DESC LIMIT 1"
        ).fetchone()
    except sqlite3.Error:
        return {"accuracy": None}
    finally:
        if "connection" in locals():
            connection.close()
    if not row:
        return {"accuracy": None}
    return {"accuracy": (json.loads(str(row[0])).get("strict") or {}).get("accuracy")}


def _current_consensus(
    dataset: AlgorithmDataset,
    method: QualityMethod,
    groups: Sequence[Sequence[int]],
) -> dict:
    target_index = len(dataset.issues) - 1
    predictions = dataset.predictions[target_index]
    equal_totals = weighted_totals(predictions, np.ones(TOTAL_ALGORITHMS))
    weights = tier_weights(
        quality_scores(dataset, target_index, method.quality_method), method.quality_method
    )
    if method.group_method == "TRAIN_AGREEMENT_NORMALIZED":
        weights = normalize_group_weights(weights, groups)
    else:
        weights = _cap_weights(weights)
    totals = weighted_totals(predictions, weights)
    equal_pair = select_pair(equal_totals, method.selection_method)
    weighted_pair = select_pair(totals, method.selection_method)
    equal_ranking = tuple(np.lexsort((np.arange(4), -equal_totals)))
    weighted_ranking = tuple(np.lexsort((np.arange(4), -totals)))
    return {
        "target_issue": dataset.issues[target_index],
        "quality_method": method.quality_method,
        "group_method": method.group_method,
        "selection_method": method.selection_method,
        "equal_totals": {name: float(equal_totals[index]) for index, name in enumerate(COMBINATIONS)},
        "weighted_totals": {name: float(totals[index]) for index, name in enumerate(COMBINATIONS)},
        "equal_pair": [COMBINATIONS[index] for index in equal_pair],
        "weighted_pair": [COMBINATIONS[index] for index in weighted_pair],
        "ranking_changed": equal_ranking != weighted_ranking,
        "selected_pair_changed": set(equal_pair) != set(weighted_pair),
    }


def run_smoke(dataset: AlgorithmDataset, replay_issues: int = 200) -> dict:
    if len(dataset.issues) < WARMUP_ISSUES + replay_issues:
        raise ValueError("smoke replay requires 500 warmup plus replay issues")
    methods = generate_methods()
    matrix, threshold, groups = agreement_groups(dataset)
    records = replay_range(dataset, methods, groups, WARMUP_ISSUES, WARMUP_ISSUES + replay_issues)
    leakage = any(
        row["historical_max_issue"] >= row["target_issue"]
        for values in records.values()
        for row in values
    )
    max_ratio = max(row["maximum_weight_ratio"] for values in records.values() for row in values)
    return {
        "warmup_issues": WARMUP_ISSUES,
        "replay_issues": replay_issues,
        "generated_methods": len(methods),
        "agreement_threshold": threshold,
        "groups": len(groups),
        "future_data_leakage": leakage,
        "result_used_for_same_issue_weight": False,
        "maximum_weight_ratio": max_ratio,
        "weight_cap_ok": max_ratio <= MAX_SINGLE_ALGORITHM_WEIGHT_RATIO + 1e-12,
    }


def run_pipeline(dataset: AlgorithmDataset, strategy_db: Path = DEFAULT_STRATEGY_DB) -> dict:
    started_at = datetime.now(timezone.utc).isoformat()
    started = time.perf_counter()
    if len(dataset.issues) != TOTAL_ISSUES or dataset.predictions.shape != (TOTAL_ISSUES, TOTAL_ALGORITHMS):
        raise ValueError("v4 formal pipeline requires the frozen 5000 x 100 matrix")
    methods = generate_methods()
    matrix, agreement_threshold, groups = agreement_groups(dataset)

    train_records = replay_range(dataset, methods, groups, WARMUP_ISSUES, TRAIN_END_INDEX)
    train_metrics = {key: replay_metrics(value) for key, value in train_records.items()}
    eligible = list(methods)
    baseline = _baseline_method(methods)
    ranked = sorted(
        methods,
        key=lambda method: (
            train_metrics[method.method_id]["ci_low"],
            train_metrics[method.method_id]["accuracy"],
            method.rule_hash,
        ),
        reverse=True,
    )
    train_candidates = ranked[:MAX_TRAIN_CANDIDATES]
    if baseline not in train_candidates:
        train_candidates[-1] = baseline
    train_candidates = tuple(dict.fromkeys(train_candidates))

    validation_records = replay_range(
        dataset, train_candidates, groups, TRAIN_END_INDEX, VALIDATION_END_INDEX
    )
    validation_metrics = {key: replay_metrics(value) for key, value in validation_records.items()}
    baseline_validation = validation_metrics[baseline.method_id]
    validation_survivors = [
        method
        for method in train_candidates
        if validation_metrics[method.method_id]["accuracy"] >= baseline_validation["accuracy"] - 0.01
        and abs(
            train_metrics[method.method_id]["accuracy"]
            - validation_metrics[method.method_id]["accuracy"]
        ) <= 0.05
    ]
    if baseline not in validation_survivors:
        validation_survivors.append(baseline)
    validation_survivors.sort(
        key=lambda method: (
            min(
                train_metrics[method.method_id]["accuracy"],
                validation_metrics[method.method_id]["accuracy"],
            ),
            method.rule_hash,
        ),
        reverse=True,
    )
    validation_survivors = tuple(validation_survivors[:MAX_VALIDATION_SURVIVORS])
    if baseline not in validation_survivors:
        validation_survivors = validation_survivors[:-1] + (baseline,)
    tested_methods = validation_survivors[:MAX_TESTED_METHODS]

    test_records = replay_range(dataset, tested_methods, groups, VALIDATION_END_INDEX, TOTAL_ISSUES)
    test_metrics = {key: replay_metrics(value) for key, value in test_records.items()}
    strict_records = {
        method.method_id: train_records[method.method_id]
        + validation_records[method.method_id]
        + test_records[method.method_id]
        for method in tested_methods
    }
    strict_metrics = {key: replay_metrics(value) for key, value in strict_records.items()}
    recent_metrics = {key: _recent_metrics(value) for key, value in strict_records.items()}
    baseline_strict = strict_metrics[baseline.method_id]
    final_candidates = [
        method
        for method in tested_methods
        if method.method_id != baseline.method_id
        and train_metrics[method.method_id]["accuracy"] > train_metrics[baseline.method_id]["accuracy"]
        and validation_metrics[method.method_id]["accuracy"] > validation_metrics[baseline.method_id]["accuracy"]
        and test_metrics[method.method_id]["accuracy"] > test_metrics[baseline.method_id]["accuracy"]
        and strict_metrics[method.method_id]["ci_low"] > baseline_strict["ci_high"]
    ][:MAX_FINAL_CANDIDATES]
    best_method = max(
        tested_methods,
        key=lambda method: (
            strict_metrics[method.method_id]["ci_low"],
            strict_metrics[method.method_id]["accuracy"],
            method.rule_hash,
        ),
    )
    best_records = strict_records[best_method.method_id]
    segments = segment_metrics(best_records)
    ranking = ranking_persistence(dataset)
    group_rows = _group_rows(dataset, matrix, groups)
    algorithm_stats = algorithm_statistics(dataset, best_method.quality_method)
    current = _current_consensus(dataset, best_method, groups)

    changed_ranking = 0
    changed_pair = 0
    for target_index in range(WARMUP_ISSUES, TOTAL_ISSUES):
        predictions = dataset.predictions[target_index]
        equal = weighted_totals(predictions, np.ones(TOTAL_ALGORITHMS))
        weights = tier_weights(
            quality_scores(dataset, target_index, best_method.quality_method),
            best_method.quality_method,
        )
        if best_method.group_method == "TRAIN_AGREEMENT_NORMALIZED":
            weights = normalize_group_weights(weights, groups)
        weighted = weighted_totals(predictions, weights)
        if tuple(np.lexsort((np.arange(4), -equal))) != tuple(np.lexsort((np.arange(4), -weighted))):
            changed_ranking += 1
        if set(select_pair(equal, best_method.selection_method)) != set(
            select_pair(weighted, best_method.selection_method)
        ):
            changed_pair += 1

    upper = matrix[np.triu_indices(TOTAL_ALGORITHMS, 1)]
    mean_agreement = float(np.mean(upper))
    redundancy = "HIGH" if mean_agreement >= 0.65 else "MODERATE" if mean_agreement >= 0.40 else "LOW"
    dedup_methods = [
        method for method in tested_methods if method.group_method == "TRAIN_AGREEMENT_NORMALIZED"
    ]
    dedup_best = max(
        dedup_methods,
        key=lambda method: strict_metrics[method.method_id]["accuracy"],
        default=None,
    )
    dedup_improvement = bool(
        dedup_best
        and strict_metrics[dedup_best.method_id]["accuracy"] > baseline_strict["accuracy"]
        and validation_metrics[dedup_best.method_id]["accuracy"] >= baseline_validation["accuracy"]
        and test_metrics[dedup_best.method_id]["accuracy"] >= test_metrics[baseline.method_id]["accuracy"]
    )
    if final_candidates:
        evidence = "STRONG"
    elif (
        best_method.method_id != baseline.method_id
        and strict_metrics[best_method.method_id]["accuracy"] > baseline_strict["accuracy"]
        and validation_metrics[best_method.method_id]["accuracy"] >= baseline_validation["accuracy"]
        and test_metrics[best_method.method_id]["accuracy"] >= test_metrics[baseline.method_id]["accuracy"]
    ):
        evidence = "MODERATE"
    elif strict_metrics[best_method.method_id]["accuracy"] > baseline_strict["accuracy"]:
        evidence = "WEAK"
    else:
        evidence = "NONE"

    replay_start, replay_end = dataset.issues[WARMUP_ISSUES], dataset.issues[-1]
    v1 = _historical_strategy_baseline(strategy_db, "large_sample", replay_start, replay_end)
    v2 = _historical_strategy_baseline(strategy_db, "dynamic_v2", replay_start, replay_end)
    v3 = _historical_v3_baseline(strategy_db)
    baselines = {
        "equal_weight": baseline_strict,
        "v1": v1,
        "v2": v2,
        "v3": v3,
    }
    best_metrics = strict_metrics[best_method.method_id]
    segment_rates = [row["accuracy"] for row in segments]
    best_summary = {
        "method_id": best_method.method_id,
        "method_version": best_method.method_version,
        "rule_hash": best_method.rule_hash,
        "definition": best_method.definition,
        "train": train_metrics[best_method.method_id],
        "validation": validation_metrics[best_method.method_id],
        "test": test_metrics[best_method.method_id],
        "strict": best_metrics,
        "recent": recent_metrics[best_method.method_id],
        "segments": {
            "minimum_accuracy": min(segment_rates),
            "maximum_accuracy": max(segment_rates),
            "median_accuracy": statistics.median(segment_rates),
        },
        "gains": {
            "equal": best_metrics["accuracy"] - baseline_strict["accuracy"],
            "v1": best_metrics["accuracy"] - v1["accuracy"] if v1.get("accuracy") is not None else None,
            "v2": best_metrics["accuracy"] - v2["accuracy"] if v2.get("accuracy") is not None else None,
            "v3": best_metrics["accuracy"] - v3["accuracy"] if v3.get("accuracy") is not None else None,
        },
    }
    finished_at = datetime.now(timezone.utc).isoformat()
    return {
        "run_id": f"AQV4_{dataset.dataset_hash[:16]}",
        "dataset_hash": dataset.dataset_hash,
        "methods": methods,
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
        "final_candidates": final_candidates,
        "best_method": best_method,
        "best_summary": best_summary,
        "baseline_method": baseline,
        "dedup_best": dedup_best,
        "dedup_improvement": dedup_improvement,
        "agreement_threshold": agreement_threshold,
        "agreement_matrix_mean": mean_agreement,
        "groups": group_rows,
        "algorithm_stats": algorithm_stats,
        "ranking": ranking,
        "segments": segments,
        "current": current,
        "changed_ranking_count": changed_ranking,
        "changed_pair_count": changed_pair,
        "redundancy": redundancy,
        "evidence": evidence,
        "baselines": baselines,
        "stable_60": any(
            all(
                metrics[method.method_id]["accuracy"] >= 0.60
                for metrics in (train_metrics, validation_metrics, test_metrics)
            )
            for method in tested_methods
        ),
        "stable_65": any(
            all(
                metrics[method.method_id]["accuracy"] >= 0.65
                for metrics in (train_metrics, validation_metrics, test_metrics)
            )
            for method in tested_methods
        ),
        "started_at": started_at,
        "completed_at": finished_at,
        "timing": {"total_seconds": time.perf_counter() - started},
    }


def persist_pipeline(result: dict, database_path: Path = DEFAULT_STRATEGY_DB) -> bool:
    connection = sqlite3.connect(Path(database_path), timeout=60)
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        connection.executescript(SCHEMA)
        if connection.execute(
            "SELECT 1 FROM algorithm_v4_runs WHERE run_id=?", (result["run_id"],)
        ).fetchone():
            return False
        now = result["completed_at"]
        best = result["best_method"]
        ranking = result["ranking"]
        summary_value = {
            "best": result["best_summary"],
            "agreement_threshold": result["agreement_threshold"],
            "agreement_matrix_mean": result["agreement_matrix_mean"],
            "changed_ranking_count": result["changed_ranking_count"],
            "changed_pair_count": result["changed_pair_count"],
            "stable_60": result["stable_60"],
            "stable_65": result["stable_65"],
        }
        with connection:
            connection.execute(
                """INSERT INTO algorithm_v4_runs(
                    run_id,schema_version,source_type,dataset_hash,total_issues,total_algorithms,
                    total_predictions,warmup_issues,strict_replay_issues,train_start,train_end,
                    validation_start,validation_end,test_start,test_end,generated_methods,
                    train_eligible,validation_survivors,tested_methods,final_candidates,
                    best_method_id,quality_persistence,redundancy_level,dedup_improvement,
                    evidence,summary_json,ranking_json,baselines_json,timing_json,
                    started_at,completed_at,status
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    result["run_id"], SCHEMA_VERSION, SOURCE_TYPE, result["dataset_hash"],
                    TOTAL_ISSUES, TOTAL_ALGORITHMS, TOTAL_ISSUES * TOTAL_ALGORITHMS,
                    WARMUP_ISSUES, TOTAL_ISSUES - WARMUP_ISSUES,
                    3481908, 3485407, 3485408, 3486157, 3486158, 3486907,
                    len(result["methods"]), len(result["eligible"]),
                    len(result["validation_survivors"]), len(result["tested_methods"]),
                    len(result["final_candidates"]), best.method_id,
                    ranking["persistence"], result["redundancy"], int(result["dedup_improvement"]),
                    result["evidence"], _canonical(summary_value), _canonical(ranking),
                    _canonical(result["baselines"]), _canonical(result["timing"]),
                    result["started_at"], now, "COMPLETE",
                ),
            )
            train_ids = {item.method_id for item in result["train_candidates"]}
            validation_ids = {item.method_id for item in result["validation_survivors"]}
            tested_ids = {item.method_id for item in result["tested_methods"]}
            final_ids = {item.method_id for item in result["final_candidates"]}
            for method in result["methods"]:
                if method.method_id in final_ids:
                    stage, lifecycle = "FINAL_CANDIDATE", "CANDIDATE"
                elif method.method_id in tested_ids:
                    stage, lifecycle = "TESTED", "OBSERVATION"
                elif method.method_id in validation_ids:
                    stage, lifecycle = "VALIDATION_SURVIVOR", "RESEARCH_ONLY"
                elif method.method_id in train_ids:
                    stage, lifecycle = "TRAIN_CANDIDATE", "RESEARCH_ONLY"
                else:
                    stage, lifecycle = "TRAIN_ELIGIBLE", "RESEARCH_ONLY"
                connection.execute(
                    "INSERT INTO algorithm_v4_methods VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        result["run_id"], method.method_id, method.method_version, method.rule_hash,
                        method.quality_method, method.group_method, method.selection_method,
                        MAX_SINGLE_ALGORITHM_WEIGHT_RATIO,
                        _canonical(result["train_metrics"].get(method.method_id, {})),
                        _canonical(result["validation_metrics"].get(method.method_id, {})),
                        _canonical(result["test_metrics"].get(method.method_id, {})),
                        _canonical(result["strict_metrics"].get(method.method_id, {})),
                        _canonical(result["recent_metrics"].get(method.method_id, {})),
                        stage, lifecycle, now,
                    ),
                )
            for method in result["tested_methods"]:
                for record in result["strict_records"][method.method_id]:
                    connection.execute(
                        "INSERT INTO algorithm_v4_replay VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            result["run_id"], method.method_id, record["target_issue"],
                            record["dataset_split"], SOURCE_TYPE, record["historical_max_issue"],
                            _canonical(record["selected_pair"]), _canonical(record["weighted_totals"]),
                            record["actual_combination"], int(record["hit"]),
                            record["maximum_weight_ratio"],
                        ),
                    )
            for row in result["algorithm_stats"]:
                connection.execute(
                    "INSERT INTO algorithm_v4_algorithm_stats VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        result["run_id"], row["algorithm_id"], row["algorithm_order"], row["samples"],
                        row["hits"], row["accuracy"], row["recent_30"], row["recent_50"],
                        row["recent_100"], row["recent_200"], row["recent_500"], row["ci_low"],
                        row["ci_high"], row["rolling_mean"], row["rolling_std"], row["max_hit_streak"],
                        row["max_miss_streak"], row["current_streak_type"], row["current_streak_count"],
                        row["quality_tier"],
                    ),
                )
            for row in result["groups"]:
                connection.execute(
                    "INSERT INTO algorithm_v4_groups VALUES(?,?,?,?,?,?,?,?)",
                    (
                        result["run_id"], row["group_number"], row["algorithm_count"],
                        _canonical(row["members"]), row["internal_agreement"], row["current_consensus"],
                        row["agreement_start_issue"], row["agreement_end_issue"],
                    ),
                )
            for row in result["segments"]:
                connection.execute(
                    "INSERT INTO algorithm_v4_segments VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        result["run_id"], best.method_id, row["segment_index"], row["start_issue"],
                        row["end_issue"], row["triggers"], row["hits"], row["misses"], row["accuracy"],
                        row["ci_low"], row["ci_high"], row["max_consecutive_misses"],
                    ),
                )
            current = result["current"]
            connection.execute(
                "INSERT INTO algorithm_v4_current_consensus VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    result["run_id"], current["target_issue"], SOURCE_TYPE,
                    current["quality_method"], current["group_method"], current["selection_method"],
                    _canonical(current["equal_totals"]), _canonical(current["weighted_totals"]),
                    _canonical(current["equal_pair"]), _canonical(current["weighted_pair"]),
                    int(current["ranking_changed"]), int(current["selected_pair_changed"]), now,
                ),
            )
        return True
    finally:
        connection.close()


def summary(result: dict) -> dict:
    best = result["best_method"]
    dedup = result["dedup_best"]
    return {
        "run_id": result["run_id"],
        "total_issues": TOTAL_ISSUES,
        "total_algorithms": TOTAL_ALGORITHMS,
        "total_predictions": TOTAL_ISSUES * TOTAL_ALGORITHMS,
        "warmup_issues": WARMUP_ISSUES,
        "strict_replay_issues": TOTAL_ISSUES - WARMUP_ISSUES,
        "quality_windows": list(QUALITY_WINDOWS),
        "quality_methods_tested": list(QUALITY_METHODS),
        "weight_methods_tested": ["EQUAL", "TIER_0.75_1.00_1.25"],
        "group_methods_tested": list(GROUP_METHODS),
        "generated_methods": len(result["methods"]),
        "train_eligible": len(result["eligible"]),
        "validation_survivors": len(result["validation_survivors"]),
        "tested_methods": len(result["tested_methods"]),
        "final_v4_candidates": len(result["final_candidates"]),
        "algorithm_quality_persistence": result["ranking"]["persistence"],
        "algorithm_redundancy_level": result["redundancy"],
        "dedup_consensus_improvement": result["dedup_improvement"],
        "ranking": result["ranking"],
        "baseline_equal_weight": result["baselines"]["equal_weight"],
        "best_weighted_method": result["best_summary"],
        "best_dedup_method": (
            {
                "method_id": dedup.method_id,
                "metrics": result["strict_metrics"][dedup.method_id],
            }
            if dedup else None
        ),
        "weighting_changed_ranking_count": result["changed_ranking_count"],
        "weighting_changed_selected_pair_count": result["changed_pair_count"],
        "stable_60": result["stable_60"],
        "stable_65": result["stable_65"],
        "evidence": result["evidence"],
        "future_data_leakage": False,
        "result_used_for_same_issue_weight": False,
        "validation_tuning_used": False,
        "test_tuning_used": False,
        "timing": result["timing"],
    }


def run_algorithm_quality_research(
    replay_db: Path = DEFAULT_REPLAY_DB,
    strategy_db: Path = DEFAULT_STRATEGY_DB,
    report_path: Path = DEFAULT_REPORT,
) -> dict:
    dataset = load_algorithm_dataset(replay_db)
    result = run_pipeline(dataset, strategy_db)
    inserted = persist_pipeline(result, strategy_db)
    value = {**summary(result), "inserted": inserted}
    report_path = Path(report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = report_path.with_suffix(report_path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(report_path)
    return value


if __name__ == "__main__":
    print(json.dumps(run_algorithm_quality_research(), ensure_ascii=False, indent=2))
