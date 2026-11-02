from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import itertools
import json
import math
from pathlib import Path
import sys
import uuid

from .conditions import (
    canonical,
    condition_matches,
    dynamic_intervals,
    predicted_combinations,
    strategy_identity,
)
from .history import DEFAULT_DB
from .storage import connect


RESEARCH_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = RESEARCH_ROOT.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
DEFAULT_CONFIG = RESEARCH_ROOT / "config.json"
REPORTS = RESEARCH_ROOT / "data" / "reports"
PRODUCTION_STATE = PROJECT_ROOT / "data" / "vip100_production_v2" / "state.json"
COMBINATIONS = ("大单", "大双", "小单", "小双")
PREDICTORS = ("lowest_1", "lowest_2", "highest_1", "highest_2")
NUMERIC_FIELDS = (
    "minimum_count",
    "maximum_count",
    "max_min_spread",
    "lowest_gap",
    "highest_gap",
    "big_count",
    "odd_count",
    "four_combo_concentration",
    "prediction_concentration",
    "prediction_dispersion",
    "recent_5_big_rate",
    "recent_5_odd_rate",
    "recent_10_big_rate",
    "recent_10_odd_rate",
)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _sha(value: object) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def load_dataset(connection) -> list[dict]:
    production_state = read_json(PRODUCTION_STATE) if PRODUCTION_STATE.exists() else {}
    cutover_after_issue = int(production_state.get("cutover_after_issue", 2**63 - 1))
    legacy_rows = connection.execute(
        """
        SELECT p.*, a.*
        FROM raw_periods p JOIN analysis_periods a USING(issue)
        WHERE p.validation_status IN ('PASS','FAIL') AND p.issue <= ?
        ORDER BY p.issue
        """,
        (cutover_after_issue,),
    ).fetchall()
    production_rows = connection.execute(
        """
        SELECT p.*, a.*
        FROM production_periods p JOIN production_analysis_periods a USING(issue)
        WHERE p.issue > ?
        ORDER BY p.issue
        """,
        (cutover_after_issue,),
    ).fetchall()
    rows = [(dict(row), "LEGACY_V2_VALIDATION") for row in legacy_rows]
    rows.extend((dict(row), "VIP100_LOCAL_V2") for row in production_rows)
    rows.sort(key=lambda item: int(item[0]["issue"]))
    result = []
    history = []
    for source, data_source in rows:
        row = dict(source)
        row["data_source"] = data_source
        if data_source == "VIP100_LOCAL_V2":
            row["source_sha256"] = hashlib.sha256(
                (row["prediction_sha256"] + row["outcome_sha256"]).encode("ascii")
            ).hexdigest()
        for window in (5, 10):
            prior = history[-window:]
            row[f"recent_{window}_big_rate"] = (
                sum(item["actual_big_small"] == "大" for item in prior) / len(prior)
                if prior
                else 0.0
            )
            row[f"recent_{window}_odd_rate"] = (
                sum(item["actual_odd_even"] == "单" for item in prior) / len(prior)
                if prior
                else 0.0
            )
        result.append(row)
        history.append(row)
    return result


