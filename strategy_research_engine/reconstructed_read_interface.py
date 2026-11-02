from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Iterator


INTERFACE_NAME = "STRATEGY_RECONSTRUCTED_READ_INTERFACE"


class StrategyReconstructedReadInterface:
    """Read-only StrategyResearchEngine boundary for reconstructed VIP100 data."""

    def __init__(self, database_path: Path):
        self.database_path = Path(database_path)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        path = self.database_path.resolve().as_posix()
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        try:
            yield connection
        finally:
            connection.close()

    def batches(self, source_type: str = "RECONSTRUCTED"):
        with self._connection() as connection:
            runs = connection.execute(
                """SELECT * FROM vip100_reconstructed_runs
                   WHERE source_type=? ORDER BY target_issue""",
                (str(source_type),),
            ).fetchall()
            for run in runs:
                predictions = connection.execute(
                    """SELECT algorithm_id, algorithm_order, combination
                       FROM vip100_reconstructed_predictions
                       WHERE target_issue=? AND source_type=?
                       ORDER BY algorithm_order""",
                    (int(run["target_issue"]), str(source_type)),
                ).fetchall()
                yield dict(run), tuple(dict(row) for row in predictions)

    def bulk_rows(
        self, source_type: str = "RECONSTRUCTED"
    ) -> tuple[tuple[dict, ...], tuple[dict, ...]]:
        """Read all runs and predictions with two ordered, read-only queries."""

        with self._connection() as connection:
            runs = connection.execute(
                """SELECT * FROM vip100_reconstructed_runs
                   WHERE source_type=? ORDER BY target_issue""",
                (str(source_type),),
            ).fetchall()
            predictions = connection.execute(
                """SELECT target_issue, algorithm_id, algorithm_order, combination
                   FROM vip100_reconstructed_predictions
                   WHERE source_type=?
                   ORDER BY target_issue, algorithm_order""",
                (str(source_type),),
            ).fetchall()
        return (
            tuple(dict(row) for row in runs),
            tuple(dict(row) for row in predictions),
        )
