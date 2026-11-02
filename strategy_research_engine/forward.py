from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path

from .conditions import canonical, condition_matches, predicted_combinations, strategy_identity
from .history import DEFAULT_DB
from .research import load_dataset, streaks
from .storage import connect


def freeze_candidates(connection) -> int:
    dataset = load_dataset(connection)
    latest = max((int(row["issue"]) for row in dataset), default=0)
    candidates = connection.execute(
        "SELECT * FROM candidate_strategies WHERE status='RESEARCH_ONLY' ORDER BY strategy_id"
    ).fetchall()
    inserted = 0
    with connection:
        for source in candidates:
            condition = json.loads(source["condition_json"])
            expected_id, expected_hash = strategy_identity(condition, source["predictor"])
            if expected_id != source["strategy_id"] or expected_hash != source["strategy_hash"]:
                raise ValueError("candidate strategy identity/hash mismatch")
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO forward_strategies(
                    strategy_id,strategy_hash,predictor,condition_json,frozen_at,frozen_after_issue,status
                ) VALUES(?,?,?,?,?,?,?)
                """,
                (
                    source["strategy_id"],
                    source["strategy_hash"],
                    source["predictor"],
                    source["condition_json"],
                    datetime.now(timezone.utc).isoformat(),
                    latest,
                    "RESEARCH_ONLY",
                ),
            )
            inserted += cursor.rowcount
    return inserted


def make_forward_record(strategy: dict, row: dict, *, evaluated_at: str | None = None) -> dict:
    condition = json.loads(strategy["condition_json"]) if isinstance(strategy["condition_json"], str) else strategy["condition_json"]
    expected_id, expected_hash = strategy_identity(condition, strategy["predictor"])
    if expected_id != strategy["strategy_id"] or expected_hash != strategy["strategy_hash"]:
        raise ValueError("frozen strategy identity/hash mismatch")
    if int(row["issue"]) <= int(strategy["frozen_after_issue"]):
        raise ValueError("forward data must be after the strategy freeze boundary")
    triggered = condition_matches(condition, row)
    predicted = predicted_combinations(strategy["predictor"], row) if triggered else []
    hit = int(row["actual_combination"] in predicted) if triggered else None
    return {
        "strategy_id": strategy["strategy_id"],
        "issue": int(row["issue"]),
        "evaluated_at": evaluated_at or datetime.now(timezone.utc).isoformat(),
        "triggered": int(triggered),
        "predicted_combinations": canonical(predicted),
        "actual_combination": row["actual_combination"],
        "hit": hit,
    }


def process_forward(connection) -> int:
    dataset = load_dataset(connection)
    strategies = [dict(row) for row in connection.execute("SELECT * FROM forward_strategies ORDER BY strategy_id")]
    inserted = 0
    with connection:
        for strategy in strategies:
            for row in dataset:
                if int(row["issue"]) <= int(strategy["frozen_after_issue"]):
                    continue
                exists = connection.execute(
                    "SELECT 1 FROM forward_evaluations WHERE strategy_id=? AND issue=?",
                    (strategy["strategy_id"], int(row["issue"])),
                ).fetchone()
                if exists:
                    continue
                record = make_forward_record(strategy, row)
                connection.execute(
                    """
                    INSERT INTO forward_evaluations(
                        strategy_id,issue,evaluated_at,triggered,predicted_combinations,actual_combination,hit
                    ) VALUES(?,?,?,?,?,?,?)
                    """,
                    tuple(record[column] for column in (
                        "strategy_id","issue","evaluated_at","triggered","predicted_combinations","actual_combination","hit"
                    )),
                )
                inserted += 1
    return inserted


def forward_summaries(connection) -> list[dict]:
    output = []
    strategies = connection.execute("SELECT * FROM forward_strategies ORDER BY strategy_id").fetchall()
    for strategy in strategies:
        rows = connection.execute(
            "SELECT * FROM forward_evaluations WHERE strategy_id=? AND triggered=1 ORDER BY issue",
            (strategy["strategy_id"],),
        ).fetchall()
        values = [bool(row["hit"]) for row in rows]
        hits = sum(values)
        _max_hits, max_misses = streaks(values)
        output.append(
            {
                "strategy_id": strategy["strategy_id"],
                "strategy_hash": strategy["strategy_hash"],
                "status": strategy["status"],
                "forward_samples": len(rows),
                "forward_hits": hits,
                "forward_misses": len(rows) - hits,
                "forward_accuracy": hits / len(rows) if rows else None,
                "max_consecutive_misses": max_misses,
            }
        )
    return output


def run_forward(db_path: Path = DEFAULT_DB) -> dict:
    from vip100_v2_guard import ensure_v2_hash

    ensure_v2_hash("StrategyResearchEngine.forward")
    connection = connect(db_path)
    try:
        frozen = freeze_candidates(connection)
        evaluated = process_forward(connection)
        summaries = forward_summaries(connection)
        return {
            "frozen_new_strategies": frozen,
            "forward_evaluations_added": evaluated,
            "forward_strategies": len(summaries),
            "strategies": summaries,
        }
    finally:
        connection.close()
