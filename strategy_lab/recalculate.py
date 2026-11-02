"""Audit and recalculate Strategy Lab derived observations for rule v2."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .rules import (
    DUAL_COMBINATION,
    STRATEGY_HIT_RULE_VERSION,
    evaluate_prediction,
    normalize_condition_type,
    normalize_prediction,
)
from .storage import DEFAULT_PATH


def _prediction_text(value: Any) -> Any:
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError):
            return value
        return decoded
    return value


def recalculate_history(path: str | Path = DEFAULT_PATH) -> dict[str, int]:
    """Recompute only hit/miss projections, never stored predictions/actuals.

    Unclassifiable legacy rows remain auditable as ``LEGACY_RULE`` and are not
    counted as participation.  The source databases are never opened here.
    """
    db_path = Path(path)
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    migrated = legacy = unresolved = 0
    try:
        conditions = connection.execute(
            "SELECT condition_id, condition_params FROM generated_conditions"
        ).fetchall()
        for condition in conditions:
            condition_id = str(condition["condition_id"])
            params = json.loads(condition["condition_params"] or "{}")
            kind = normalize_condition_type(params.get("condition_type"))
            observations = connection.execute(
                """SELECT observation_id, issue_no, prediction, actual, outcome, created_at
                   FROM condition_observations WHERE condition_id=? ORDER BY observation_id""",
                (condition_id,),
            ).fetchall()
            if not kind:
                # Legacy observations are frozen.  They remain auditable in
                # their original storage and are never reclassified or
                # rewritten by a newer Strategy Lab rule.
                legacy += len(observations)
                continue
            rewritten: list[tuple[str, str, str, str, int]] = []
            typed_rows = 0
            for row in observations:
                original_prediction = _prediction_text(row["prediction"])
                actual = str(row["actual"] or "")
                prediction = normalize_prediction(kind, original_prediction) if kind else None
                hit = evaluate_prediction(kind, prediction, actual) if prediction else None
                if hit is None:
                    outcome = "LEGACY_RULE"
                    unresolved += 1
                else:
                    outcome = "命中" if hit else "错误"
                    typed_rows += 1
                rewritten.append((str(row["issue_no"]), str(row["prediction"] or ""), actual, outcome, str(row["created_at"] or "")))
            if typed_rows:
                migrated += typed_rows
            elif observations:
                legacy += len(observations)
            params["rule_version"] = STRATEGY_HIT_RULE_VERSION
            connection.execute(
                "UPDATE generated_conditions SET condition_params=?, updated_at=updated_at WHERE condition_id=?",
                (json.dumps(params, ensure_ascii=False, sort_keys=True), condition_id),
            )
            connection.execute("DELETE FROM condition_observations WHERE condition_id=?", (condition_id,))
            connection.executemany(
                """INSERT INTO condition_observations
                (condition_id, issue_no, prediction, actual, outcome, created_at)
                VALUES (?, ?, ?, ?, ?, ?)""",
                [(condition_id, issue, prediction, actual, outcome, created_at) for issue, prediction, actual, outcome, created_at in rewritten],
            )
        orphan_rows = connection.execute(
            "SELECT COUNT(*) FROM condition_observations WHERE condition_id NOT IN (SELECT condition_id FROM generated_conditions)"
        ).fetchone()[0]
        if orphan_rows:
            legacy += int(orphan_rows)
            unresolved += int(orphan_rows)
        connection.commit()
    finally:
        connection.close()
    return {
        "rule_version": STRATEGY_HIT_RULE_VERSION,
        "migrated_record_count": migrated,
        "legacy_record_count": legacy,
        "unresolved_legacy_count": unresolved,
    }


__all__ = ["recalculate_history"]
