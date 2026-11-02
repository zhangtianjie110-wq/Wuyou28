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
from typing import Iterable, Sequence

from .large_sample_v1 import (
    COMBINATIONS,
    DEFAULT_REPLAY_DB,
    DEFAULT_STRATEGY_DB,
    EXPECTED_ALGORITHM_HASH,
    SOURCE_TYPE,
    _metrics,
    _wilson_lower,
    load_reconstructed_dataset,
)


RESEARCH_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPORT = RESEARCH_ROOT / "data" / "reports" / "dynamic_pair_v2_latest.json"
SCHEMA_VERSION = "strategy-dynamic-pair-v2"
LIFECYCLE = "CANDIDATE"

RANK_ORDER = COMBINATIONS
DYNAMIC_MODES = {
    "R1_R2": (0, 1),
    "R3_R4": (2, 3),
    "R1_R3": (0, 2),
    "R1_R4": (0, 3),
    "R2_R3": (1, 2),
    "R2_R4": (1, 3),
}
TIE_RULES = ("SKIP_AFFECTED_TIE", "FIXED_COMBINATION_ORDER")
PAIR_OPTIONS = tuple(
    (left, right)
    for index, left in enumerate(COMBINATIONS)
    for right in COMBINATIONS[index + 1 :]
)
PAIR_KEYS = tuple("+".join(pair) for pair in PAIR_OPTIONS)

MAX_GENERATED_RULES = 1000
MAX_TRAIN_CANDIDATES = 100
MAX_VALIDATION_SURVIVORS = 30
MAX_TEST_STRATEGIES = 20
MAX_FINAL_CANDIDATES = 5
MIN_TRAIN_TRIGGERS = 100
WALK_FORWARD_TRAIN = 200
WALK_FORWARD_VALIDATE = 50
WALK_FORWARD_STEP = 50


SCHEMA = """
CREATE TABLE IF NOT EXISTS dynamic_v2_runs (
    run_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type='RECONSTRUCTED'),
    dataset_hash TEXT NOT NULL,
    total_issues INTEGER NOT NULL,
    train_issues INTEGER NOT NULL,
    train_start INTEGER NOT NULL,
    train_end INTEGER NOT NULL,
    validation_issues INTEGER NOT NULL,
    validation_start INTEGER NOT NULL,
    validation_end INTEGER NOT NULL,
    test_issues INTEGER NOT NULL,
    test_start INTEGER NOT NULL,
    test_end INTEGER NOT NULL,
    dynamic_modes_tested INTEGER NOT NULL,
    generated_rules INTEGER NOT NULL,
    train_eligible INTEGER NOT NULL,
    validation_survivors INTEGER NOT NULL,
    walk_forward_survivors INTEGER NOT NULL,
    tested_strategies INTEGER NOT NULL,
    final_candidates INTEGER NOT NULL,
    best_rates_json TEXT NOT NULL,
    comparison_json TEXT NOT NULL,
    timing_json TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status='COMPLETE'),
    UNIQUE(dataset_hash, schema_version)
);
CREATE TABLE IF NOT EXISTS dynamic_v2_rules (
    run_id TEXT NOT NULL REFERENCES dynamic_v2_runs(run_id),
    strategy_id TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    rule_hash TEXT NOT NULL,
    dynamic_mode TEXT NOT NULL,
    tie_rule TEXT NOT NULL,
    filter_json TEXT NOT NULL,
    condition_count INTEGER NOT NULL CHECK(condition_count <= 3),
    train_metrics_json TEXT NOT NULL,
    stage_status TEXT NOT NULL,
    PRIMARY KEY(run_id, strategy_id),
    UNIQUE(run_id, rule_hash)
);
CREATE TABLE IF NOT EXISTS dynamic_v2_candidates (
    run_id TEXT NOT NULL REFERENCES dynamic_v2_runs(run_id),
    strategy_id TEXT NOT NULL,
    strategy_name TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    rule_hash TEXT NOT NULL,
    dynamic_mode TEXT NOT NULL,
    tie_rule TEXT NOT NULL,
    filter_json TEXT NOT NULL,
    condition_count INTEGER NOT NULL CHECK(condition_count <= 3),
    lifecycle TEXT NOT NULL CHECK(lifecycle='CANDIDATE'),
    train_metrics_json TEXT NOT NULL,
    validation_metrics_json TEXT NOT NULL,
    test_metrics_json TEXT NOT NULL,
    walk_forward_json TEXT NOT NULL,
    full_metrics_json TEXT NOT NULL,
    dynamic_collapse_warning TEXT,
    sample_warning TEXT,
    overfit_warning TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id, strategy_id),
    UNIQUE(run_id, rule_hash)
);
CREATE TABLE IF NOT EXISTS dynamic_v2_triggers (
    run_id TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    target_issue INTEGER NOT NULL,
    dataset_split TEXT NOT NULL CHECK(dataset_split IN ('TRAIN','VALIDATION','TEST')),
    source_type TEXT NOT NULL CHECK(source_type='RECONSTRUCTED'),
    big_odd_count INTEGER NOT NULL,
    big_even_count INTEGER NOT NULL,
    small_odd_count INTEGER NOT NULL,
    small_even_count INTEGER NOT NULL,
    r1 TEXT NOT NULL,
    r2 TEXT NOT NULL,
    r3 TEXT NOT NULL,
    r4 TEXT NOT NULL,
    dynamic_mode TEXT NOT NULL,
    tie_rule TEXT NOT NULL,
    selected_pair_json TEXT NOT NULL,
    filter_json TEXT NOT NULL,
    actual_combination TEXT NOT NULL,
    hit INTEGER NOT NULL CHECK(hit IN (0,1)),
    PRIMARY KEY(run_id, strategy_id, target_issue),
    FOREIGN KEY(run_id, strategy_id)
        REFERENCES dynamic_v2_candidates(run_id, strategy_id)
);
CREATE TABLE IF NOT EXISTS dynamic_v2_walk_forward (
    run_id TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    window_index INTEGER NOT NULL,
    train_start INTEGER NOT NULL,
    train_end INTEGER NOT NULL,
    validation_start INTEGER NOT NULL,
    validation_end INTEGER NOT NULL,
    triggers INTEGER NOT NULL,
    hits INTEGER NOT NULL,
    misses INTEGER NOT NULL,
    accuracy REAL,
    PRIMARY KEY(run_id, strategy_id, window_index),
    FOREIGN KEY(run_id, strategy_id)
        REFERENCES dynamic_v2_candidates(run_id, strategy_id)
);
CREATE TABLE IF NOT EXISTS dynamic_v2_baselines (
    run_id TEXT PRIMARY KEY REFERENCES dynamic_v2_runs(run_id),
    theoretical_random_pair_rate REAL NOT NULL,
    fixed_pairs_json TEXT NOT NULL,
    v1_comparison_json TEXT NOT NULL,
    a_plus_json TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type='RECONSTRUCTED')
);
"""


