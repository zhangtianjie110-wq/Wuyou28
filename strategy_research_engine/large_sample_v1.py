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

from .reconstructed_read_interface import StrategyReconstructedReadInterface


ENGINE_ROOT = Path(__file__).resolve().parents[2]
RESEARCH_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPLAY_DB = ENGINE_ROOT / "data" / "vip100_reconstructed_v1.sqlite3"
DEFAULT_STRATEGY_DB = RESEARCH_ROOT / "data" / "strategy_research.sqlite3"
DEFAULT_REPORT = RESEARCH_ROOT / "data" / "reports" / "large_sample_v1_latest.json"

SOURCE_TYPE = "RECONSTRUCTED"
LIFECYCLE = "CANDIDATE"
SCHEMA_VERSION = "strategy-large-sample-v1"
EXPECTED_ALGORITHM_HASH = (
    "ceac161e70735b8319be5f1b5748db520a3c86a86842f54b1550bf82f921b067"
)
COMBINATIONS = ("大单", "大双", "小单", "小双")
PAIR_OPTIONS = tuple(
    (left, right)
    for index, left in enumerate(COMBINATIONS)
    for right in COMBINATIONS[index + 1 :]
)

MAX_CANDIDATE_RULES = 500
MAX_TRAIN_CANDIDATES = 50
MAX_TEST_STRATEGIES = 20
MAX_FINAL_CANDIDATES = 10
MIN_TRAIN_TRIGGERS = 100
WALK_FORWARD_TRAIN = 200
WALK_FORWARD_VALIDATE = 50
WALK_FORWARD_STEP = 50

# Reuse the formal feature layer's stable order for equal counts.
A_PLUS_TIE_CONTROL = "COMBINATION_ORDER_STABLE_TIE_BREAK"
A_PLUS_PAIRS = (("小单", "大双"), ("小双", "大单"))


SCHEMA = """
CREATE TABLE IF NOT EXISTS large_sample_runs (
    run_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type='RECONSTRUCTED'),
    dataset_hash TEXT NOT NULL,
    total_issues INTEGER NOT NULL,
    valid_issues INTEGER NOT NULL,
    invalid_issues INTEGER NOT NULL,
    train_issues INTEGER NOT NULL,
    train_start INTEGER NOT NULL,
    train_end INTEGER NOT NULL,
    validation_issues INTEGER NOT NULL,
    validation_start INTEGER NOT NULL,
    validation_end INTEGER NOT NULL,
    test_issues INTEGER NOT NULL,
    test_start INTEGER NOT NULL,
    test_end INTEGER NOT NULL,
    generated_rules INTEGER NOT NULL,
    train_eligible_rules INTEGER NOT NULL,
    validation_survivors INTEGER NOT NULL,
    walk_forward_survivors INTEGER NOT NULL,
    tested_strategies INTEGER NOT NULL,
    final_candidates INTEGER NOT NULL,
    timing_json TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status='COMPLETE'),
    UNIQUE(dataset_hash, schema_version)
);
CREATE TABLE IF NOT EXISTS large_sample_rules (
    run_id TEXT NOT NULL REFERENCES large_sample_runs(run_id),
    strategy_id TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    rule_hash TEXT NOT NULL,
    selected_pair_json TEXT NOT NULL,
    rule_definition_json TEXT NOT NULL,
    condition_count INTEGER NOT NULL CHECK(condition_count <= 4),
    train_triggers INTEGER NOT NULL,
    train_hits INTEGER NOT NULL,
    train_misses INTEGER NOT NULL,
    train_accuracy REAL,
    train_max_hits INTEGER NOT NULL,
    train_max_misses INTEGER NOT NULL,
    train_average_interval REAL,
    stage_status TEXT NOT NULL,
    sample_warning TEXT,
    PRIMARY KEY(run_id, strategy_id),
    UNIQUE(run_id, rule_hash)
);
CREATE TABLE IF NOT EXISTS large_sample_candidates (
    run_id TEXT NOT NULL REFERENCES large_sample_runs(run_id),
    strategy_id TEXT NOT NULL,
    strategy_name TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    rule_hash TEXT NOT NULL,
    selected_pair_json TEXT NOT NULL,
    rule_definition_json TEXT NOT NULL,
    condition_count INTEGER NOT NULL CHECK(condition_count <= 4),
    lifecycle TEXT NOT NULL CHECK(lifecycle='CANDIDATE'),
    train_metrics_json TEXT NOT NULL,
    validation_metrics_json TEXT NOT NULL,
    test_metrics_json TEXT NOT NULL,
    walk_forward_json TEXT NOT NULL,
    full_metrics_json TEXT NOT NULL,
    sample_warning TEXT,
    overfit_warning TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id, strategy_id),
    UNIQUE(run_id, rule_hash)
);
CREATE TABLE IF NOT EXISTS large_sample_triggers (
    run_id TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    issue INTEGER NOT NULL,
    dataset_split TEXT NOT NULL CHECK(dataset_split IN ('TRAIN','VALIDATION','TEST')),
    source_type TEXT NOT NULL CHECK(source_type='RECONSTRUCTED'),
    predicted_pair_json TEXT NOT NULL,
    actual_combination TEXT NOT NULL,
    hit INTEGER NOT NULL CHECK(hit IN (0,1)),
    PRIMARY KEY(run_id, strategy_id, issue),
    FOREIGN KEY(run_id, strategy_id)
        REFERENCES large_sample_candidates(run_id, strategy_id)
);
CREATE TABLE IF NOT EXISTS large_sample_walk_forward (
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
        REFERENCES large_sample_candidates(run_id, strategy_id)
);
CREATE TABLE IF NOT EXISTS large_sample_baseline (
    run_id TEXT PRIMARY KEY REFERENCES large_sample_runs(run_id),
    baseline_id TEXT NOT NULL CHECK(baseline_id='BASELINE_A_PLUS'),
    definition_json TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    tie_control TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type='RECONSTRUCTED')
);
"""


