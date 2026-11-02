from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

from .features import COMBINATIONS, aggregate_predictions, labels
from .storage import connect, insert_exact


RESEARCH_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = RESEARCH_ROOT.parent
CONTINUOUS = PROJECT_ROOT / "data" / "vip100_v2_continuous"
EVIDENCE = PROJECT_ROOT / "data" / "supplemental_forward_v2"
DEFAULT_DB = RESEARCH_ROOT / "data" / "strategy_research.sqlite3"


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_actual(number: str) -> tuple[int, str, str, str]:
    match = re.fullmatch(r"([0-9])\+([0-9])\+([0-9])=([0-9]+)", number)
    if not match:
        raise ValueError(f"invalid actual result: {number}")
    values = [int(value) for value in match.groups()]
    if sum(values[:3]) != values[3]:
        raise ValueError(f"inconsistent actual result: {number}")
    size, parity, combination = labels(values[3])
    return values[3], size, parity, combination


def ingest_period(connection, period_path: Path) -> bool:
    period = read_json(period_path)
    status = period.get("validation_status")
    if status not in {"PASS", "FAIL"}:
        return False
    issue = str(period["issue"])
    local_path = EVIDENCE / "local_snapshots" / f"{issue}.json"
    le28_path = EVIDENCE / "le28_snapshots" / f"{issue}.json"
    local = read_json(local_path)
    le28 = read_json(le28_path)
    rows = local.get("records", [])
    answers = le28.get("answers", [])
    if len(rows) != 100 or len(answers) != 100:
        raise ValueError("valid historical period must contain 100 local and Le28 rows")
    answer_by_id = {row["algorithm_id"]: row for row in answers}
    if len(answer_by_id) != 100:
        raise ValueError("duplicate Le28 algorithm identity")
    outcome = period["outcome"]
    actual_sum, actual_size, actual_parity, actual_combo = parse_actual(outcome["number"])
    source_sha = hashlib.sha256(
        (file_sha256(period_path) + file_sha256(local_path) + file_sha256(le28_path)).encode("ascii")
    ).hexdigest()
    # Keep idempotent imports byte-stable; the evidence timestamp is immutable.
    inserted_at = str(period["timestamp"])
    predictions = [row["local_prediction"] for row in rows]
    analysis = aggregate_predictions(predictions)

    with connection:
        inserted = insert_exact(
            connection,
            "raw_periods",
            {"issue": int(issue)},
            {
                "timestamp": outcome["draw_time"],
                "actual_result": outcome["number"],
                "actual_sum": actual_sum,
                "actual_big_small": actual_size,
                "actual_odd_even": actual_parity,
                "actual_combination": actual_combo,
                "validation_status": status,
                "algorithm_set_sha256": period["algorithm_set_sha256"],
                "source_sha256": source_sha,
                "inserted_at": inserted_at,
            },
        )
        for position, row in enumerate(rows, start=1):
            answer = answer_by_id.get(row["algorithm_id"])
            if answer is None or answer["formulaText"] != row["formulaText"]:
                raise ValueError("local/Le28 algorithm identity mismatch")
            insert_exact(
                connection,
                "raw_predictions",
                {"issue": int(issue), "algorithm_id": row["algorithm_id"]},
                {
                    "position": position,
                    "formula": row["formulaText"],
                    "prediction": row["local_prediction"],
                    "le28_prediction": answer["prediction"],
                    "hit": int(row["local_prediction"] == actual_sum),
                    "le28_match": int(row["local_prediction"] == answer["prediction"]),
                },
            )
        insert_exact(
            connection,
            "analysis_periods",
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
            | {"created_at": inserted_at},
        )
        for combination in COMBINATIONS:
            insert_exact(
                connection,
                "analysis_combo_counts",
                {"issue": int(issue), "combination": combination},
                {
                    "count": analysis["combo_counts"][combination],
                    "low_rank": analysis["low_order"].index(combination) + 1,
                    "high_rank": analysis["high_order"].index(combination) + 1,
                },
            )
    return inserted


def ingest_all(db_path: Path = DEFAULT_DB) -> dict:
    connection = connect(db_path)
    try:
        inserted = 0
        eligible = 0
        for path in sorted((CONTINUOUS / "periods").glob("*.json"), key=lambda item: int(item.stem)):
            value = read_json(path)
            if value.get("validation_status") not in {"PASS", "FAIL"}:
                continue
            eligible += 1
            inserted += int(ingest_period(connection, path))
        periods = connection.execute("SELECT COUNT(*) FROM raw_periods").fetchone()[0]
        predictions = connection.execute("SELECT COUNT(*) FROM raw_predictions").fetchone()[0]
        analyzed = connection.execute("SELECT COUNT(*) FROM analysis_periods").fetchone()[0]
        return {
            "database": str(db_path.resolve()),
            "eligible_periods": eligible,
            "inserted_periods": inserted,
            "historical_samples": periods,
            "prediction_rows": predictions,
            "analysis_rows": analyzed,
        }
    finally:
        connection.close()