@dataclass(frozen=True)
class DynamicRule:
    strategy_id: str
    strategy_version: str
    rule_hash: str
    dynamic_mode: str
    tie_rule: str
    filters: tuple[dict, ...]

    @property
    def condition_count(self) -> int:
        return len(self.filters)

    @property
    def definition(self) -> dict:
        return {
            "dynamic_mode": self.dynamic_mode,
            "tie_rule": self.tie_rule,
            "filters": list(self.filters),
        }


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha(value: object) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def enrich_dynamic_features(row: dict) -> dict:
    result = dict(row)
    ordered = list(row["low_order"])
    ranked_counts = [int(row["counts"][name]) for name in ordered]
    minimum = ranked_counts[0]
    maximum = ranked_counts[-1]
    result.update(
        {
            "r1_count": ranked_counts[0],
            "r4_count": ranked_counts[3],
            "r1_r2_gap": ranked_counts[1] - ranked_counts[0],
            "r2_r3_gap": ranked_counts[2] - ranked_counts[1],
            "r3_r4_gap": ranked_counts[3] - ranked_counts[2],
            "spread": ranked_counts[3] - ranked_counts[0],
            "has_tie": len(set(ranked_counts)) < 4,
            "lowest_tie_count": sum(value == minimum for value in ranked_counts),
            "highest_tie_count": sum(value == maximum for value in ranked_counts),
        }
    )
    return result


def _tie_affects_selection(row: dict, selected_indexes: tuple[int, int]) -> bool:
    ranked = list(row["low_order"])
    counts = [int(row["counts"][name]) for name in ranked]
    selected = set(selected_indexes)
    for value in set(counts):
        tied = {index for index, count in enumerate(counts) if count == value}
        if tied & selected and tied - selected:
            return True
    return False


