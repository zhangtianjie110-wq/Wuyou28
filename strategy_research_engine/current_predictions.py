"""Immutable pre-draw predictions for frozen StrategyResearchEngine rules."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
from typing import Any

from .conditions import canonical, condition_matches, predicted_combinations, strategy_identity
from .features import aggregate_predictions
from .history import DEFAULT_DB
from .research import load_dataset
from .storage import connect, insert_exact


EXPECTED_ALGORITHM_HASH = "ceac161e70735b8319be5f1b5748db520a3c86a86842f54b1550bf82f921b067"
PREDICTION_STATUSES = {
    "READY",
    "NOT_TRIGGERED",
    "WAITING_DATA",
    "INVALID_INPUT",
    "MISSED_FORWARD",
}
PREDICTION_SOURCES = {"FORWARD", "RECONSTRUCTED"}


def _parse_time(value: object) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def _rule_version(rule_hash: str) -> str:
    return f"v1-{rule_hash[:12]}"


def _frozen_strategies(connection) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in connection.execute(
            "SELECT * FROM forward_strategies ORDER BY strategy_id"
        )
    ]


def _base_record(strategy: dict[str, Any], target_issue: int, generated_at: str, source: str) -> dict[str, Any]:
    rule_hash = str(strategy["strategy_hash"])
    strategy_id = str(strategy["strategy_id"])
    return {
        "strategy_id": strategy_id,
        "strategy_name": str(strategy.get("strategy_name") or strategy_id),
        "strategy_version": str(strategy.get("strategy_version") or _rule_version(rule_hash)),
        "rule_hash": rule_hash,
        "target_issue": str(target_issue),
        "triggered": False,
        "current_prediction": None,
        "prediction_status": "WAITING_DATA",
        "generated_at": generated_at,
        "source": source,
    }


def _status_records(strategies, target_issue: int, generated_at: str, source: str, status: str):
    values = []
    for strategy in strategies:
        record = _base_record(strategy, target_issue, generated_at, source)
        record["prediction_status"] = status
        values.append(record)
    return values


def _validate_batch(document: dict[str, Any]) -> tuple[int, list[dict[str, Any]], str]:
    issue_text = str(document.get("issue") or "")
    if not issue_text.isdigit():
        raise ValueError("invalid target issue")
    target_issue = int(issue_text)
    rows = document.get("records")
    if (
        document.get("source") != "VIP100_LOCAL_V2"
        or document.get("algorithm_hash") != EXPECTED_ALGORITHM_HASH
        or document.get("prediction_count") != 100
        or not isinstance(rows, list)
        or len(rows) != 100
    ):
        raise ValueError("VIP100 current input must be formal 100/100")
    identities = [str(row.get("algorithm_id") or "") for row in rows]
    if len(set(identities)) != 100 or any(not value for value in identities):
        raise ValueError("VIP100 current input identities are incomplete")
    if any(row.get("source") != "VIP100_LOCAL_V2" for row in rows):
        raise ValueError("VIP100 current input source is incomplete")
    predictions = [row.get("local_prediction") for row in rows]
    if any(isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 27 for value in predictions):
        raise ValueError("VIP100 current input contains invalid predictions")
    required_history = [str(target_issue - offset) for offset in range(1, 8)]
    if [str(value) for value in document.get("history_issues", [])] != required_history:
        raise ValueError("VIP100 current input is not target N-1 through N-7")
    generated_at = str(document.get("generated_at") or "")
    _parse_time(generated_at)
    return target_issue, rows, generated_at


def _current_feature_row(connection, target_issue: int, predictions: list[int]) -> dict[str, Any]:
    dataset = load_dataset(connection)
    if any(int(row["issue"]) >= target_issue for row in dataset):
        raise ValueError("current or future outcome exists for target issue")
    history = sorted(dataset, key=lambda row: int(row["issue"]))
    row = {"issue": target_issue, **aggregate_predictions(predictions)}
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
    return row


def record_current_predictions(
    document: dict[str, Any],
    db_path: Path = DEFAULT_DB,
    *,
    source: str = "FORWARD",
    draw_result_available_at: str | None = None,
) -> list[dict[str, Any]]:
    """Persist one immutable status for every frozen rule without using target outcomes."""
    if source not in PREDICTION_SOURCES:
        raise ValueError(f"unsupported prediction source: {source}")
    connection = connect(db_path)
    try:
        strategies = _frozen_strategies(connection)
        fallback_time = str(document.get("generated_at") or datetime.now().astimezone().isoformat())
        issue_value = str(document.get("issue") or "0")
        target_issue = int(issue_value) if issue_value.isdigit() else 0
        try:
            target_issue, rows, generated_at = _validate_batch(document)
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return _status_records(strategies, target_issue, fallback_time, source, "WAITING_DATA")

        if draw_result_available_at and _parse_time(generated_at) >= _parse_time(draw_result_available_at):
            records = _status_records(strategies, target_issue, generated_at, source, "MISSED_FORWARD")
        else:
            try:
                feature_row = _current_feature_row(
                    connection,
                    target_issue,
                    [int(row["local_prediction"]) for row in rows],
                )
            except (KeyError, TypeError, ValueError):
                records = _status_records(strategies, target_issue, generated_at, source, "INVALID_INPUT")
            else:
                records = []
                for strategy in strategies:
                    record = _base_record(strategy, target_issue, generated_at, source)
                    condition = json.loads(str(strategy["condition_json"]))
                    identity, rule_hash = strategy_identity(condition, str(strategy["predictor"]))
                    if identity != strategy["strategy_id"] or rule_hash != strategy["strategy_hash"]:
                        record["prediction_status"] = "INVALID_INPUT"
                    elif condition_matches(condition, feature_row):
                        record["triggered"] = True
                        record["current_prediction"] = predicted_combinations(
                            str(strategy["predictor"]), feature_row
                        )
                        record["prediction_status"] = "READY"
                    else:
                        record["prediction_status"] = "NOT_TRIGGERED"
                    records.append(record)

        prediction_sha256 = hashlib.sha256(
            canonical(document).encode("utf-8")
        ).hexdigest()
        with connection:
            for strategy, record in zip(strategies, records):
                insert_exact(
                    connection,
                    "strategy_rule_versions",
                    {
                        "strategy_id": record["strategy_id"],
                        "strategy_version": record["strategy_version"],
                    },
                    {
                        "strategy_name": record["strategy_name"],
                        "rule_hash": record["rule_hash"],
                        "predictor": str(strategy["predictor"]),
                        "condition_json": str(strategy["condition_json"]),
                        "frozen_at": str(strategy["frozen_at"]),
                    },
                )
                insert_exact(
                    connection,
                    "strategy_prediction_history",
                    {
                        "target_issue": target_issue,
                        "strategy_id": record["strategy_id"],
                        "strategy_version": record["strategy_version"],
                        "source": source,
                    },
                    {
                        "strategy_name": record["strategy_name"],
                        "rule_hash": record["rule_hash"],
                        "triggered": int(record["triggered"]),
                        "current_prediction": (
                            canonical(record["current_prediction"])
                            if record["current_prediction"] is not None
                            else None
                        ),
                        "prediction_status": record["prediction_status"],
                        "generated_at": generated_at,
                        "vip100_source": str(document["source"]),
                        "vip100_prediction_sha256": prediction_sha256,
                    },
                )
        return records
    finally:
        connection.close()


def settle_strategy_predictions(
    connection,
    target_issue: int,
    actual_result: str,
    settled_at: str,
) -> int:
    """Attach outcomes only after prediction records are frozen; never recompute them."""
    rows = connection.execute(
        """SELECT * FROM strategy_prediction_history
           WHERE target_issue=? AND source='FORWARD' ORDER BY strategy_id""",
        (int(target_issue),),
    ).fetchall()
    inserted = 0
    for row in rows:
        status = str(row["prediction_status"])
        if status == "READY":
            prediction = json.loads(str(row["current_prediction"]))
            validation_status = "PASS" if actual_result in prediction else "FAIL"
        elif status == "NOT_TRIGGERED":
            validation_status = "NOT_TRIGGERED"
        elif status == "MISSED_FORWARD":
            validation_status = "MISSED_FORWARD"
        else:
            validation_status = "INVALID_INPUT"
        inserted += int(
            insert_exact(
                connection,
                "strategy_prediction_settlements",
                {
                    "target_issue": int(target_issue),
                    "strategy_id": str(row["strategy_id"]),
                    "strategy_version": str(row["strategy_version"]),
                    "source": "FORWARD",
                },
                {
                    "actual_result": actual_result,
                    "validation_status": validation_status,
                    "settled_at": settled_at,
                },
            )
        )
    return inserted
