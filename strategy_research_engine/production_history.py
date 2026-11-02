from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path

from .features import COMBINATIONS, aggregate_predictions, labels
from .history import DEFAULT_DB, parse_actual
from .storage import connect, insert_exact


EXPECTED_HASH = "ceac161e70735b8319be5f1b5748db520a3c86a86842f54b1550bf82f921b067"
SOURCE = "VIP100_LOCAL_V2"


def single_combination_hit(prediction: int, actual_combo: str) -> int:
    """Settle an original VIP100 value without changing the formula output."""
    opposites = {"大单": "小双", "大双": "小单", "小单": "大双", "小双": "大单"}
    if not 0 <= prediction <= 27 or actual_combo not in opposites:
        raise ValueError("invalid VIP100 settlement input")
    return int(labels(prediction)[2] != opposites[actual_combo])


def read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def validate_prediction_document(document: dict, issue: str) -> list[dict]:
    if str(document.get("issue")) != issue:
        raise ValueError("production prediction issue mismatch")
    if document.get("source") != SOURCE:
        raise ValueError("production prediction source is not VIP100_LOCAL_V2")
    if document.get("algorithm_hash") != EXPECTED_HASH:
        raise ValueError("production prediction algorithm hash mismatch")
    rows = document.get("records")
    if document.get("prediction_count") != 100 or not isinstance(rows, list) or len(rows) != 100:
        raise ValueError("production prediction count must be exactly 100")
    identities = [(row.get("algorithm_id"), row.get("formulaText")) for row in rows]
    if len(set(identities)) != 100 or any(not left or not right for left, right in identities):
        raise ValueError("production prediction identities must be complete and unique")
    if [str(value) for value in document.get("history_issues", [])] != [
        str(int(issue) - offset) for offset in range(1, 8)
    ]:
        raise ValueError("production prediction history must be target N-1 through N-7")
    return rows


def ingest_production_period(
    prediction_path: Path,
    outcome_path: Path,
    db_path: Path = DEFAULT_DB,
) -> dict:
    prediction = read_json(prediction_path)
    outcome = read_json(outcome_path)
    issue = str(prediction.get("issue"))
    rows = validate_prediction_document(prediction, issue)
    if str(outcome.get("issue")) != issue:
        raise ValueError("production outcome issue mismatch")
    if outcome.get("source") != "YU28":
        raise ValueError("production outcome must come from YU28")
    if parse_time(prediction["generated_at"]) >= parse_time(outcome["draw_time"]):
        raise ValueError("production prediction was not generated before draw")

    actual_sum, actual_size, actual_parity, actual_combo = parse_actual(outcome["number"])
    analysis = aggregate_predictions([int(row["local_prediction"]) for row in rows])
    connection = connect(db_path)
    try:
        with connection:
            inserted = insert_exact(
                connection,
                "production_periods",
                {"issue": int(issue)},
                {
                    "timestamp": outcome["draw_time"],
                    "actual_result": outcome["number"],
                    "actual_sum": actual_sum,
                    "actual_big_small": actual_size,
                    "actual_odd_even": actual_parity,
                    "actual_combination": actual_combo,
                    "generated_at": prediction["generated_at"],
                    "engine_version": prediction["engine_version"],
                    "algorithm_set_sha256": prediction["algorithm_hash"],
                    "prediction_count": prediction["prediction_count"],
                    "source": SOURCE,
                    "prediction_sha256": file_sha256(prediction_path),
                    "outcome_sha256": file_sha256(outcome_path),
                    "inserted_at": outcome["recorded_at"],
                },
            )
            for position, row in enumerate(rows, start=1):
                prediction_value = int(row["local_prediction"])
                hit = single_combination_hit(prediction_value, actual_combo)
                if not inserted:
                    previous = connection.execute(
                        "SELECT hit FROM production_predictions WHERE issue=? AND algorithm_id=?",
                        (int(issue), row["algorithm_id"]),
                    ).fetchone()
                    # Re-imports must preserve immutable historical evidence.
                    # All remaining fields are still checked by insert_exact.
                    if previous is not None:
                        hit = previous["hit"]
                insert_exact(
                    connection,
                    "production_predictions",
                    {"issue": int(issue), "algorithm_id": row["algorithm_id"]},
                    {
                        "position": position,
                        "formula": row["formulaText"],
                        "prediction": prediction_value,
                        "hit": hit,
                        "source": SOURCE,
                    },
                )
            insert_exact(
                connection,
                "production_analysis_periods",
                {"issue": int(issue)},
                {
                    key: analysis[key]
                    for key in (
                        "big_odd_count",
                        "big_even_count",
                        "small_odd_count",
                        "small_even_count",
                        "big_count",
                        "small_count",
                        "odd_count",
                        "even_count",
                        "minimum_count",
                        "maximum_count",
                        "max_min_spread",
                        "lowest_combination",
                        "second_lowest_combination",
                        "highest_combination",
                        "second_highest_combination",
                        "lowest_is_unique",
                        "highest_is_unique",
                        "lowest_gap",
                        "highest_gap",
                        "four_combo_concentration",
                        "prediction_concentration",
                        "prediction_dispersion",
                        "prediction_stddev",
                        "analysis_sha256",
                    )
                }
                | {"created_at": outcome["recorded_at"]},
            )
            for combination in COMBINATIONS:
                insert_exact(
                    connection,
                    "production_analysis_combo_counts",
                    {"issue": int(issue), "combination": combination},
                    {
                        "count": analysis["combo_counts"][combination],
                        "low_rank": analysis["low_order"].index(combination) + 1,
                        "high_rank": analysis["high_order"].index(combination) + 1,
                    },
                )
            from .current_predictions import settle_strategy_predictions

            settled_predictions = settle_strategy_predictions(
                connection,
                int(issue),
                actual_combo,
                str(outcome["recorded_at"]),
            )
        return {
            "issue": issue,
            "inserted": inserted,
            "prediction_count": len(rows),
            "strategy_predictions_settled": settled_predictions,
            "source": SOURCE,
        }
    finally:
        connection.close()


def record_audit(audit: dict, db_path: Path = DEFAULT_DB) -> bool:
    connection = connect(db_path)
    try:
        with connection:
            return insert_exact(
                connection,
                "production_audits",
                {"issue": int(audit["issue"])},
                {
                    "local_count": int(audit["local_count"]),
                    "reference_count": int(audit["reference_count"]),
                    "match_count": int(audit["match"]),
                    "mismatch_count": int(audit["mismatch"]),
                    "capture_stable": int(bool(audit["capture_stable"])),
                    "status": audit["status"],
                    "audited_at": audit["timestamp"],
                    "evidence_sha256": audit.get("evidence_sha256"),
                },
            )
    finally:
        connection.close()


def record_audit_correction(correction: dict, db_path: Path = DEFAULT_DB) -> bool:
    connection = connect(db_path)
    try:
        with connection:
            return insert_exact(
                connection,
                "production_audit_corrections",
                {"issue": int(correction["issue"])},
                {
                    "original_status": correction["original_status"],
                    "corrected_status": correction["corrected_status"],
                    "corrected_capture_stable": int(correction["corrected_capture_stable"]),
                    "reason": correction["reason"],
                    "corrected_at": correction["corrected_at"],
                    "evidence_sha256": correction["evidence_sha256"],
                },
            )
    finally:
        connection.close()
