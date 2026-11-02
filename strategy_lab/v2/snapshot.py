from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..conditions import __file__ as CONDITIONS_FILE
from ..vip100_history import resolve_history_database


def _jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _jsonable(value[key]) for key in sorted(value, key=str)}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return _jsonable(value.to_dict())
    return value


def canonical_json(value: Any) -> str:
    return json.dumps(_jsonable(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def canonical_config_hash(config: Any) -> str:
    """Return a stable SHA256 for a run configuration."""

    return hashlib.sha256(canonical_json(config).encode("utf-8")).hexdigest()


def experiment_signature(payload: Any) -> str:
    """Hash the complete deterministic experiment identity.

    Callers should pass data identity, structured strategy parameters and the
    validation/backtest configuration.  Mapping order and JSON formatting do
    not affect the result.
    """

    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def sha256_file(path: str | Path, *, chunk_size: int = 1024 * 1024) -> str:
    source = Path(path)
    digest = hashlib.sha256()
    with source.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _schema_version(connection: sqlite3.Connection) -> str:
    rows: list[dict[str, Any]] = []
    tables = connection.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    for name, sql in tables:
        columns = [
            {"name": row[1], "type": row[2], "notnull": row[3], "default": row[4], "pk": row[5]}
            for row in connection.execute(f'PRAGMA table_info("{name}")').fetchall()
        ]
        rows.append({"name": name, "sql": sql or "", "columns": columns})
    return hashlib.sha256(canonical_json(rows).encode("utf-8")).hexdigest()[:16]


def _distinct_text(connection: sqlite3.Connection, table: str, column: str) -> tuple[str, ...]:
    try:
        values = connection.execute(
            f'SELECT DISTINCT "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL AND "{column}" <> "" ORDER BY "{column}"'
        ).fetchall()
    except sqlite3.OperationalError:
        return ()
    return tuple(str(row[0]) for row in values)


def _first_distinct_text(connection: sqlite3.Connection, table: str, columns: tuple[str, ...]) -> tuple[str, ...]:
    for column in columns:
        values = _distinct_text(connection, table, column)
        if values:
            return values
    return ()


def _condition_generator_version() -> str:
    try:
        return sha256_file(CONDITIONS_FILE)[:16]
    except OSError:
        # Frozen builds may ship bytecode without the source .py file.  Keep a
        # stable marker rather than making an otherwise valid audit impossible.
        return hashlib.sha256(b"strategy_lab.conditions:v1").hexdigest()[:16]


def inspect_history_metadata(path: str | Path | None = None) -> dict[str, Any]:
    """Inspect VIP100_HISTORY without opening it for writes."""

    source = resolve_history_database(path) if path is not None else resolve_history_database()
    if not source.is_file():
        raise FileNotFoundError(f"VIP100_HISTORY database not found: {source}")
    uri = f"{source.resolve().as_uri()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        tables = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
        ]
        runs_table = "vip100_reconstructed_runs" in tables
        predictions_table = "vip100_reconstructed_predictions" in tables
        issue_count = 0
        prediction_count = 0
        algorithm_count = 0
        if runs_table:
            issue_count = int(connection.execute("SELECT COUNT(DISTINCT target_issue) FROM vip100_reconstructed_runs").fetchone()[0])
        if predictions_table:
            prediction_count = int(connection.execute("SELECT COUNT(*) FROM vip100_reconstructed_predictions").fetchone()[0])
            algorithm_count = int(connection.execute("SELECT COUNT(DISTINCT algorithm_id) FROM vip100_reconstructed_predictions").fetchone()[0])
        return {
            "schema_version": _schema_version(connection),
            "tables": tables,
            "issue_count": issue_count,
            "prediction_count": prediction_count,
            "algorithm_count": algorithm_count,
            "engine_versions": _first_distinct_text(connection, "vip100_reconstructed_runs", ("engine_version", "engine_version_hash")) if runs_table else (),
            "algorithm_versions": _first_distinct_text(connection, "vip100_reconstructed_runs", ("replay_version", "algorithm_version", "algorithm_hash")) if runs_table else (),
        }


@dataclass(frozen=True)
class ExperimentSnapshot:
    snapshot_id: str
    source_path: str
    source_sha256: str
    source_size: int
    schema_version: str
    algorithm_version: str
    engine_version: str
    condition_generator_version: str
    config_hash: str
    created_at: str
    # Additive fields for the reproducibility contract.  Defaults preserve
    # snapshots created by the first v2 implementation.
    data_source: str = "VIP100_HISTORY"
    data_range: str = "all"
    start_issue: str = ""
    end_issue: str = ""
    sample_count: int = 0
    trigger_count: int = 0
    strategy_config: Mapping[str, Any] | None = None
    train_validation_mode: str = "70/30"
    train_window: int = 200
    validation_window: int = 50
    walk_forward_step: int = 50
    train_range: tuple[str, str] | None = None
    validation_range: tuple[str, str] | None = None
    test_range: tuple[str, str] | None = None
    result_summary: Mapping[str, Any] | None = None
    signature: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SnapshotBuilder:
    """Build deterministic metadata for a reproducible experiment run."""

    def __init__(self, history_path: str | Path | None = None):
        self.history_path = resolve_history_database(history_path) if history_path is not None else resolve_history_database()

    def build(
        self,
        config: Any,
        *,
        records: Iterable[Mapping[str, Any]] | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> ExperimentSnapshot:
        source = self.history_path
        source_metadata = inspect_history_metadata(source)
        run_metadata = dict(metadata or {})
        rows = list(records) if records is not None else []
        issue_values = [str(row.get("issue_no") or "") for row in rows]
        start_issue = issue_values[0] if issue_values else str(run_metadata.get("start_issue") or "")
        end_issue = issue_values[-1] if issue_values else str(run_metadata.get("end_issue") or "")
        sample_count = int(run_metadata.get("sample_count", len(rows)))
        trigger_count = int(run_metadata.get("trigger_count", sample_count))
        data_source = str(run_metadata.get("data_source") or "VIP100_HISTORY")
        data_range = str(run_metadata.get("data_range") or "all")
        train_range = run_metadata.get("train_range")
        validation_range = run_metadata.get("validation_range")
        test_range = run_metadata.get("test_range")
        strategy_config = run_metadata.get("strategy_config", config)
        train_validation_mode = str(run_metadata.get("train_validation_mode") or "70/30")
        train_window = int(run_metadata.get("train_window", 200))
        validation_window = int(run_metadata.get("validation_window", 50))
        walk_forward_step = int(run_metadata.get("walk_forward_step", 50))
        source_hash = sha256_file(source)
        config_hash = canonical_config_hash(config)
        algorithm_version = ",".join(source_metadata["algorithm_versions"]) or "unknown"
        engine_version = ",".join(source_metadata["engine_versions"]) or "unknown"
        identity = {
            "source_sha256": source_hash,
            "schema_version": source_metadata["schema_version"],
            "algorithm_version": algorithm_version,
            "engine_version": engine_version,
            "condition_generator_version": _condition_generator_version(),
            "config_hash": config_hash,
            "data_source": data_source,
            "data_range": data_range,
            "start_issue": start_issue,
            "end_issue": end_issue,
            "sample_count": sample_count,
            "trigger_count": trigger_count,
            "strategy_config": strategy_config,
            "train_validation_mode": train_validation_mode,
            "train_window": train_window,
            "validation_window": validation_window,
            "walk_forward_step": walk_forward_step,
            "train_range": train_range,
            "validation_range": validation_range,
            "test_range": test_range,
        }
        signature = experiment_signature(identity)
        snapshot_id = "SNAP-" + signature[:24]
        return ExperimentSnapshot(
            snapshot_id=snapshot_id,
            source_path=str(source),
            source_sha256=source_hash,
            source_size=source.stat().st_size,
            schema_version=source_metadata["schema_version"],
            algorithm_version=algorithm_version,
            engine_version=engine_version,
            condition_generator_version=identity["condition_generator_version"],
            config_hash=config_hash,
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            data_source=data_source,
            data_range=data_range,
            start_issue=start_issue,
            end_issue=end_issue,
            sample_count=sample_count,
            trigger_count=trigger_count,
            strategy_config=_jsonable(strategy_config),
            train_validation_mode=train_validation_mode,
            train_window=train_window,
            validation_window=validation_window,
            walk_forward_step=walk_forward_step,
            train_range=tuple(train_range) if train_range else None,
            validation_range=tuple(validation_range) if validation_range else None,
            test_range=tuple(test_range) if test_range else None,
            result_summary=run_metadata.get("result_summary"),
            signature=signature,
        )


__all__ = [
    "ExperimentSnapshot",
    "SnapshotBuilder",
    "canonical_config_hash",
    "experiment_signature",
    "canonical_json",
    "inspect_history_metadata",
    "sha256_file",
]