def split_ordered(rows: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    count = len(rows)
    if count < 3:
        return rows[:1], [], rows[1:]
    train_end = max(1, int(count * 0.60))
    validation_end = max(train_end + 1, int(count * 0.80))
    validation_end = min(validation_end, count - 1)
    return rows[:train_end], rows[train_end:validation_end], rows[validation_end:]


def generate_single_conditions(train: list[dict]) -> list[dict]:
    conditions = [
        {"field": "lowest_is_unique", "op": "eq", "value": value}
        for value in (0, 1)
    ] + [
        {"field": "highest_is_unique", "op": "eq", "value": value}
        for value in (0, 1)
    ]
    for field in ("lowest_combination", "highest_combination"):
        conditions.extend({"field": field, "op": "eq", "value": value} for value in COMBINATIONS)
    for field in NUMERIC_FIELDS:
        values = [float(row[field]) for row in train if row.get(field) is not None]
        for lower, upper in dynamic_intervals(values):
            conditions.append({"field": field, "op": "between", "value": [lower, upper]})
    unique = {canonical(condition): condition for condition in conditions}
    return [unique[key] for key in sorted(unique)]


def streaks(results: list[bool]) -> tuple[int, int]:
    max_hits = max_misses = hit_run = miss_run = 0
    for value in results:
        if value:
            hit_run += 1
            miss_run = 0
        else:
            miss_run += 1
            hit_run = 0
        max_hits = max(max_hits, hit_run)
        max_misses = max(max_misses, miss_run)
    return max_hits, max_misses


def evaluate(condition: dict, predictor: str, rows: list[dict], split_name: str) -> dict:
    triggers = []
    for row in rows:
        if not condition_matches(condition, row):
            continue
        predicted = predicted_combinations(predictor, row)
        hit = row["actual_combination"] in predicted
        triggers.append(
            {
                "issue": int(row["issue"]),
                "dataset_split": split_name,
                "predicted_combinations": predicted,
                "actual_combination": row["actual_combination"],
                "hit": hit,
            }
        )
    hits = sum(item["hit"] for item in triggers)
    return {
        "samples": len(rows),
        "triggers": len(triggers),
        "hits": hits,
        "misses": len(triggers) - hits,
        "accuracy": hits / len(triggers) if triggers else None,
        "records": triggers,
    }


def walk_forward(condition: dict, predictor: str, rows: list[dict]) -> dict:
    if len(rows) < 3:
        return {"folds": [], "triggers": 0, "hits": 0, "misses": 0, "accuracy": None}
    initial = max(2, len(rows) // 2)
    block = max(1, len(rows) // 5)
    folds = []
    position = initial
    while position < len(rows):
        test = rows[position : position + block]
        result = evaluate(condition, predictor, test, "walk_forward")
        folds.append(
            {
                "train_end_issue": int(rows[position - 1]["issue"]),
                "test_start_issue": int(test[0]["issue"]),
                "test_end_issue": int(test[-1]["issue"]),
                "triggers": result["triggers"],
                "hits": result["hits"],
                "misses": result["misses"],
            }
        )
        position += block
    triggers = sum(item["triggers"] for item in folds)
    hits = sum(item["hits"] for item in folds)
    return {
        "folds": folds,
        "triggers": triggers,
        "hits": hits,
        "misses": triggers - hits,
        "accuracy": hits / triggers if triggers else None,
    }


def _recent_accuracy(records: list[dict], count: int):
    selected = records[-count:]
    return sum(item["hit"] for item in selected) / len(selected) if selected else None


def score_strategy(condition: dict, predictor: str, train, validation, test, all_rows, config) -> dict:
    strategy_id, strategy_hash = strategy_identity(condition, predictor)
    parts = {
        "train": evaluate(condition, predictor, train, "train"),
        "validation": evaluate(condition, predictor, validation, "validation"),
        "test": evaluate(condition, predictor, test, "test"),
    }
    records = [record for name in ("train", "validation", "test") for record in parts[name]["records"]]
    hits = sum(item["hit"] for item in records)
    trigger_count = len(records)
    max_hits, max_misses = streaks([item["hit"] for item in records])
    wf = walk_forward(condition, predictor, all_rows)
    accuracies = [parts[name]["accuracy"] for name in parts if parts[name]["accuracy"] is not None]
    stability_gap = max(accuracies) - min(accuracies) if len(accuracies) >= 2 else None
    enough = (
        trigger_count >= config["minimum_candidate_samples"]
        and parts["validation"]["triggers"] >= config["minimum_validation_triggers"]
        and parts["test"]["triggers"] >= config["minimum_test_triggers"]
    )
    stable = (
        enough
        and parts["train"]["accuracy"] is not None
        and parts["validation"]["accuracy"] is not None
        and parts["test"]["accuracy"] is not None
        and abs(parts["train"]["accuracy"] - parts["validation"]["accuracy"])
        <= config["max_train_validation_gap"]
        and abs(parts["validation"]["accuracy"] - parts["test"]["accuracy"])
        <= config["max_validation_test_gap"]
    )
    accuracy = hits / trigger_count if trigger_count else None
    candidate = stable and accuracy is not None and accuracy >= 0.55 and (wf["accuracy"] or 0) >= 0.55
    reliable_65 = (
        candidate
        and accuracy >= config["reliable_accuracy_threshold"]
        and (wf["accuracy"] or 0) >= config["reliable_accuracy_threshold"]
        and (parts["test"]["accuracy"] or 0) >= config["reliable_accuracy_threshold"]
    )
    return {
        "strategy_id": strategy_id,
        "strategy_hash": strategy_hash,
        "condition": condition,
        "condition_count": len(condition.get("all", [condition])),
        "predictor": predictor,
        "status": "RESEARCH_ONLY" if candidate else "INSUFFICIENT_SAMPLE" if not enough else "REJECTED",
        "candidate": candidate,
        "reliable_65": reliable_65,
        "train": parts["train"],
        "validation": parts["validation"],
        "test": parts["test"],
        "trigger_count": trigger_count,
        "hit_count": hits,
        "miss_count": trigger_count - hits,
        "accuracy": accuracy,
        "walk_forward": wf,
        "max_consecutive_hits": max_hits,
        "max_consecutive_misses": max_misses,
        "recent_20_accuracy": _recent_accuracy(records, 20),
        "recent_50_accuracy": _recent_accuracy(records, 50),
        "recent_100_accuracy": _recent_accuracy(records, 100),
        "stability_gap": stability_gap,
        "trigger_records": records,
    }


def generate_strategies(train: list[dict], validation: list[dict], test: list[dict], config: dict) -> list[dict]:
    rows = train + validation + test
    singles = []
    for condition in generate_single_conditions(train):
        for predictor in PREDICTORS:
            singles.append(score_strategy(condition, predictor, train, validation, test, rows, config))

    exploratory_min = max(3, config["minimum_candidate_samples"] // 3)
    pair_sources = [
        result
        for result in singles
        if result["train"]["triggers"] >= exploratory_min
    ]
    pair_sources.sort(
        key=lambda result: (
            result["train"]["accuracy"] if result["train"]["accuracy"] is not None else -1,
            result["train"]["triggers"],
        ),
        reverse=True,
    )
    pair_conditions = []
    seen = set()
    for left, right in itertools.combinations(pair_sources[:40], 2):
        if left["predictor"] != right["predictor"]:
            continue
        left_condition = left["condition"]
        right_condition = right["condition"]
        if left_condition.get("field") == right_condition.get("field"):
            continue
        condition = {"all": sorted([left_condition, right_condition], key=canonical)}
        key = (left["predictor"], canonical(condition))
        if key in seen:
            continue
        seen.add(key)
        pair_conditions.append((condition, left["predictor"]))
        if len(pair_conditions) >= 500:
            break
    pairs = [
        score_strategy(condition, predictor, train, validation, test, rows, config)
        for condition, predictor in pair_conditions
    ]
    by_hash = {result["strategy_hash"]: result for result in singles + pairs}
    return list(by_hash.values())


def persist_run(connection, rows: list[dict], results: list[dict], config: dict) -> dict:
    started = datetime.now(timezone.utc).isoformat()
    dataset_sha = _sha(
        [
            {"issue": row["issue"], "source_sha256": row["source_sha256"], "analysis_sha256": row["analysis_sha256"]}
            for row in rows
        ]
    )
    config_sha = _sha(config)
    run_id = f"Research_{dataset_sha[:12]}_{config_sha[:8]}"
    candidates = [result for result in results if result["candidate"]]
    reliable = [result for result in candidates if result["reliable_65"]]
    completed = datetime.now(timezone.utc).isoformat()
    with connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO research_runs(
                run_id,started_at,completed_at,first_issue,last_issue,historical_samples,
                strategies_tested,candidate_count,reliable_65_count,dataset_sha256,config_sha256,status
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                run_id,
                started,
                completed,
                int(rows[0]["issue"]) if rows else None,
                int(rows[-1]["issue"]) if rows else None,
                len(rows),
                len(results),
                len(candidates),
                len(reliable),
                dataset_sha,
                config_sha,
                "COMPLETED",
            ),
        )
        existing = connection.execute("SELECT COUNT(*) FROM strategy_results WHERE run_id=?", (run_id,)).fetchone()[0]
        if not existing:
            for result in results:
                connection.execute(
                    """
                    INSERT INTO strategy_results(
                        run_id,strategy_id,strategy_hash,predictor,condition_json,condition_count,status,
                        train_samples,validation_samples,test_samples,trigger_count,hit_count,miss_count,
                        accuracy,validation_accuracy,test_accuracy,walk_forward_accuracy,
                        max_consecutive_hits,max_consecutive_misses,recent_20_accuracy,recent_50_accuracy,
                        recent_100_accuracy,stability_gap
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        run_id,
                        result["strategy_id"],
                        result["strategy_hash"],
                        result["predictor"],
                        canonical(result["condition"]),
                        result["condition_count"],
                        result["status"],
                        result["train"]["samples"],
                        result["validation"]["samples"],
                        result["test"]["samples"],
                        result["trigger_count"],
                        result["hit_count"],
                        result["miss_count"],
                        result["accuracy"],
                        result["validation"]["accuracy"],
                        result["test"]["accuracy"],
                        result["walk_forward"]["accuracy"],
                        result["max_consecutive_hits"],
                        result["max_consecutive_misses"],
                        result["recent_20_accuracy"],
                        result["recent_50_accuracy"],
                        result["recent_100_accuracy"],
                        result["stability_gap"],
                    ),
                )
                for trigger in result["trigger_records"]:
                    connection.execute(
                        "INSERT INTO strategy_triggers VALUES(?,?,?,?,?,?,?)",
                        (
                            run_id,
                            result["strategy_id"],
                            trigger["issue"],
                            trigger["dataset_split"],
                            canonical(trigger["predicted_combinations"]),
                            trigger["actual_combination"],
                            int(trigger["hit"]),
                        ),
                    )
        for result in candidates:
            connection.execute(
                "INSERT OR IGNORE INTO candidate_strategies VALUES(?,?,?,?,?,?,?,?)",
                (
                    result["strategy_id"],
                    result["strategy_hash"],
                    result["predictor"],
                    canonical(result["condition"]),
                    result["condition_count"],
                    run_id,
                    completed,
                    "RESEARCH_ONLY",
                ),
            )
            connection.execute(
                "INSERT OR IGNORE INTO candidate_evaluations VALUES(?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    result["strategy_id"],
                    result["trigger_count"],
                    result["hit_count"],
                    result["miss_count"],
                    result["accuracy"],
                    result["walk_forward"]["accuracy"],
                    result["max_consecutive_misses"],
                ),
            )
    return {
        "run_id": run_id,
        "historical_samples": len(rows),
        "strategies_tested": len(results),
        "candidate_strategies": len(candidates),
        "reliable_65_strategies": len(reliable),
        "reliable_65_status": "FOUND" if reliable else "NO_RELIABLE_65_STRATEGY_FOUND",
    }


def run_research(db_path: Path = DEFAULT_DB, config_path: Path = DEFAULT_CONFIG) -> dict:
    from vip100_v2_guard import ensure_v2_hash

    ensure_v2_hash("StrategyResearchEngine")
    config = read_json(config_path)
    connection = connect(db_path)
    try:
        rows = load_dataset(connection)
        train, validation, test = split_ordered(rows)
        results = generate_strategies(train, validation, test, config) if train else []
        summary = persist_run(connection, rows, results, config)
        summary["train_samples"] = len(train)
        summary["validation_samples"] = len(validation)
        summary["test_samples"] = len(test)
        REPORTS.mkdir(parents=True, exist_ok=True)
        report_path = REPORTS / "latest_research.json"
        temporary = report_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(report_path)
        return summary
    finally:
        connection.close()