def select_dynamic_pair(
    counts: dict[str, int], dynamic_mode: str, tie_rule: str
) -> tuple[tuple[str, str] | None, tuple[str, str, str, str]]:
    """Select using only current VIP100 counts; no result argument exists."""

    if dynamic_mode not in DYNAMIC_MODES or tie_rule not in TIE_RULES:
        raise ValueError("unsupported dynamic mode or tie rule")
    ranked = tuple(
        sorted(COMBINATIONS, key=lambda name: (int(counts[name]), RANK_ORDER.index(name)))
    )
    indexes = DYNAMIC_MODES[dynamic_mode]
    proxy = {"low_order": ranked, "counts": counts}
    if tie_rule == "SKIP_AFFECTED_TIE" and _tie_affects_selection(proxy, indexes):
        return None, ranked
    pair = tuple(ranked[index] for index in indexes)
    return pair, ranked


def _atomic_filters() -> dict[str, list[dict]]:
    return {
        "r1": [
            {"field": "r1_count", "op": "between", "value": list(bounds)}
            for bounds in ((0, 10), (11, 15), (16, 20), (21, 100))
        ],
        "r4": [
            {"field": "r4_count", "op": "between", "value": list(bounds)}
            for bounds in ((0, 25), (26, 30), (31, 35), (36, 100))
        ],
        "gap12": [
            {"field": "r1_r2_gap", "op": "eq" if value == 0 else "le", "value": value}
            for value in (0, 1, 2, 3, 5)
        ],
        "gap23": [
            {"field": "r2_r3_gap", "op": "eq" if value == 0 else "le", "value": value}
            for value in (0, 1, 2, 3, 5)
        ],
        "gap34": [
            {"field": "r3_r4_gap", "op": "eq" if value == 0 else "le", "value": value}
            for value in (0, 1, 2, 3, 5)
        ],
        "spread": [
            {"field": "spread", "op": "between", "value": list(bounds)}
            for bounds in ((0, 5), (6, 10), (11, 15), (16, 20), (21, 100))
        ],
        "tie": [
            {"field": "has_tie", "op": "eq", "value": value}
            for value in (False, True)
        ],
        "low_ties": [
            {"field": "lowest_tie_count", "op": "eq", "value": value}
            for value in (1, 2)
        ],
        "high_ties": [
            {"field": "highest_tie_count", "op": "eq", "value": value}
            for value in (1, 2)
        ],
        "concentration": [
            {"field": "four_combo_concentration", "op": "between", "value": list(bounds)}
            for bounds in ((0.25, 0.26), (0.255, 0.275), (0.265, 0.31))
        ],
    }


def generate_rule_catalog() -> list[DynamicRule]:
    atoms = _atomic_filters()
    singles = [item for group in atoms.values() for item in group]
    templates: list[tuple[dict, ...]] = [()]
    templates.extend((item,) for item in singles)
    templates.extend((left, right) for left in atoms["r1"] for right in atoms["gap12"])
    templates.extend((left, right) for left in atoms["spread"] for right in atoms["gap23"])
    unique_templates: list[tuple[dict, ...]] = []
    seen: set[str] = set()
    for template in templates:
        key = _canonical(template)
        if key not in seen:
            seen.add(key)
            unique_templates.append(template)
        if len(unique_templates) == 80:
            break
    rules = []
    for mode in DYNAMIC_MODES:
        for tie_rule in TIE_RULES:
            for filters in unique_templates:
                definition = {
                    "dynamic_mode": mode,
                    "tie_rule": tie_rule,
                    "filters": list(filters),
                }
                rule_hash = _sha({"schema": SCHEMA_VERSION, "rule": definition})
                rules.append(
                    DynamicRule(
                        strategy_id=f"DPV2_{rule_hash[:12]}",
                        strategy_version=f"v2-{rule_hash[:12]}",
                        rule_hash=rule_hash,
                        dynamic_mode=mode,
                        tie_rule=tie_rule,
                        filters=filters,
                    )
                )
    if len(rules) > MAX_GENERATED_RULES:
        raise AssertionError("dynamic rule catalog exceeds hard limit")
    return rules


def _filter_matches(condition: dict, row: dict) -> bool:
    observed = row[str(condition["field"])]
    expected = condition["value"]
    operation = str(condition["op"])
    if operation == "eq":
        return observed == expected
    if operation == "le":
        return observed <= expected
    if operation == "ge":
        return observed >= expected
    if operation == "between":
        return expected[0] <= observed <= expected[1]
    raise ValueError(f"unsupported filter operation: {operation}")


def _pair_key(pair: Sequence[str]) -> str:
    ordered = sorted(pair, key=COMBINATIONS.index)
    return "+".join(ordered)


