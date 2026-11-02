from __future__ import annotations

from pathlib import Path
from threading import RLock
import logging

from .health import freshness, read_json_object, readonly_sqlite
from .models import Vip100Batch, Vip100Prediction
from ..stats import normalize_buy_groups, evaluate_combo_prediction


class Vip100Repository:
    """Read immutable LOCAL_V2 production batches and their settled hits."""

    def __init__(self, production_dir: Path, hash_status_path: Path, strategy_db: Path,
                 *, draw_db: Path | None = None):
        self.production_dir = Path(production_dir)
        self.hash_status_path = Path(hash_status_path)
        self.strategy_db = Path(strategy_db)
        self.draw_db = Path(draw_db) if draw_db is not None else None
        self._issue_cache_lock = RLock()
        self._issue_cache_signature: tuple[int, int] | None = None
        self._issue_cache: tuple[str, ...] = ()

    @property
    def predictions_dir(self) -> Path:
        return self.production_dir / "predictions"

    def latest_issue(self) -> str | None:
        issues = self.list_issues(limit=1)
        return issues[0] if issues else None

    def list_issues(self, limit: int = 200) -> list[str]:
        """Return available immutable production batches, newest first."""
        if limit <= 0 or not self.predictions_dir.is_dir():
            return []
        stat = self.predictions_dir.stat()
        signature = (stat.st_mtime_ns, stat.st_size)
        with self._issue_cache_lock:
            if signature != self._issue_cache_signature:
                issues = [
                    item.stem
                    for item in self.predictions_dir.glob("*.json")
                    if item.is_file() and item.stem.isdigit()
                ]
                self._issue_cache = tuple(sorted(issues, key=int, reverse=True))
                self._issue_cache_signature = signature
            return list(self._issue_cache[:limit])

    def prediction_paths(self, limit: int = 200) -> tuple[Path, ...]:
        """Return cached immutable batch paths in newest-first order."""
        return tuple(
            self.predictions_dir / f"{issue}.json"
            for issue in self.list_issues(limit)
        )

    def _settlement(self, issue: str) -> str | None:
        return self._settlements((str(issue),)).get(str(issue))

    def _settlements(self, issues) -> dict[str, str]:
        requested = tuple(dict.fromkeys(str(issue) for issue in issues))
        if not requested:
            return {}
        # The official draw database is authoritative and uses WAL. Reading
        # settlements through the optional research writer caused lock waits
        # once per issue, even though every immutable prediction was available.
        path = self.draw_db if self.draw_db is not None else self.strategy_db
        if not path.is_file():
            return {}
        placeholders = ",".join("?" for _ in requested)
        with readonly_sqlite(path) as connection:
            if self.draw_db is not None:
                rows = connection.execute(
                    f"SELECT nbr, number FROM yu28_draws WHERE nbr IN ({placeholders})",
                    requested,
                ).fetchall()
            else:
                rows = connection.execute(
                    f"SELECT issue, actual_result FROM production_periods WHERE issue IN ({placeholders})",
                    tuple(int(issue) for issue in requested),
                ).fetchall()
        return {str(row[0]): str(row[1]) for row in rows if row[1] is not None}

    def get(self, issue: str | int) -> Vip100Batch | None:
        path = self.predictions_dir / f"{issue}.json"
        if not path.is_file():
            return None
        return self._get_batch(issue, self._settlement(str(issue)))

    def get_many(self, issues) -> tuple[Vip100Batch, ...]:
        """Read a bounded set of immutable batches with one settlement query."""
        requested = tuple(dict.fromkeys(str(issue) for issue in issues))
        settlements = self._settlements(requested)
        batches = []
        for issue in requested:
            try:
                batch = self._get_batch(issue, settlements.get(issue))
            except (OSError, ValueError, KeyError, TypeError):
                logging.getLogger(__name__).warning(
                    "VIP100 batch unavailable issue=%s", issue, exc_info=True)
                continue
            if batch is not None:
                batches.append(batch)
        return tuple(batches)

    def _get_batch(self, issue: str | int, actual_result: str | None) -> Vip100Batch | None:
        path = self.predictions_dir / f"{issue}.json"
        if not path.is_file():
            return None
        document = read_json_object(path)
        if str(document.get("issue")) != str(issue):
            raise ValueError("VIP100 production issue does not match requested issue")
        rows = document.get("records")
        if document.get("source") != "VIP100_LOCAL_V2":
            raise ValueError("VIP100 production source is not VIP100_LOCAL_V2")
        if document.get("prediction_count") != 100 or not isinstance(rows, list) or len(rows) != 100:
            raise ValueError("VIP100 production batch is not exactly 100 rows")
        ids = [str(row.get("algorithm_id", "")) for row in rows]
        if not all(ids) or len(set(ids)) != 100:
            raise ValueError("VIP100 production batch has missing or duplicate algorithm ids")
        # Old production hit flags used exact sums. Derive the settlement from
        # immutable predictions and the recorded outcome without rewriting history.
        actual = actual_result.rsplit("=", 1)[-1] if actual_result else None
        predictions = tuple(
            Vip100Prediction(
                position=position,
                algorithm_id=str(row["algorithm_id"]),
                algorithm_name=str(row["algorithm_name"]),
                formula=str(row["formulaText"]),
                prediction=int(row["local_prediction"]),
                combination=str(row["combination"]),
                hit=evaluate_combo_prediction(row["combination"], actual),
                buy_groups=normalize_buy_groups(
                    row.get("buy_groups") or row["combination"]
                ),
            )
            for position, row in enumerate(rows, 1)
        )
        return Vip100Batch(
            issue=str(document["issue"]),
            generated_at=str(document["generated_at"]),
            engine_version=str(document["engine_version"]),
            algorithm_hash=str(document["algorithm_hash"]),
            history_hash=str(document["history_sha256"]),
            input_hash=str(document["yu28_input_sha256"]),
            source=str(document["source"]),
            actual_result=actual_result,
            predictions=predictions,
        )

    def latest(self) -> Vip100Batch | None:
        issue = self.latest_issue()
        return self.get(issue) if issue else None

    def hash_status(self) -> dict:
        try:
            value = read_json_object(self.hash_status_path)
            expected = value.get("standard_sha256")
            current = value.get("current_sha256")
            status = "HASH_OK" if value.get("status") == "HASH_OK" and expected == current else "HASH_MISMATCH"
            return {**value, "status": status}
        except FileNotFoundError:
            return {"status": "OFFLINE"}
        except Exception as exc:
            return {"status": "ERROR", "error": f"{type(exc).__name__}: {exc}"}

    def status(self) -> dict:
        state_path = self.production_dir / "state.json"
        latest = None
        try:
            latest = self.latest()
        except Exception as exc:
            latest_error = f"{type(exc).__name__}: {exc}"
        else:
            latest_error = None
        try:
            state = read_json_object(state_path)
            current = freshness(state.get("updated_at"), 120)
            status = str(state.get("status", "OFFLINE"))
            if current["status"] == "STALE" and status == "RUNNING":
                status = "STALE"
            return {
                "status": status,
                "latest_issue": latest.issue if latest else None,
                "prediction_count": latest.prediction_count if latest else 0,
                "hash_status": self.hash_status().get("status", "OFFLINE"),
                "source": state.get("primary_source", "LOCAL_V2"),
                "freshness": current,
                "error": latest_error,
            }
        except FileNotFoundError:
            return {
                "status": "OFFLINE",
                "latest_issue": latest.issue if latest else None,
                "prediction_count": latest.prediction_count if latest else 0,
                "hash_status": self.hash_status().get("status", "OFFLINE"),
                "freshness": {"status": "OFFLINE"},
                "error": latest_error,
            }
        except Exception as exc:
            return {
                "status": "ERROR",
                "latest_issue": None,
                "prediction_count": 0,
                "hash_status": "ERROR",
                "error": f"{type(exc).__name__}: {exc}",
            }