@dataclass(frozen=True)
class Rule:
    strategy_id: str
    strategy_version: str
    rule_hash: str
    selected_pair: tuple[str, str]
    conditions: tuple[dict, ...]

    @property
    def condition_count(self) -> int:
        return len(self.conditions)

    @property
    def definition(self) -> dict:
        return {
            "selected_pair": list(self.selected_pair),
            "all": list(self.conditions),
        }


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha(value: object) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def load_reconstructed_dataset(path: Path = DEFAULT_REPLAY_DB) -> tuple[list[dict], list[dict]]:
    rows: list[dict] = []
    invalid: list[dict] = []
    interface = StrategyReconstructedReadInterface(path)
    for run, predictions in interface.batches(SOURCE_TYPE):
            issue = int(run["target_issue"])
            reasons = []
            if str(run["algorithm_hash"]) != EXPECTED_ALGORITHM_HASH:
                reasons.append("HASH_MISMATCH")
            if int(run["prediction_count"]) != 100 or len(predictions) != 100:
                reasons.append("PREDICTION_COUNT")
            identities = [str(item["algorithm_id"]) for item in predictions]
            orders = [int(item["algorithm_order"]) for item in predictions]
            if len(set(identities)) != len(identities) or orders != list(range(1, 101)):
                reasons.append("IDENTITY_OR_ORDER")
            actual = str(run["actual_combination"] or "")
            if actual not in COMBINATIONS:
                reasons.append("ACTUAL_COMBINATION")
            counts = {name: 0 for name in COMBINATIONS}
            for prediction in predictions:
                combination = str(prediction["combination"])
                if combination not in counts:
                    reasons.append("PREDICTION_COMBINATION")
                    break
                counts[combination] += 1
            if sum(counts.values()) != 100:
                reasons.append("FOUR_COMBO_TOTAL")
            if reasons:
                invalid.append({"issue": issue, "reasons": sorted(set(reasons))})
                continue
            low_order = sorted(COMBINATIONS, key=lambda name: (counts[name], COMBINATIONS.index(name)))
            high_order = sorted(COMBINATIONS, key=lambda name: (-counts[name], COMBINATIONS.index(name)))
            probabilities = [counts[name] / 100 for name in COMBINATIONS]
            rows.append(
                {
                    "issue": issue,
                    "actual_combination": actual,
                    "counts": counts,
                    "low_order": low_order,
                    "high_order": high_order,
                    "minimum_count": counts[low_order[0]],
                    "second_minimum_count": counts[low_order[1]],
                    "maximum_count": counts[high_order[0]],
                    "lowest_gap": counts[low_order[1]] - counts[low_order[0]],
                    "max_min_spread": counts[high_order[0]] - counts[low_order[0]],
                    "lowest_is_unique": counts[low_order[0]] < counts[low_order[1]],
                    "lowest_boundary_tie": counts[low_order[1]] == counts[low_order[2]],
                    "four_combo_concentration": sum(value * value for value in probabilities),
                }
            )
    return rows, invalid