def _dynamic_metrics(records: list[dict]) -> dict:
    base = _metrics(records)
    counts = {key: 0 for key in PAIR_KEYS}
    for record in records:
        counts[_pair_key(record["selected_pair"])] += 1
    total = len(records)
    distribution = {
        key: counts[key] / total if total else 0.0 for key in PAIR_KEYS
    }
    base["selected_pair_counts"] = counts
    base["selected_pair_distribution"] = distribution
    base["distinct_pairs"] = sum(value > 0 for value in counts.values())
    base["maximum_pair_share"] = max(distribution.values(), default=0.0)
    base["dynamic_collapse"] = bool(total and base["maximum_pair_share"] >= 0.95)
    return base


def evaluate_rule(rule: DynamicRule, rows: Sequence[dict], split: str) -> dict:
    records = []
    for source in rows:
        row = enrich_dynamic_features(source)
        if not all(_filter_matches(condition, row) for condition in rule.filters):
            continue
        pair, ranked = select_dynamic_pair(row["counts"], rule.dynamic_mode, rule.tie_rule)
        if pair is None:
            continue
        records.append(
            {
                "issue": int(row["issue"]),
                "dataset_split": split,
                "source_type": SOURCE_TYPE,
                "counts": dict(row["counts"]),
                "ranks": list(ranked),
                "dynamic_mode": rule.dynamic_mode,
                "tie_rule": rule.tie_rule,
                "selected_pair": list(pair),
                "filters": list(rule.filters),
                "actual_combination": row["actual_combination"],
                "hit": row["actual_combination"] in pair,
            }
        )
    return {**_dynamic_metrics(records), "records": records}


def _distribution_entropy(metrics: dict) -> float:
    values = [value for value in metrics["selected_pair_distribution"].values() if value]
    if not values:
        return 0.0
    return -sum(value * math.log(value) for value in values) / math.log(6)


def _train_rank(item: dict) -> tuple:
    rule = item["rule"]
    result = item["train"]
    return (
        _wilson_lower(result["hits"], result["triggers"])
        + 0.003 * _distribution_entropy(result)
        - 0.002 * rule.condition_count,
        min(result["triggers"], 1500),
        -result["max_consecutive_misses"],
        -rule.condition_count,
        rule.rule_hash,
    )


def _validation_pass(train: dict, validation: dict, train_size: int, validation_size: int) -> bool:
    if validation["triggers"] < 20 or validation["accuracy"] is None:
        return False
    train_frequency = train["triggers"] / train_size
    validation_frequency = validation["triggers"] / validation_size
    ratio = validation_frequency / train_frequency if train_frequency else 0.0
    return (
        validation["accuracy"] >= 0.50
        and abs(train["accuracy"] - validation["accuracy"]) <= 0.10
        and 0.50 <= ratio <= 2.0
        and validation["max_consecutive_misses"]
        <= max(10, train["max_consecutive_misses"] + 4)
        and not validation["dynamic_collapse"]
    )


def walk_forward(rule: DynamicRule, rows: Sequence[dict]) -> dict:
    windows = []
    all_records = []
    position = WALK_FORWARD_TRAIN
    window_index = 1
    while position + WALK_FORWARD_VALIDATE <= len(rows):
        training = rows[position - WALK_FORWARD_TRAIN : position]
        validation = rows[position : position + WALK_FORWARD_VALIDATE]
        result = evaluate_rule(rule, validation, "WALK_FORWARD")
        all_records.extend(result["records"])
        windows.append(
            {
                "window_index": window_index,
                "train_start": int(training[0]["issue"]),
                "train_end": int(training[-1]["issue"]),
                "validation_start": int(validation[0]["issue"]),
                "validation_end": int(validation[-1]["issue"]),
                "triggers": result["triggers"],
                "hits": result["hits"],
                "misses": result["misses"],
                "accuracy": result["accuracy"],
            }
        )
        window_index += 1
        position += WALK_FORWARD_STEP
    triggered = [window for window in windows if window["triggers"]]
    accuracies = [float(window["accuracy"]) for window in triggered]
    combined = _dynamic_metrics(all_records)
    return {
        "windows": windows,
        "window_count": len(windows),
        "triggered_window_count": len(triggered),
        "triggers": combined["triggers"],
        "hits": combined["hits"],
        "misses": combined["misses"],
        "accuracy": combined["accuracy"],
        "worst_window_accuracy": min(accuracies) if accuracies else None,
        "best_window_accuracy": max(accuracies) if accuracies else None,
        "median_window_accuracy": statistics.median(accuracies) if accuracies else None,
        "window_volatility": statistics.pstdev(accuracies) if len(accuracies) > 1 else 0.0,
        "max_consecutive_misses": combined["max_consecutive_misses"],
        "selected_pair_distribution": combined["selected_pair_distribution"],
        "dynamic_collapse": combined["dynamic_collapse"],
    }


