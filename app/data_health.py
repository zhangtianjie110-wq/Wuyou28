"""Read-only health checks for the local Wuyou28 runtime database."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .backup import database_integrity


class DataHealthChecker:
    """Inspect counts and continuity without creating or changing records."""

    def __init__(self, database_path: str | Path):
        self.database_path = Path(database_path)

    def check(self) -> dict[str, Any]:
        path = self.database_path
        base: dict[str, Any] = {
            "database_path": str(path.resolve()),
            "database_status": "OFFLINE" if not path.is_file() else "ERROR",
            "integrity_ok": False,
            "draw_count": 0,
            "latest_issue": None,
            "missing_count": 0,
            "duplicate_count": 0,
            "last_updated": None,
            "prediction_count": 0,
            "experiment_count": 0,
            "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "errors": [],
        }
        if not path.is_file():
            return base
        try:
            base["integrity_ok"] = database_integrity(path)
            connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
            connection.row_factory = sqlite3.Row
            try:
                tables = {
                    str(row[0])
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                if "yu28_draws" not in tables:
                    raise sqlite3.DatabaseError("yu28_draws 表不存在")
                draw_count, distinct_count = connection.execute(
                    "SELECT COUNT(*), COUNT(DISTINCT nbr) FROM yu28_draws"
                ).fetchone()
                minimum, maximum = connection.execute(
                    "SELECT MIN(CAST(nbr AS INTEGER)), MAX(CAST(nbr AS INTEGER)) "
                    "FROM yu28_draws WHERE nbr GLOB '[0-9]*'"
                ).fetchone()
                duplicate_count = connection.execute(
                    "SELECT COALESCE(SUM(total - 1), 0) FROM ("
                    "SELECT COUNT(*) AS total FROM yu28_draws GROUP BY nbr HAVING COUNT(*) > 1)"
                ).fetchone()[0]
                latest_row = connection.execute(
                    "SELECT nbr FROM yu28_draws WHERE nbr GLOB '[0-9]*' "
                    "ORDER BY CAST(nbr AS INTEGER) DESC LIMIT 1"
                ).fetchone()
                last_row = connection.execute(
                    "SELECT MAX(CASE WHEN created_at > draw_time THEN created_at ELSE draw_time END) "
                    "FROM yu28_draws"
                ).fetchone()
                base["draw_count"] = int(draw_count or 0)
                base["duplicate_count"] = int(duplicate_count or 0)
                base["latest_issue"] = str(latest_row[0]) if latest_row else None
                if minimum is not None and maximum is not None:
                    base["missing_count"] = max(
                        0, int(maximum) - int(minimum) + 1 - int(distinct_count or 0)
                    )
                base["last_updated"] = str(last_row[0]) if last_row and last_row[0] else None
                if "predictions" in tables:
                    base["prediction_count"] = int(
                        connection.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]
                    )
                if "backtest_runs" in tables:
                    base["experiment_count"] = int(
                        connection.execute("SELECT COUNT(*) FROM backtest_runs").fetchone()[0]
                    )
                base["database_status"] = "ONLINE" if base["integrity_ok"] else "ERROR"
            finally:
                connection.close()
        except Exception as exc:
            base["errors"] = [f"{type(exc).__name__}: {exc}"]
            base["database_status"] = "ERROR"
        return base


def check_data_health(database_path: str | Path) -> dict[str, Any]:
    return DataHealthChecker(database_path).check()


__all__ = ["DataHealthChecker", "check_data_health"]