def split_ordered(rows: Sequence[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    ordered = sorted(rows, key=lambda row: int(row["issue"]))
    train_end = int(len(ordered) * 0.70)
    validation_end = train_end + int(len(ordered) * 0.15)
    return ordered[:train_end], ordered[train_end:validation_end], ordered[validation_end:]


def _atomic_conditions() -> dict[str, list[dict]]:
    return {
        "rank": [
            {"field": "pair_rank", "op": "eq", "value": value}
            for value in ("LOWEST_TWO", "CONTAINS_LOWEST", "HIGHEST_TWO")
        ],
        "minimum": [
            {"field": "minimum_count", "op": "between", "value": list(bounds)}
            for bounds in ((8, 14), (10, 15), (11, 15), (12, 16), (14, 18))
        ],
        "gap": [
            {"field": "lowest_gap", "op": "le", "value": value}
            for value in (0, 1, 2, 3)
        ],
        "spread": [
            {"field": "max_min_spread", "op": "between", "value": list(bounds)}
            for bounds in ((0, 10), (8, 18), (10, 20), (12, 24))
        ],
        "maximum": [
            {"field": "maximum_count", "op": "between", "value": list(bounds)}
            for bounds in ((25, 32), (28, 36), (30, 40))
        ],
        "unique": [
            {"field": "lowest_is_unique", "op": "eq", "value": value}
            for value in (False, True)
        ],
        "tie": [
            {"field": "lowest_boundary_tie", "op": "eq", "value": False},
        ],
        "concentration": [
            {"field": "four_combo_concentration", "op": "between", "value": list(bounds)}
            for bounds in ((0.25, 0.26), (0.255, 0.275), (0.265, 0.31))
        ],
    }


def generate_rule_catalog() -> list[Rule]:
    atoms = _atomic_conditions()
    singles = [item for group in atoms.values() for item in group]
    templates: list[tuple[dict, ...]] = []
    templates.extend((item,) for item in singles)
    templates.extend((left, right) for left in atoms["minimum"] for right in atoms["gap"])
    templates.extend((left, right) for left in atoms["rank"] for right in atoms["minimum"])
    templates.extend((left, right) for left in atoms["rank"] for right in atoms["gap"])
    templates.extend(
        (left, right)
        for left in atoms["spread"]
        for right in atoms["gap"]
    )
    unique_templates: list[tuple[dict, ...]] = []
    seen_templates: set[str] = set()
    for template in templates:
        key = _canonical(template)
        if key not in seen_templates:
            seen_templates.add(key)
            unique_templates.append(template)
        if len(unique_templates) == 80:
            break
    rules: list[Rule] = []
    for pair in PAIR_OPTIONS:
        for conditions in unique_templates:
            definition = {"selected_pair": list(pair), "all": list(conditions)}
            rule_hash = _sha({"schema": SCHEMA_VERSION, "rule": definition})
            rules.append(
                Rule(
                    strategy_id=f"LSV1_{rule_hash[:12]}",
                    strategy_version=f"v1-{rule_hash[:12]}",
                    rule_hash=rule_hash,
                    selected_pair=pair,
                    conditions=conditions,
                )
            )
    if len(rules) > MAX_CANDIDATE_RULES:
        raise AssertionError("candidate catalog exceeds hard limit")
    return rules


def _condition_matches(condition: dict, rule: Rule, row: dict) -> bool:
    field = str(condition["field"])
    operation = str(condition["op"])
    expected = condition["value"]
    if field == "pair_rank":
        pair = set(rule.selected_pair)
        observed = (
            "LOWEST_TWO"
            if pair == set(row["low_order"][:2])
            else "HIGHEST_TWO"
            if pair == set(row["high_order"][:2])
            else "CONTAINS_LOWEST"
            if row["low_order"][0] in pair
            else "OTHER"
        )
    else:
        observed = row[field]
    if operation == "eq":
        return observed == expected
    if operation == "le":
        return observed <= expected
    if operation == "ge":
        return observed >= expected
    if operation == "between":
        return expected[0] <= observed <= expected[1]
    raise ValueError(f"unsupported condition operation: {operation}")


def rule_matches(rule: Rule, row: dict) -> bool:
    return all(_condition_matches(condition, rule, row) for condition in rule.conditions)


def _streaks(values: Iterable[bool]) -> tuple[int, int, str, int]:
    max_hits = max_misses = hit_run = miss_run = 0
    latest_type = "NONE"
    latest_count = 0
    for value in values:
        if value:
            hit_run += 1
            miss_run = 0
            latest_type, latest_count = "HIT", hit_run
        else:
            miss_run += 1
            hit_run = 0
            latest_type, latest_count = "MISS", miss_run
        max_hits = max(max_hits, hit_run)
        max_misses = max(max_misses, miss_run)
    return max_hits, max_misses, latest_type, latest_count


def _metrics(records: list[dict]) -> dict:
    triggers = len(records)
    hits = sum(int(record["hit"]) for record in records)
    max_hits, max_misses, streak_type, streak_count = _streaks(
        bool(record["hit"]) for record in records
    )
    issues = [int(record["issue"]) for record in records]
    intervals = [right - left for left, right in zip(issues, issues[1:])]

    def recent(count: int) -> float | None:
        selected = records[-count:]
        return sum(int(item["hit"]) for item in selected) / len(selected) if selected else None

    return {
        "triggers": triggers,
        "hits": hits,
        "misses": triggers - hits,
        "accuracy": hits / triggers if triggers else None,
        "max_consecutive_hits": max_hits,
        "max_consecutive_misses": max_misses,
        "current_streak_type": streak_type,
        "current_streak_count": streak_count,
        "average_trigger_interval": sum(intervals) / len(intervals) if intervals else None,
        "recent_30_accuracy": recent(30),
        "recent_50_accuracy": recent(50),
        "recent_100_accuracy": recent(100),
        "recent_200_accuracy": recent(200),
    }


def evaluate_rule(rule: Rule, rows: Sequence[dict], split: str) -> dict:
    records = [
        {
            "issue": int(row["issue"]),
            "dataset_split": split,
            "source_type": SOURCE_TYPE,
            "predicted_pair": list(rule.selected_pair),
            "actual_combination": row["actual_combination"],
            "hit": row["actual_combination"] in rule.selected_pair,
        }
        for row in rows
        if rule_matches(rule, row)
    ]
    return {**_metrics(records), "records": records}


def _wilson_lower(hits: int, total: int, z: float = 1.96) -> float:
    if total <= 0:
        return 0.0
    proportion = hits / total
    denominator = 1 + z * z / total
    centre = proportion + z * z / (2 * total)
    spread = z * math.sqrt((proportion * (1 - proportion) + z * z / (4 * total)) / total)
    return (centre - spread) / denominator


def _train_rank(rule: Rule, result: dict) -> tuple:
    return (
        _wilson_lower(result["hits"], result["triggers"]) - 0.003 * rule.condition_count,
        min(result["triggers"], 1000),
        -result["max_consecutive_misses"],
        -rule.condition_count,
        rule.rule_hash,
    )


def _validation_pass(train: dict, validation: dict, train_size: int, validation_size: int) -> bool:
    if validation["triggers"] < 20 or validation["accuracy"] is None:
        return False
    train_rate = train["triggers"] / train_size
    validation_rate = validation["triggers"] / validation_size
    frequency_ratio = validation_rate / train_rate if train_rate else 0.0
    return (
        validation["accuracy"] >= 0.50
        and abs(train["accuracy"] - validation["accuracy"]) <= 0.10
        and 0.50 <= frequency_ratio <= 2.0
        and validation["max_consecutive_misses"]
        <= max(10, train["max_consecutive_misses"] + 4)
    )


def walk_forward(rule: Rule, rows: Sequence[dict]) -> dict:
    windows = []
    position = WALK_FORWARD_TRAIN
    index = 1
    while position + WALK_FORWARD_VALIDATE <= len(rows):
        training = rows[position - WALK_FORWARD_TRAIN : position]
        validation = rows[position : position + WALK_FORWARD_VALIDATE]
        result = evaluate_rule(rule, validation, "WALK_FORWARD")
        windows.append(
            {
                "window_index": index,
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
        index += 1
        position += WALK_FORWARD_STEP
    triggered = [window for window in windows if window["triggers"]]
    triggers = sum(window["triggers"] for window in windows)
    hits = sum(window["hits"] for window in windows)
    accuracies = [float(window["accuracy"]) for window in triggered]
    combined_records = evaluate_rule(rule, rows[WALK_FORWARD_TRAIN:], "WALK_FORWARD")["records"]
    combined = _metrics(combined_records)
    return {
        "windows": windows,
        "window_count": len(windows),
        "triggered_window_count": len(triggered),
        "triggers": triggers,
        "hits": hits,
        "misses": triggers - hits,
        "accuracy": hits / triggers if triggers else None,
        "worst_window_accuracy": min(accuracies) if accuracies else None,
        "best_window_accuracy": max(accuracies) if accuracies else None,
        "median_window_accuracy": statistics.median(accuracies) if accuracies else None,
        "window_volatility": statistics.pstdev(accuracies) if len(accuracies) > 1 else 0.0,
        "max_consecutive_misses": combined["max_consecutive_misses"],
    }


def _walk_forward_pass(result: dict) -> bool:
    return (
        result["triggers"] >= 100
        and result["accuracy"] is not None
        and result["accuracy"] >= 0.50
        and result["triggered_window_count"] >= 20
        and result["max_consecutive_misses"] <= 15
    )


def _pretest_rank(item: dict) -> tuple:
    train = item["train"]
    validation = item["validation"]
    walk = item["walk_forward"]
    combined_hits = train["hits"] + validation["hits"]
    combined_total = train["triggers"] + validation["triggers"]
    return (
        _wilson_lower(combined_hits, combined_total),
        walk["accuracy"] or 0.0,
        combined_total,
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
        and abs(train["accuracy"] - validation["accuracy"]) <= 0.10
    )


def evaluate_a_plus(rows: Sequence[dict]) -> dict:
    records = []
    for row in rows:
        low = row["low_order"]
        pair = next((candidate for candidate in A_PLUS_PAIRS if set(candidate) == set(low[:2])), None)
        if pair is None:
            continue
        if not 11 <= row["minimum_count"] <= 15 or row["lowest_gap"] > 1:
            continue
        records.append(
            {
                "issue": int(row["issue"]),
                "hit": row["actual_combination"] in pair,
                "predicted_pair": list(pair),
                "actual_combination": row["actual_combination"],
            }
        )
    return {**_metrics(records), "records": records}


def _warning_for_samples(triggers: int) -> str | None:
    if triggers < 100:
        return "INSUFFICIENT_SAMPLE"
    if triggers < 150:
        return "SAMPLE_LOW"
    if triggers < 300:
        return "SAMPLE_MEDIUM"
    return None


def _overfit_warning(train: dict, validation: dict, test: dict) -> str | None:
    warnings = []
    if abs(train["accuracy"] - validation["accuracy"]) > 0.08:
        warnings.append("TRAIN_VALIDATION_GAP")
    if abs(validation["accuracy"] - test["accuracy"]) > 0.08:
        warnings.append("VALIDATION_TEST_GAP")
    if validation["max_consecutive_misses"] > train["max_consecutive_misses"] + 3:
        warnings.append("MISS_STREAK_DETERIORATION")
    return ",".join(warnings) or None


def _remove_redundant_candidates(items: Sequence[dict]) -> list[dict]:
    """Prefer the simpler rule when two rules trigger almost the same periods."""

    ordered = sorted(
        items,
        key=lambda item: (
            item["rule"].condition_count,
            -_wilson_lower(item["full"]["hits"], item["full"]["triggers"]),
            -item["full"]["triggers"],
            item["rule"].rule_hash,
        ),
    )
    kept: list[dict] = []
    for item in ordered:
        issues = {record["issue"] for record in item["full"]["records"]}
        redundant = False
        for existing in kept:
            if existing["rule"].selected_pair != item["rule"].selected_pair:
                continue
            existing_issues = {
                record["issue"] for record in existing["full"]["records"]
            }
            union = issues | existing_issues
            overlap = len(issues & existing_issues) / len(union) if union else 1.0
            accuracy_gap = abs(item["full"]["accuracy"] - existing["full"]["accuracy"])
            if overlap >= 0.80 and accuracy_gap <= 0.005:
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


def run_pipeline(rows: Sequence[dict], invalid: Sequence[dict] = ()) -> dict:
    if len(rows) < 3:
        raise ValueError("large-sample research requires at least three valid issues")
    train, validation, test = split_ordered(rows)
    rules = generate_rule_catalog()

    started = time.perf_counter()
    train_started = time.perf_counter()
    trained = []
    for rule in rules:
        result = evaluate_rule(rule, train, "TRAIN")
        trained.append({"rule": rule, "train": result})
    train_seconds = time.perf_counter() - train_started
    eligible = [item for item in trained if item["train"]["triggers"] >= MIN_TRAIN_TRIGGERS]
    train_top = sorted(eligible, key=lambda item: _train_rank(item["rule"], item["train"]), reverse=True)[
        :MAX_TRAIN_CANDIDATES
    ]

    validation_started = time.perf_counter()
    validation_survivors = []
    for item in train_top:
        result = evaluate_rule(item["rule"], validation, "VALIDATION")
        item = {**item, "validation": result}
        if _validation_pass(item["train"], result, len(train), len(validation)):
            validation_survivors.append(item)
    validation_seconds = time.perf_counter() - validation_started

    walk_started = time.perf_counter()
    pretest_rows = list(train) + list(validation)
    walk_survivors = []
    for item in validation_survivors:
        result = walk_forward(item["rule"], pretest_rows)
        item = {**item, "walk_forward": result}
        if _walk_forward_pass(result):
            walk_survivors.append(item)
    walk_seconds = time.perf_counter() - walk_started
    tested = sorted(walk_survivors, key=_pretest_rank, reverse=True)[:MAX_TEST_STRATEGIES]

    test_started = time.perf_counter()
    tested_results = []
    for item in tested:
        test_result = evaluate_rule(item["rule"], test, "TEST")
        full_result = evaluate_rule(item["rule"], rows, "ALL")
        tested_results.append({**item, "test": test_result, "full": full_result})
    final = _remove_redundant_candidates(
        [item for item in tested_results if _final_pass(item)]
    )[:MAX_FINAL_CANDIDATES]
    test_seconds = time.perf_counter() - test_started
    baseline = evaluate_a_plus(rows)

    dataset_hash = _sha(
        [
            {
                "issue": row["issue"],
                "counts": row["counts"],
                "actual": row["actual_combination"],
            }
            for row in rows
        ]
    )
    run_id = f"LSV1_{dataset_hash[:16]}"
    return {
        "run_id": run_id,
        "schema_version": SCHEMA_VERSION,
        "source_type": SOURCE_TYPE,
        "dataset_hash": dataset_hash,
        "total_issues": len(rows) + len(invalid),
        "valid_issues": len(rows),
        "invalid_issues": len(invalid),
        "invalid_records": list(invalid),
        "train": {"rows": train, "start": train[0]["issue"], "end": train[-1]["issue"]},
        "validation": {
            "rows": validation,
            "start": validation[0]["issue"],
            "end": validation[-1]["issue"],
        },
        "test": {"rows": test, "start": test[0]["issue"], "end": test[-1]["issue"]},
        "rules": trained,
        "eligible": eligible,
        "validation_survivors": validation_survivors,
        "walk_survivors": walk_survivors,
        "tested": tested_results,
        "final": final,
        "baseline": baseline,
        "timing": {
            "candidate_generation_seconds": train_seconds,
            "validation_seconds": validation_seconds,
            "walk_forward_seconds": walk_seconds,
            "test_seconds": test_seconds,
            "total_seconds": time.perf_counter() - started,
        },
    }


def _json_metrics(value: dict) -> str:
    return _canonical({key: item for key, item in value.items() if key != "records"})


def persist_pipeline(result: dict, database_path: Path = DEFAULT_STRATEGY_DB) -> bool:
    database_path = Path(database_path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path, timeout=30)
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        connection.executescript(SCHEMA)
        exists = connection.execute(
            "SELECT 1 FROM large_sample_runs WHERE run_id=?", (result["run_id"],)
        ).fetchone()
        if exists:
            return False
        now = datetime.now(timezone.utc).isoformat()
        train = result["train"]
        validation = result["validation"]
        test = result["test"]
        with connection:
            connection.execute(
                """INSERT INTO large_sample_runs(
                    run_id,schema_version,source_type,dataset_hash,total_issues,
                    valid_issues,invalid_issues,train_issues,train_start,train_end,
                    validation_issues,validation_start,validation_end,test_issues,
                    test_start,test_end,generated_rules,train_eligible_rules,
                    validation_survivors,walk_forward_survivors,tested_strategies,
                    final_candidates,timing_json,started_at,completed_at,status
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    result["run_id"], SCHEMA_VERSION, SOURCE_TYPE, result["dataset_hash"],
                    result["total_issues"], result["valid_issues"], result["invalid_issues"],
                    len(train["rows"]), train["start"], train["end"],
                    len(validation["rows"]), validation["start"], validation["end"],
                    len(test["rows"]), test["start"], test["end"],
                    len(result["rules"]), len(result["eligible"]),
                    len(result["validation_survivors"]), len(result["walk_survivors"]),
                    len(result["tested"]), len(result["final"]),
                    _canonical(result["timing"]), now, now, "COMPLETE",
                ),
            )
            stage = {
                item["rule"].strategy_id: "TRAIN_ELIGIBLE" for item in result["eligible"]
            }
            stage.update(
                {item["rule"].strategy_id: "VALIDATION_SURVIVOR" for item in result["validation_survivors"]}
            )
            stage.update({item["rule"].strategy_id: "WALK_FORWARD_SURVIVOR" for item in result["walk_survivors"]})
            stage.update({item["rule"].strategy_id: "TESTED" for item in result["tested"]})
            stage.update({item["rule"].strategy_id: "CANDIDATE" for item in result["final"]})
            for item in result["rules"]:
                rule = item["rule"]
                metrics = item["train"]
                connection.execute(
                    """INSERT INTO large_sample_rules VALUES(
                        ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                    )""",
                    (
                        result["run_id"], rule.strategy_id, rule.strategy_version,
                        rule.rule_hash, _canonical(rule.selected_pair), _canonical(rule.definition),
                        rule.condition_count, metrics["triggers"], metrics["hits"], metrics["misses"],
                        metrics["accuracy"], metrics["max_consecutive_hits"],
                        metrics["max_consecutive_misses"], metrics["average_trigger_interval"],
                        stage.get(rule.strategy_id, "TRAIN_REJECTED"),
                        _warning_for_samples(metrics["triggers"]),
                    ),
                )
            for index, item in enumerate(result["final"], start=1):
                rule = item["rule"]
                warning = _warning_for_samples(item["train"]["triggers"])
                overfit = _overfit_warning(item["train"], item["validation"], item["test"])
                connection.execute(
                    """INSERT INTO large_sample_candidates(
                        run_id,strategy_id,strategy_name,strategy_version,rule_hash,
                        selected_pair_json,rule_definition_json,condition_count,lifecycle,
                        train_metrics_json,validation_metrics_json,test_metrics_json,
                        walk_forward_json,full_metrics_json,sample_warning,
                        overfit_warning,created_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        result["run_id"], rule.strategy_id, f"大样本候选 {index:03d}",
                        rule.strategy_version, rule.rule_hash, _canonical(rule.selected_pair),
                        _canonical(rule.definition), rule.condition_count, LIFECYCLE,
                        _json_metrics(item["train"]), _json_metrics(item["validation"]),
                        _json_metrics(item["test"]), _canonical({
                            key: value for key, value in item["walk_forward"].items() if key != "windows"
                        }), _json_metrics(item["full"]), warning, overfit, now,
                    ),
                )
                for record in item["train"]["records"] + item["validation"]["records"] + item["test"]["records"]:
                    connection.execute(
                        "INSERT INTO large_sample_triggers VALUES(?,?,?,?,?,?,?,?)",
                        (
                            result["run_id"], rule.strategy_id, record["issue"],
                            record["dataset_split"], SOURCE_TYPE,
                            _canonical(record["predicted_pair"]), record["actual_combination"],
                            int(record["hit"]),
                        ),
                    )
                for window in item["walk_forward"]["windows"]:
                    connection.execute(
                        "INSERT INTO large_sample_walk_forward VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            result["run_id"], rule.strategy_id, window["window_index"],
                            window["train_start"], window["train_end"],
                            window["validation_start"], window["validation_end"],
                            window["triggers"], window["hits"], window["misses"], window["accuracy"],
                        ),
                    )
            baseline_definition = {
                "selected_pairs": [list(pair) for pair in A_PLUS_PAIRS],
                "pair_is_lowest_two": True,
                "lowest_gap_max": 1,
                "minimum_count": [11, 15],
                "tie_control": A_PLUS_TIE_CONTROL,
            }
            connection.execute(
                "INSERT INTO large_sample_baseline VALUES(?,?,?,?,?,?)",
                (
                    result["run_id"], "BASELINE_A_PLUS", _canonical(baseline_definition),
                    _json_metrics(result["baseline"]), A_PLUS_TIE_CONTROL, SOURCE_TYPE,
                ),
            )
        return True
    finally:
        connection.close()


def _summary(result: dict) -> dict:
    return {
        "run_id": result["run_id"],
        "source_type": SOURCE_TYPE,
        "total_issues": result["total_issues"],
        "valid_issues": result["valid_issues"],
        "invalid_issues": result["invalid_issues"],
        "train_issues": len(result["train"]["rows"]),
        "train_start": result["train"]["start"],
        "train_end": result["train"]["end"],
        "validation_issues": len(result["validation"]["rows"]),
        "validation_start": result["validation"]["start"],
        "validation_end": result["validation"]["end"],
        "test_issues": len(result["test"]["rows"]),
        "test_start": result["test"]["start"],
        "test_end": result["test"]["end"],
        "generated_rules": len(result["rules"]),
        "train_eligible_rules": len(result["eligible"]),
        "validation_survivors": len(result["validation_survivors"]),
        "walk_forward_survivors": len(result["walk_survivors"]),
        "tested_strategies": len(result["tested"]),
        "final_candidates": len(result["final"]),
        "baseline": {
            key: value for key, value in result["baseline"].items() if key != "records"
        },
        "candidate_ids": [item["rule"].strategy_id for item in result["final"]],
        "timing": result["timing"],
    }


def run_large_sample_research(
    replay_db: Path = DEFAULT_REPLAY_DB,
    strategy_db: Path = DEFAULT_STRATEGY_DB,
    report_path: Path = DEFAULT_REPORT,
) -> dict:
    rows, invalid = load_reconstructed_dataset(replay_db)
    result = run_pipeline(rows, invalid)
    inserted = persist_pipeline(result, strategy_db)
    summary = {**_summary(result), "inserted": inserted}
    report_path = Path(report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = report_path.with_suffix(report_path.suffix + ".tmp")
    temporary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(report_path)
    return summary


if __name__ == "__main__":
    print(json.dumps(run_large_sample_research(), ensure_ascii=False, indent=2))