def _walk_forward_pass(result: dict) -> bool:
    return (
        result["triggers"] >= 100
        and result["accuracy"] is not None
        and result["accuracy"] >= 0.50
        and result["triggered_window_count"] >= 20
        and result["max_consecutive_misses"] <= 15
        and not result["dynamic_collapse"]
    )


def _pretest_rank(item: dict) -> tuple:
    train = item["train"]
    validation = item["validation"]
    hits = train["hits"] + validation["hits"]
    triggers = train["triggers"] + validation["triggers"]
    return (
        _wilson_lower(hits, triggers),
        item["walk_forward"]["accuracy"] or 0.0,
        _distribution_entropy(train),
        triggers,
        -item["rule"].condition_count,
        item["rule"].rule_hash,
    )


def _final_pass(item: dict) -> bool:
    train = item["train"]
    validation = item["validation"]
    test = item["test"]
    full = item["full"]
    return (
        test["triggers"] >= 20
        and test["accuracy"] is not None
        and test["accuracy"] >= 0.50
        and abs(validation["accuracy"] - test["accuracy"]) <= 0.10
        and full["accuracy"] is not None
        and full["accuracy"] >= 0.52
        and _wilson_lower(full["hits"], full["triggers"]) >= 0.50
        and full["max_consecutive_misses"] <= 15
        and not train["dynamic_collapse"]
        and not validation["dynamic_collapse"]
        and not test["dynamic_collapse"]
        and not item["walk_forward"]["dynamic_collapse"]
    )


def _sample_warning(triggers: int) -> str | None:
    if triggers < 100:
        return "INSUFFICIENT_SAMPLE"
    if triggers < 150:
        return "SAMPLE_LOW"
    if triggers < 300:
        return "SAMPLE_MEDIUM"
    return None


def _overfit_warning(item: dict) -> str | None:
    values = []
    if abs(item["train"]["accuracy"] - item["validation"]["accuracy"]) > 0.08:
        values.append("TRAIN_VALIDATION_GAP")
    if abs(item["validation"]["accuracy"] - item["test"]["accuracy"]) > 0.08:
        values.append("VALIDATION_TEST_GAP")
    if item["validation"]["max_consecutive_misses"] > item["train"]["max_consecutive_misses"] + 3:
        values.append("MISS_STREAK_DETERIORATION")
    return ",".join(values) or None


def _remove_redundant(items: Sequence[dict]) -> list[dict]:
    ordered = sorted(
        items,
        key=lambda item: (
            item["rule"].condition_count,
            -_wilson_lower(item["full"]["hits"], item["full"]["triggers"]),
            item["rule"].rule_hash,
        ),
    )
    kept = []
    for item in ordered:
        issues = {record["issue"] for record in item["full"]["records"]}
        redundant = False
        for existing in kept:
            if (
                existing["rule"].dynamic_mode != item["rule"].dynamic_mode
                or existing["rule"].tie_rule != item["rule"].tie_rule
            ):
                continue
            previous = {record["issue"] for record in existing["full"]["records"]}
            overlap = len(issues & previous) / len(issues | previous) if issues | previous else 1.0
            if overlap >= 0.80 and abs(item["full"]["accuracy"] - existing["full"]["accuracy"]) <= 0.005:
                redundant = True
                break
        if not redundant:
            kept.append(item)
    kept.sort(
        key=lambda item: (
            _wilson_lower(item["full"]["hits"], item["full"]["triggers"]),
            item["walk_forward"]["accuracy"] or 0.0,
            item["full"]["triggers"],
            -item["rule"].condition_count,
            item["rule"].rule_hash,
        ),
        reverse=True,
    )
    return kept


def fixed_pair_baselines(rows: Sequence[dict]) -> dict:
    result = {}
    for pair in PAIR_OPTIONS:
        records = [
            {
                "issue": int(row["issue"]),
                "hit": row["actual_combination"] in pair,
            }
            for row in rows
        ]
        result[_pair_key(pair)] = {
            key: value for key, value in _metrics(records).items()
            if key not in {"records"}
        }
    return result


def _stable_threshold(items: Sequence[dict], threshold: float) -> bool:
    return any(
        all(
            (item[name]["accuracy"] or 0.0) >= threshold
            for name in ("train", "validation", "test")
        )
        and (item["walk_forward"]["accuracy"] or 0.0) >= threshold
        and item["train"]["triggers"] >= MIN_TRAIN_TRIGGERS
        for item in items
    )


def run_pipeline(rows: Sequence[dict]) -> dict:
    ordered = sorted(rows, key=lambda row: int(row["issue"]))
    if len(ordered) != 5000:
        raise ValueError("dynamic v2 requires the verified 5000-issue dataset")
    train = ordered[:3500]
    validation = ordered[3500:4250]
    test = ordered[4250:5000]
    expected = (3481908, 3485407, 3485408, 3486157, 3486158, 3486907)
    actual = (
        train[0]["issue"], train[-1]["issue"], validation[0]["issue"],
        validation[-1]["issue"], test[0]["issue"], test[-1]["issue"],
    )
    if actual != expected:
        raise ValueError(f"dynamic v2 split differs from frozen v1 boundaries: {actual}")
    rules = generate_rule_catalog()
    started = time.perf_counter()

    stage_started = time.perf_counter()
    trained = [{"rule": rule, "train": evaluate_rule(rule, train, "TRAIN")} for rule in rules]
    train_seconds = time.perf_counter() - stage_started
    eligible = [item for item in trained if item["train"]["triggers"] >= MIN_TRAIN_TRIGGERS]
    train_top = sorted(eligible, key=_train_rank, reverse=True)[:MAX_TRAIN_CANDIDATES]

    stage_started = time.perf_counter()
    validation_passed = []
    for item in train_top:
        result = evaluate_rule(item["rule"], validation, "VALIDATION")
        candidate = {**item, "validation": result}
        if _validation_pass(item["train"], result, len(train), len(validation)):
            validation_passed.append(candidate)
    validation_passed.sort(
        key=lambda item: (
            _wilson_lower(
                item["train"]["hits"] + item["validation"]["hits"],
                item["train"]["triggers"] + item["validation"]["triggers"],
            ),
            -item["rule"].condition_count,
            item["rule"].rule_hash,
        ),
        reverse=True,
    )
    validation_survivors = validation_passed[:MAX_VALIDATION_SURVIVORS]
    validation_seconds = time.perf_counter() - stage_started

    stage_started = time.perf_counter()
    pretest = train + validation
    walk_passed = []
    for item in validation_survivors:
        result = walk_forward(item["rule"], pretest)
        candidate = {**item, "walk_forward": result}
        if _walk_forward_pass(result):
            walk_passed.append(candidate)
    walk_seconds = time.perf_counter() - stage_started
    tested_input = sorted(walk_passed, key=_pretest_rank, reverse=True)[:MAX_TEST_STRATEGIES]

    stage_started = time.perf_counter()
    tested = []
    for item in tested_input:
        test_result = evaluate_rule(item["rule"], test, "TEST")
        full_result = evaluate_rule(item["rule"], ordered, "ALL")
        tested.append({**item, "test": test_result, "full": full_result})
    final = _remove_redundant([item for item in tested if _final_pass(item)])[
        :MAX_FINAL_CANDIDATES
    ]
    test_seconds = time.perf_counter() - stage_started

    dataset_hash = _sha(
        [
            {"issue": row["issue"], "counts": row["counts"], "actual": row["actual_combination"]}
            for row in ordered
        ]
    )
    best_pool = final or tested
    best_rates = {
        "train": max((item["train"]["accuracy"] or 0.0 for item in best_pool), default=0.0),
        "validation": max((item["validation"]["accuracy"] or 0.0 for item in best_pool), default=0.0),
        "test": max((item["test"]["accuracy"] or 0.0 for item in best_pool), default=0.0),
        "walk_forward": max((item["walk_forward"]["accuracy"] or 0.0 for item in best_pool), default=0.0),
    }
    return {
        "run_id": f"DPV2_{dataset_hash[:16]}",
        "dataset_hash": dataset_hash,
        "rows": ordered,
        "train": train,
        "validation": validation,
        "test": test,
        "rules": trained,
        "eligible": eligible,
        "validation_survivors": validation_survivors,
        "walk_survivors": walk_passed,
        "tested": tested,
        "final": final,
        "fixed_pair_baselines": fixed_pair_baselines(ordered),
        "best_rates": best_rates,
        "stable_60": _stable_threshold(final, 0.60),
        "stable_65": _stable_threshold(final, 0.65),
        "timing": {
            "candidate_generation_seconds": train_seconds,
            "validation_seconds": validation_seconds,
            "walk_forward_seconds": walk_seconds,
            "test_seconds": test_seconds,
            "total_seconds": time.perf_counter() - started,
        },
    }


def _without_records(value: dict) -> dict:
    return {key: item for key, item in value.items() if key != "records"}


def _read_v1_comparison(database_path: Path) -> tuple[dict, dict]:
    if not Path(database_path).is_file():
        return {}, {}
    connection = sqlite3.connect(f"file:{Path(database_path).resolve().as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    try:
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if "large_sample_candidates" not in tables:
            return {}, {}
        rows = connection.execute(
            """SELECT strategy_id,train_metrics_json,validation_metrics_json,
                      test_metrics_json,walk_forward_json,full_metrics_json
               FROM large_sample_candidates
               WHERE run_id=(SELECT run_id FROM large_sample_runs ORDER BY completed_at DESC LIMIT 1)"""
        ).fetchall()
        candidates = {
            str(row["strategy_id"]): {
                key.replace("_metrics_json", "").replace("_json", ""):
                    json.loads(str(row[key]))
                for key in (
                    "train_metrics_json", "validation_metrics_json", "test_metrics_json",
                    "walk_forward_json", "full_metrics_json",
                )
            }
            for row in rows
        }
        baseline_row = connection.execute(
            "SELECT metrics_json FROM large_sample_baseline ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        baseline = json.loads(str(baseline_row[0])) if baseline_row else {}
        return candidates, baseline
    finally:
        connection.close()


def _comparison(result: dict, v1: dict) -> dict:
    dynamic = result["final"]
    dynamic_best = max((item["full"]["accuracy"] for item in dynamic), default=None)
    v1_best = max(
        (value["full"]["accuracy"] for value in v1.values() if value.get("full")),
        default=None,
    )
    dynamic_stability = min(
        (
            max(
                abs(item["train"]["accuracy"] - item["validation"]["accuracy"]),
                abs(item["validation"]["accuracy"] - item["test"]["accuracy"]),
            )
            for item in dynamic
        ),
        default=None,
    )
    conclusion = "未发现动态选择在训练、验证、测试和滚动验证四个层面均一致优于固定双组合。"
    if dynamic_best is not None and v1_best is not None and dynamic_best > v1_best and dynamic_stability is not None and dynamic_stability <= 0.05:
        conclusion = "动态选择存在有限改善，但仍需未来正式前向验证确认。"
    return {
        "dynamic_best_full_accuracy": dynamic_best,
        "v1_best_full_accuracy": v1_best,
        "dynamic_best_stability_gap": dynamic_stability,
        "conclusion": conclusion,
    }


def persist_pipeline(result: dict, database_path: Path = DEFAULT_STRATEGY_DB) -> bool:
    database_path = Path(database_path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    v1, a_plus = _read_v1_comparison(database_path)
    comparison = _comparison(result, v1)
    connection = sqlite3.connect(database_path, timeout=30)
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        connection.executescript(SCHEMA)
        if connection.execute(
            "SELECT 1 FROM dynamic_v2_runs WHERE run_id=?", (result["run_id"],)
        ).fetchone():
            return False
        now = datetime.now(timezone.utc).isoformat()
        with connection:
            connection.execute(
                """INSERT INTO dynamic_v2_runs VALUES(
                    ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                )""",
                (
                    result["run_id"], SCHEMA_VERSION, SOURCE_TYPE, result["dataset_hash"], 5000,
                    3500, 3481908, 3485407, 750, 3485408, 3486157,
                    750, 3486158, 3486907, len(DYNAMIC_MODES), len(result["rules"]),
                    len(result["eligible"]), len(result["validation_survivors"]),
                    len(result["walk_survivors"]), len(result["tested"]), len(result["final"]),
                    _canonical(result["best_rates"]), _canonical(comparison),
                    _canonical(result["timing"]), now, now, "COMPLETE",
                ),
            )
            stage = {item["rule"].strategy_id: "TRAIN_ELIGIBLE" for item in result["eligible"]}
            stage.update({item["rule"].strategy_id: "VALIDATION_SURVIVOR" for item in result["validation_survivors"]})
            stage.update({item["rule"].strategy_id: "WALK_FORWARD_SURVIVOR" for item in result["walk_survivors"]})
            stage.update({item["rule"].strategy_id: "TESTED" for item in result["tested"]})
            stage.update({item["rule"].strategy_id: "CANDIDATE" for item in result["final"]})
            for item in result["rules"]:
                rule = item["rule"]
                connection.execute(
                    "INSERT INTO dynamic_v2_rules VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        result["run_id"], rule.strategy_id, rule.strategy_version, rule.rule_hash,
                        rule.dynamic_mode, rule.tie_rule, _canonical(rule.filters),
                        rule.condition_count, _canonical(_without_records(item["train"])),
                        stage.get(rule.strategy_id, "TRAIN_REJECTED"),
                    ),
                )
            for index, item in enumerate(result["final"], start=1):
                rule = item["rule"]
                collapse = "DYNAMIC_COLLAPSE_WARNING" if item["full"]["dynamic_collapse"] else None
                connection.execute(
                    """INSERT INTO dynamic_v2_candidates VALUES(
                        ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                    )""",
                    (
                        result["run_id"], rule.strategy_id, f"动态双组合候选 {index:03d}",
                        rule.strategy_version, rule.rule_hash, rule.dynamic_mode, rule.tie_rule,
                        _canonical(rule.filters), rule.condition_count, LIFECYCLE,
                        _canonical(_without_records(item["train"])),
                        _canonical(_without_records(item["validation"])),
                        _canonical(_without_records(item["test"])),
                        _canonical({key: value for key, value in item["walk_forward"].items() if key != "windows"}),
                        _canonical(_without_records(item["full"])), collapse,
                        _sample_warning(item["train"]["triggers"]), _overfit_warning(item), now,
                    ),
                )
                for record in item["train"]["records"] + item["validation"]["records"] + item["test"]["records"]:
                    counts = record["counts"]
                    ranks = record["ranks"]
                    connection.execute(
                        """INSERT INTO dynamic_v2_triggers VALUES(
                            ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                        )""",
                        (
                            result["run_id"], rule.strategy_id, record["issue"],
                            record["dataset_split"], SOURCE_TYPE,
                            counts["大单"], counts["大双"], counts["小单"], counts["小双"],
                            ranks[0], ranks[1], ranks[2], ranks[3], rule.dynamic_mode,
                            rule.tie_rule, _canonical(record["selected_pair"]),
                            _canonical(rule.filters), record["actual_combination"], int(record["hit"]),
                        ),
                    )
                for window in item["walk_forward"]["windows"]:
                    connection.execute(
                        "INSERT INTO dynamic_v2_walk_forward VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            result["run_id"], rule.strategy_id, window["window_index"],
                            window["train_start"], window["train_end"],
                            window["validation_start"], window["validation_end"],
                            window["triggers"], window["hits"], window["misses"], window["accuracy"],
                        ),
                    )
            connection.execute(
                "INSERT INTO dynamic_v2_baselines VALUES(?,?,?,?,?,?)",
                (
                    result["run_id"], 0.5, _canonical(result["fixed_pair_baselines"]),
                    _canonical(v1), _canonical(a_plus), SOURCE_TYPE,
                ),
            )
        result["comparison"] = comparison
        result["v1_comparison"] = v1
        result["a_plus"] = a_plus
        return True
    finally:
        connection.close()


def summary(result: dict) -> dict:
    comparison = result.get("comparison", {})
    return {
        "run_id": result["run_id"],
        "total_issues": 5000,
        "train_issues": 3500,
        "validation_issues": 750,
        "test_issues": 750,
        "train_range": [3481908, 3485407],
        "validation_range": [3485408, 3486157],
        "test_range": [3486158, 3486907],
        "dynamic_modes_tested": len(DYNAMIC_MODES),
        "generated_rules": len(result["rules"]),
        "train_eligible": len(result["eligible"]),
        "validation_survivors": len(result["validation_survivors"]),
        "walk_forward_survivors": len(result["walk_survivors"]),
        "tested_strategies": len(result["tested"]),
        "final_dynamic_candidates": len(result["final"]),
        "candidate_ids": [item["rule"].strategy_id for item in result["final"]],
        "best_rates": result["best_rates"],
        "stable_60": result["stable_60"],
        "stable_65": result["stable_65"],
        "comparison": comparison,
        "timing": result["timing"],
    }


def run_dynamic_pair_research(
    replay_db: Path = DEFAULT_REPLAY_DB,
    strategy_db: Path = DEFAULT_STRATEGY_DB,
    report_path: Path = DEFAULT_REPORT,
) -> dict:
    rows, invalid = load_reconstructed_dataset(replay_db)
    if invalid:
        raise ValueError(f"dynamic v2 found {len(invalid)} invalid reconstructed issues")
    if any(sum(row["counts"].values()) != 100 for row in rows):
        raise ValueError("dynamic v2 four-combination total is not 100")
    result = run_pipeline(rows)
    inserted = persist_pipeline(result, strategy_db)
    value = {**summary(result), "inserted": inserted}
    report_path = Path(report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = report_path.with_suffix(report_path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(report_path)
    return value


if __name__ == "__main__":
    print(json.dumps(run_dynamic_pair_research(), ensure_ascii=False, indent=2))
