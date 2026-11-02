from __future__ import annotations

import json
import sqlite3
import hashlib
import re
import tempfile
from contextlib import contextmanager
from threading import Lock
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from app.constants import DATA_DIR
from app.protection import (
    ensure_database_creation_path,
    inspect_schema,
    isolated_test_database_path,
)

from .filter import FilterConfig, FilterDecision
from .models import (
    CandidateResult,
    EvaluationMetrics,
    ExperimentResult,
    StrategyCondition,
    WalkForwardWindow,
)
from .ranking import RankingEntry, RankingWeights


DEFAULT_PATH = DATA_DIR / "strategy_lab.db"


class StrategyLabStorage:
    """Persistence owned by the lab; never writes to the product database."""

    SCHEMA_VERSION = 3
    REQUIRED_TABLES = ("experiments", "experiment_candidates", "generated_conditions")

    @staticmethod
    def condition_display_ids_from_connection(
        connection: sqlite3.Connection,
        extra_condition_ids=(),
    ) -> dict[str, str]:
        """Return stable UI-only IDs without changing persisted condition IDs."""
        retired_union = ""
        if connection.execute("SELECT 1 FROM sqlite_master WHERE name='retired_generated_conditions'").fetchone():
            retired_union = "UNION ALL SELECT condition_id, first_seen FROM retired_generated_conditions"
        rows = connection.execute(
            f"""SELECT condition_id, MIN(first_seen) AS first_seen
               FROM (
                   SELECT condition_id, created_at AS first_seen
                   FROM generated_conditions
                   UNION ALL
                   SELECT c.condition_id, e.created_at AS first_seen
                   FROM experiment_candidates AS c
                   JOIN experiments AS e ON e.experiment_id=c.experiment_id
                   {retired_union}
               )
               WHERE condition_id IS NOT NULL AND condition_id != ''
               GROUP BY condition_id
               ORDER BY first_seen ASC, condition_id ASC"""
        ).fetchall()
        ordered = [str(row[0]) for row in rows]
        known = set(ordered)
        ordered.extend(
            sorted(
                {
                    str(value)
                    for value in extra_condition_ids
                    if str(value) and str(value) not in known
                }
            )
        )
        return {
            condition_id: f"C{index:03d}"
            for index, condition_id in enumerate(ordered, start=1)
        }

    def condition_display_ids(self, extra_condition_ids=()) -> dict[str, str]:
        """Map raw condition IDs to stable short labels for presentation only."""
        with self._connect() as connection:
            return self.condition_display_ids_from_connection(
                connection, extra_condition_ids
            )

    def __init__(self, path: str | Path = DEFAULT_PATH):
        self._connection_count = 0
        self._connection_count_lock = Lock()
        self.path = isolated_test_database_path(path, canonical_path=DEFAULT_PATH)
        ensure_database_creation_path(self.path, canonical_path=DEFAULT_PATH)
        self.migration_backup_path: Path | None = None
        self.pre_migration_sha256: str | None = None
        self.pre_migration_integrity: str | None = None
        self.schema_state = inspect_schema(
            self.path,
            expected_version=self.SCHEMA_VERSION,
            required_tables=self.REQUIRED_TABLES,
        )
        # Opening another page must not scan the entire database or acquire
        # a writer lock for migrations that have already been applied.
        if self.schema_state["status"] == "CURRENT" and self._schema_is_current():
            return
        self._backup_before_migration()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()
        self.schema_state = inspect_schema(
            self.path,
            expected_version=self.SCHEMA_VERSION,
            required_tables=self.REQUIRED_TABLES,
        )

    def _schema_is_current(self) -> bool:
        required = {
            "experiments", "experiment_candidates", "saved_strategies",
            "strategy_filters", "strategy_rankings", "strategy_searches",
            "strategy_freeze", "strategy_tracking", "strategy_compare",
            "strategy_auto_runs", "strategy_auto_schedule", "experiment_gui_runs",
            "generated_conditions", "condition_observations", "simulation_runs",
            "retired_generated_conditions", "schema_migrations", "condition_state",
            "condition_predictions", "condition_settlements", "condition_statistics",
            "condition_prediction_validity", "condition_input_snapshots",
            "condition_prediction_evidence",
        }
        connection = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            tables = {str(row[0]) for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if not required.issubset(tables):
                return False
            applied = {str(row[0]) for row in connection.execute(
                "SELECT migration_id FROM schema_migrations")}
            return {"strategy_lab_condition_state_v2", "strategy_lab_period_statistics_v3"}.issubset(applied)
        finally:
            connection.close()

    def _backup_before_migration(self) -> None:
        """Snapshot an existing pre-v2 database before any schema write."""
        if not self.path.is_file():
            return
        try:
            connection = sqlite3.connect(
                f"{self.path.resolve().as_uri()}?mode=ro", uri=True, timeout=10.0
            )
            try:
                version = int(connection.execute("PRAGMA user_version").fetchone()[0])
                integrity = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
            finally:
                connection.close()
        except sqlite3.Error as exc:
            raise RuntimeError(f"Strategy Lab 迁移前只读检查失败：{exc}") from exc
        self.pre_migration_integrity = integrity
        if integrity.lower() != "ok":
            raise RuntimeError(f"Strategy Lab 迁移前完整性失败：{integrity}")
        if version >= self.SCHEMA_VERSION:
            return
        self.pre_migration_sha256 = self.sha256(self.path)
        backup_root = Path(tempfile.gettempdir()) / "Wuyou28-StrategyLab-Migration"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        destination = backup_root / f"strategy_lab-v{version}-{stamp}.sqlite3"
        self.migration_backup_path = self.backup_database(self.path, destination)
        if self.integrity_check(self.migration_backup_path).lower() != "ok":
            raise RuntimeError("Strategy Lab 迁移前备份完整性失败")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Provide a transaction-scoped connection that is always closed."""
        with self._connection_count_lock:
            self._connection_count += 1
        connection = sqlite3.connect(str(self.path), timeout=10.0)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 10000")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @property
    def connection_open_count(self) -> int:
        with self._connection_count_lock:
            return self._connection_count

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS experiments (
                    experiment_id TEXT PRIMARY KEY,
                    data_source TEXT NOT NULL,
                    train_ratio REAL NOT NULL,
                    train_issue_range TEXT,
                    validation_issue_range TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS experiment_candidates (
                    experiment_id TEXT NOT NULL,
                    rank_no INTEGER NOT NULL,
                    condition_id TEXT NOT NULL,
                    condition_name TEXT NOT NULL,
                    condition_params TEXT NOT NULL,
                    training_result TEXT NOT NULL,
                    validation_result TEXT NOT NULL,
                    overall_result TEXT NOT NULL,
                    walk_forward_result TEXT NOT NULL,
                    score REAL NOT NULL,
                    status TEXT NOT NULL,
                    PRIMARY KEY (experiment_id, condition_id),
                    FOREIGN KEY (experiment_id) REFERENCES experiments(experiment_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS saved_strategies (
                    strategy_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    experiment_id TEXT NOT NULL,
                    condition_id TEXT NOT NULL,
                    strategy_name TEXT NOT NULL,
                    data_source TEXT NOT NULL,
                    condition_params TEXT NOT NULL,
                    training_result TEXT NOT NULL,
                    validation_result TEXT NOT NULL,
                    saved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS strategy_filters (
                    experiment_id TEXT NOT NULL,
                    condition_id TEXT NOT NULL,
                    passed INTEGER NOT NULL,
                    reasons TEXT NOT NULL,
                    filter_config TEXT NOT NULL,
                    walk_forward_pass_ratio REAL NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (experiment_id, condition_id),
                    FOREIGN KEY (experiment_id) REFERENCES experiments(experiment_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS strategy_rankings (
                    experiment_id TEXT NOT NULL,
                    rank_no INTEGER NOT NULL,
                    condition_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    ranking_score REAL NOT NULL,
                    ranking_metrics TEXT NOT NULL,
                    ranking_weights TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (experiment_id, condition_id),
                    UNIQUE (experiment_id, rank_no),
                    FOREIGN KEY (experiment_id) REFERENCES experiments(experiment_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS strategy_searches (
                    search_id TEXT PRIMARY KEY,
                    search_config TEXT NOT NULL,
                    parameter_combinations TEXT NOT NULL,
                    runtime_seconds REAL NOT NULL,
                    result_summary TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS strategy_freeze (
                    freeze_id TEXT PRIMARY KEY,
                    strategy_name TEXT NOT NULL,
                    strategy_version TEXT NOT NULL,
                    condition_id TEXT NOT NULL,
                    condition_params TEXT NOT NULL,
                    training_result TEXT NOT NULL,
                    validation_result TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('ACTIVE', 'WATCH', 'DISABLED')),
                    frozen_at_issue TEXT NOT NULL DEFAULT '',
                    UNIQUE(strategy_name, strategy_version)
                );
                CREATE TABLE IF NOT EXISTS strategy_tracking (
                    tracking_id TEXT PRIMARY KEY,
                    freeze_id TEXT NOT NULL,
                    tracked_at TEXT NOT NULL,
                    new_samples INTEGER NOT NULL,
                    recent_performance TEXT NOT NULL,
                    current_status TEXT NOT NULL,
                    anomaly INTEGER NOT NULL,
                    reasons TEXT NOT NULL,
                    tracking_config TEXT NOT NULL,
                    FOREIGN KEY (freeze_id) REFERENCES strategy_freeze(freeze_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS strategy_compare (
                    comparison_id TEXT NOT NULL,
                    freeze_id TEXT NOT NULL,
                    comparison_snapshot TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (comparison_id, freeze_id),
                    FOREIGN KEY (freeze_id) REFERENCES strategy_freeze(freeze_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS strategy_auto_runs (
                    run_id TEXT PRIMARY KEY,
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    data_status TEXT NOT NULL DEFAULT '{}',
                    search_count INTEGER NOT NULL DEFAULT 0,
                    pass_count INTEGER NOT NULL DEFAULT 0,
                    fail_count INTEGER NOT NULL DEFAULT 0,
                    top_strategies TEXT NOT NULL DEFAULT '[]',
                    frozen_strategy_status TEXT NOT NULL DEFAULT '[]',
                    warnings TEXT NOT NULL DEFAULT '[]',
                    report_json TEXT NOT NULL DEFAULT '',
                    report_html TEXT NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_strategy_auto_runs_started
                    ON strategy_auto_runs(started_at DESC);
                CREATE TABLE IF NOT EXISTS strategy_auto_schedule (
                    schedule_id INTEGER PRIMARY KEY CHECK(schedule_id = 1),
                    enabled INTEGER NOT NULL DEFAULT 1,
                    run_time TEXT NOT NULL DEFAULT '02:30',
                    next_run TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS experiment_gui_runs (
                    gui_run_id TEXT PRIMARY KEY,
                    started_at TEXT NOT NULL,
                    experiment_type TEXT NOT NULL,
                    parameters TEXT NOT NULL,
                    snapshot_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    result_summary TEXT NOT NULL DEFAULT '{}',
                    error_message TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS generated_conditions (
                    condition_id TEXT PRIMARY KEY,
                    condition_name TEXT NOT NULL,
                    condition_params TEXT NOT NULL,
                    test_period TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT '测试中',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS condition_observations (
                    observation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    condition_id TEXT NOT NULL,
                    issue_no TEXT NOT NULL,
                    prediction TEXT NOT NULL,
                    actual TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_condition_observations_unique
                    ON condition_observations(condition_id, issue_no, prediction, actual, outcome);
                CREATE TABLE IF NOT EXISTS retired_generated_conditions (
                    condition_id TEXT PRIMARY KEY,
                    first_seen TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    retired_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS simulation_runs (
                    simulation_id TEXT PRIMARY KEY,
                    condition_ids TEXT NOT NULL,
                    parameters TEXT NOT NULL,
                    result_summary TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            self._migrate_additive(connection)

    @staticmethod
    def _utc_now() -> str:
        return datetime.now().astimezone().isoformat(timespec="seconds")

    def _migrate_additive(self, connection: sqlite3.Connection) -> None:
        """Apply only additive Strategy Lab migrations in one transaction.

        Legacy tables and observation rows are deliberately untouched.  The
        migration log makes reruns idempotent and gives acceptance tooling a
        durable audit trail.
        """
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        connection.execute("BEGIN")
        try:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS schema_migrations (
                    migration_id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL,
                    applied_at TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '{}'
                )"""
            )
            migration_id = "strategy_lab_condition_state_v2"
            applied = connection.execute(
                "SELECT 1 FROM schema_migrations WHERE migration_id=?", (migration_id,)
            ).fetchone()
            ddl = (
                """CREATE TABLE IF NOT EXISTS condition_state (
                    condition_id TEXT PRIMARY KEY,
                    favorite INTEGER NOT NULL DEFAULT 0 CHECK (favorite IN (0, 1)),
                    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
                    deleted INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1)),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_backtest_at TEXT,
                    last_prediction_issue TEXT,
                    last_prediction TEXT,
                    last_prediction_status TEXT,
                    last_settled_issue TEXT,
                    source_version TEXT,
                    params_signature TEXT,
                    rule_version INTEGER
                )""",
                """CREATE INDEX IF NOT EXISTS idx_condition_state_active
                    ON condition_state(active, deleted, updated_at DESC);
                """,
                """CREATE INDEX IF NOT EXISTS idx_condition_state_favorite
                    ON condition_state(favorite, deleted, updated_at DESC);
                """,
                """CREATE TABLE IF NOT EXISTS condition_predictions (
                    prediction_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    condition_id TEXT NOT NULL,
                    issue TEXT NOT NULL,
                    prediction TEXT NOT NULL,
                    prediction_status TEXT NOT NULL DEFAULT 'PENDING',
                    source_version TEXT NOT NULL DEFAULT '',
                    params_signature TEXT NOT NULL DEFAULT '',
                    rule_version INTEGER NOT NULL DEFAULT 2,
                    created_at TEXT NOT NULL,
                    UNIQUE(condition_id, issue, params_signature, rule_version)
                )""",
                """CREATE INDEX IF NOT EXISTS idx_condition_predictions_issue
                    ON condition_predictions(condition_id, issue DESC);
                """,
                """CREATE TABLE IF NOT EXISTS condition_settlements (
                    settlement_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    condition_id TEXT NOT NULL,
                    issue TEXT NOT NULL,
                    prediction TEXT NOT NULL DEFAULT '',
                    actual TEXT NOT NULL DEFAULT '',
                    outcome TEXT NOT NULL,
                    settlement_status TEXT NOT NULL DEFAULT 'SETTLED',
                    source_version TEXT NOT NULL DEFAULT '',
                    params_signature TEXT NOT NULL DEFAULT '',
                    rule_version INTEGER NOT NULL DEFAULT 2,
                    settled_at TEXT NOT NULL,
                    UNIQUE(condition_id, issue)
                )""",
                """CREATE INDEX IF NOT EXISTS idx_condition_settlements_issue
                    ON condition_settlements(condition_id, issue DESC);
                """,
                """CREATE TABLE IF NOT EXISTS condition_statistics (
                    condition_id TEXT NOT NULL,
                    period_key TEXT NOT NULL,
                    source_version TEXT NOT NULL DEFAULT '',
                    params_signature TEXT NOT NULL DEFAULT '',
                    rule_version INTEGER NOT NULL DEFAULT 2,
                    participation_count INTEGER NOT NULL DEFAULT 0,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    miss_count INTEGER NOT NULL DEFAULT 0,
                    accuracy REAL,
                    max_hit_streak INTEGER NOT NULL DEFAULT 0,
                    max_miss_streak INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (condition_id, period_key, source_version,
                                 params_signature, rule_version)
                )""",
                """CREATE INDEX IF NOT EXISTS idx_condition_statistics_lookup
                    ON condition_statistics(
                        condition_id, period_key, source_version, updated_at DESC
                    );
                """,
            )
            for statement in ddl:
                connection.execute(statement)
            # Existing typed and legacy generated rows get safe state defaults;
            # this does not alter their source row or observation semantics.
            rows = connection.execute(
                "SELECT condition_id, created_at, updated_at, condition_params "
                "FROM generated_conditions"
            ).fetchall()
            for row in rows:
                params = {}
                try:
                    decoded = json.loads(row[3] or "{}")
                    params = decoded if isinstance(decoded, dict) else {}
                except (TypeError, ValueError):
                    pass
                connection.execute(
                    """INSERT OR IGNORE INTO condition_state
                    (condition_id, favorite, active, deleted, created_at, updated_at,
                     params_signature, rule_version)
                    VALUES (?, 0, 1, 0, ?, ?, ?, ?)""",
                    (
                        str(row[0]),
                        str(row[1] or self._utc_now()),
                        str(row[2] or row[1] or self._utc_now()),
                        self.params_signature(params),
                        int(params.get("rule_version") or 0) or None,
                    ),
                )
            if not applied:
                connection.execute(
                    "INSERT INTO schema_migrations(migration_id, version, applied_at, details) VALUES (?, ?, ?, ?)",
                    (migration_id, 2, self._utc_now(), self._json({"additive": True})),
                )
            connection.execute(
                "INSERT OR IGNORE INTO schema_migrations(migration_id, version, applied_at, details) "
                "VALUES (?, ?, ?, ?)",
                ("strategy_lab_period_statistics_v3", 3, self._utc_now(),
                 self._json({"additive": True})),
            )
            from .prediction_integrity import initialize as initialize_integrity
            initialize_integrity(connection)
            connection.execute("PRAGMA user_version = 3")
            connection.commit()
        except Exception:
            connection.rollback()
            raise

    @staticmethod
    def params_signature(params: Any) -> str:
        canonical = {
            key: value
            for key, value in dict(params or {}).items()
            if key not in {"condition_id", "test_period"}
        }
        payload = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def period_key(period: Any) -> str:
        """Normalize equivalent UI period values to one cache key."""
        if period is None:
            return "ALL"
        if isinstance(period, int):
            return str(max(0, period))
        value = str(period).strip()
        if not value or value.lower() in {"all", "all_history"} or value in {"全部", "全部历史"}:
            return "ALL"
        match = re.search(r"\d+", value)
        return str(int(match.group(0))) if match else value

    @classmethod
    def integrity_check(cls, path: str | Path) -> str:
        connection = sqlite3.connect(str(Path(path)))
        try:
            return str(connection.execute("PRAGMA integrity_check").fetchone()[0])
        finally:
            connection.close()

    @classmethod
    def backup_database(cls, source: str | Path, destination: str | Path) -> Path:
        """Create a consistent SQLite backup using the backup API."""
        source_path = Path(source)
        destination_path = Path(destination)
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(str(source_path))
        dst = sqlite3.connect(str(destination_path))
        try:
            src.backup(dst)
            dst.commit()
        finally:
            dst.close()
            src.close()
        return destination_path

    @staticmethod
    def sha256(path: str | Path) -> str:
        digest = hashlib.sha256()
        with Path(path).open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def get_condition_state(self, condition_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM condition_state WHERE condition_id=?", (str(condition_id),)
            ).fetchone()
            from .prediction_integrity import validity_records
            flagged = validity_records(connection)
        return None if row is None else self._marked_state(dict(row), flagged)

    @staticmethod
    def _marked_state(item, flagged):
        marker = flagged.get((str(item.get('condition_id') or ''),
                              str(item.get('last_prediction_issue') or '')))
        if marker:
            item.update(last_prediction=None, last_prediction_status=marker['validity'])
        return item

    def prediction_validities(self):
        from .prediction_integrity import validity_records
        with self._connect() as connection:
            return validity_records(connection)

    def set_condition_state(self, condition_id: str, **changes: Any) -> dict[str, Any]:
        allowed = {
            "favorite", "active", "deleted", "last_backtest_at", "last_prediction_issue",
            "last_prediction", "last_prediction_status", "last_settled_issue",
            "source_version", "params_signature", "rule_version",
        }
        updates = {key: value for key, value in changes.items() if key in allowed}
        now = self._utc_now()
        with self._connect() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO condition_state
                (condition_id, favorite, active, deleted, created_at, updated_at)
                VALUES (?, 0, 1, 0, ?, ?)""", (str(condition_id), now, now)
            )
            if updates:
                assignments = ", ".join(f"{key}=?" for key in updates)
                connection.execute(
                    f"UPDATE condition_state SET {assignments}, updated_at=? WHERE condition_id=?",
                    (*updates.values(), now, str(condition_id)),
                )
            row = connection.execute(
                "SELECT * FROM condition_state WHERE condition_id=?", (str(condition_id),)
            ).fetchone()
        return dict(row)

    @staticmethod
    def _upsert_state_connection(connection: sqlite3.Connection, condition_id: str, **changes: Any) -> None:
        allowed = {
            "favorite", "active", "deleted", "last_backtest_at", "last_prediction_issue",
            "last_prediction", "last_prediction_status", "last_settled_issue",
            "source_version", "params_signature", "rule_version",
        }
        updates = {key: value for key, value in changes.items() if key in allowed}
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        connection.execute(
            "INSERT OR IGNORE INTO condition_state "
            "(condition_id, favorite, active, deleted, created_at, updated_at) VALUES (?, 0, 1, 0, ?, ?)",
            (str(condition_id), now, now),
        )
        if updates:
            assignments = ", ".join(f"{key}=?" for key in updates)
            connection.execute(
                f"UPDATE condition_state SET {assignments}, updated_at=? WHERE condition_id=?",
                (*updates.values(), now, str(condition_id)),
            )

    def set_favorite(self, condition_id: str, favorite: bool) -> dict[str, Any]:
        return self.set_condition_state(condition_id, favorite=int(bool(favorite)))

    def soft_delete_condition(self, condition_id: str, deleted: bool = True) -> dict[str, Any]:
        return self.set_condition_state(condition_id, deleted=int(bool(deleted)), active=int(not deleted))

    def save_prediction(self, condition_id: str, issue: str, prediction: Any, *,
                        source_version: str = "", params_signature: str = "",
                        rule_version: int = 2, status: str = "PENDING",
                        evidence: dict[str, Any] | None = None) -> int:
        with self._connect() as connection:
            if connection.execute("SELECT 1 FROM retired_generated_conditions WHERE condition_id=?",
                                  (str(condition_id),)).fetchone():
                return 0
            cursor = connection.execute(
                """INSERT INTO condition_predictions
                (condition_id, issue, prediction, prediction_status, source_version,
                 params_signature, rule_version, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(condition_id, issue, params_signature, rule_version)
                DO NOTHING""",
                (str(condition_id), str(issue), self._json(prediction), str(status),
                 str(source_version), str(params_signature), int(rule_version), self._utc_now()),
            )
            if cursor.rowcount:
                if evidence is not None:
                    from .prediction_integrity import save_evidence
                    save_evidence(connection, cursor.lastrowid, evidence)
                self._upsert_state_connection(
                    connection,
                    condition_id, last_prediction_issue=str(issue),
                    last_prediction=self._json(prediction), last_prediction_status=str(status),
                    source_version=str(source_version), params_signature=str(params_signature),
                    rule_version=int(rule_version),
                )
            row = connection.execute(
                "SELECT prediction_id FROM condition_predictions WHERE condition_id=? AND issue=? "
                "AND params_signature=? AND rule_version=?",
                (str(condition_id), str(issue), str(params_signature), int(rule_version)),
            ).fetchone()
        return int(row[0])

    def save_predictions(self, rows: list[dict[str, Any]]) -> int:
        """Persist one prediction batch in a single transaction."""
        now = self._utc_now()
        inserted = 0
        input_snapshots = {}
        # Serialize/hash the shared 5,000-row inputs before holding a write
        # transaction; a batch of hundreds of conditions uses one snapshot.
        from .prediction_integrity import save_evidence, prepare_input_snapshot
        for row in rows:
            evidence = row.get("evidence")
            if evidence is not None:
                identity = (id(evidence["records"]), str(evidence.get("source_version") or ""))
                if identity not in input_snapshots:
                    input_snapshots[identity] = prepare_input_snapshot(evidence)
        saved_snapshots = set()
        with self._connect() as connection:
            for row in rows:
                condition_id = str(row["condition_id"])
                if connection.execute("SELECT 1 FROM retired_generated_conditions WHERE condition_id=?",
                                      (condition_id,)).fetchone():
                    continue
                issue = str(row["issue"])
                prediction = self._json(row.get("prediction") or ())
                source_version = str(row.get("source_version") or "")
                params_signature = str(row.get("params_signature") or "")
                rule_version = int(row.get("rule_version") or 2)
                status = str(row.get("status") or "PENDING")
                cursor = connection.execute(
                    """INSERT INTO condition_predictions
                    (condition_id, issue, prediction, prediction_status, source_version,
                     params_signature, rule_version, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(condition_id, issue, params_signature, rule_version)
                    DO NOTHING""",
                    (condition_id, issue, prediction, status, source_version,
                     params_signature, rule_version, now),
                )
                inserted += int(cursor.rowcount > 0)
                if cursor.rowcount:
                    if row.get("evidence") is not None:
                        evidence = row["evidence"]
                        identity = (id(evidence["records"]), str(evidence.get("source_version") or ""))
                        prepared = input_snapshots[identity]
                        save_evidence(connection, cursor.lastrowid, evidence, prepared=prepared,
                                      store_snapshot=prepared[1] not in saved_snapshots)
                        saved_snapshots.add(prepared[1])
                    self._upsert_state_connection(
                        connection,
                        condition_id,
                        last_prediction_issue=issue,
                        last_prediction=prediction,
                        last_prediction_status=status,
                        source_version=source_version,
                        params_signature=params_signature,
                        rule_version=rule_version,
                    )
        return inserted

    def settle_prediction(self, condition_id: str, issue: str, *, prediction: Any = "",
                          actual: Any = "", outcome: str, source_version: str = "",
                          params_signature: str = "", rule_version: int = 2) -> int:
        """Settle once per condition/issue; the first settled payload is immutable."""
        with self._connect() as connection:
            from .prediction_integrity import exclusion_sql
            if not connection.execute(
                "SELECT " + exclusion_sql(connection, "?", "?"),
                (str(condition_id), str(issue)),
            ).fetchone()[0]:
                raise ValueError("预测来源无效或待核实，不能参与有效结算")
            cursor = connection.execute(
                """INSERT INTO condition_settlements
                (condition_id, issue, prediction, actual, outcome, settlement_status,
                 source_version, params_signature, rule_version, settled_at)
                VALUES (?, ?, ?, ?, ?, 'SETTLED', ?, ?, ?, ?)
                ON CONFLICT(condition_id, issue) DO NOTHING""",
                (str(condition_id), str(issue), self._json(prediction), self._json(actual),
                 str(outcome), str(source_version), str(params_signature), int(rule_version), self._utc_now()),
            )
            if cursor.rowcount:
                connection.execute(
                    "UPDATE condition_predictions SET prediction_status='SETTLED' "
                    "WHERE condition_id=? AND issue=?",
                    (str(condition_id), str(issue)),
                )
                self._upsert_state_connection(
                    connection,
                    condition_id, last_settled_issue=str(issue),
                    last_prediction_status="SETTLED", source_version=str(source_version),
                    params_signature=str(params_signature), rule_version=int(rule_version),
                )
            row = connection.execute(
                "SELECT settlement_id FROM condition_settlements WHERE condition_id=? AND issue=?",
                (str(condition_id), str(issue)),
            ).fetchone()
        return int(row[0])

    def list_pending_predictions(self, *, include_records: bool = True) -> list[dict[str, Any]]:
        with self._connect() as connection:
            from .prediction_integrity import exclusion_sql
            rows = connection.execute(
                f"""SELECT p.*, g.condition_name, g.condition_params,
                          e.condition_params AS frozen_params, e.snapshot_sha256
                   FROM condition_predictions p
                   JOIN generated_conditions g ON g.condition_id=p.condition_id
                   LEFT JOIN condition_state s ON s.condition_id=p.condition_id
                   LEFT JOIN condition_prediction_evidence e ON e.prediction_id=p.prediction_id
                   WHERE p.prediction_status='PENDING'
                     AND {exclusion_sql(connection, 'p.condition_id', 'p.issue')}
                     AND COALESCE(s.active, 1)=1 AND COALESCE(s.deleted, 0)=0
                   ORDER BY CAST(p.issue AS INTEGER), p.condition_id"""
            ).fetchall()
            snapshots = {}
            for row in rows if include_records else ():
                digest = row["snapshot_sha256"]
                if digest and digest not in snapshots:
                    saved = connection.execute("SELECT input_records FROM condition_input_snapshots WHERE snapshot_sha256=?", (digest,)).fetchone()
                    snapshots[digest] = json.loads(saved[0]) if saved else None
        output = []
        for row in rows:
            item = dict(row)
            item["frozen_records"] = snapshots.get(item.get("snapshot_sha256"))
            for key in ("prediction", "condition_params", "frozen_params"):
                try:
                    item[key] = json.loads(item[key] or "null")
                except (TypeError, ValueError):
                    pass
            output.append(item)
        return output

    def latest_prediction_records(
        self,
        condition_ids: list[str] | tuple[str, ...] | None = None,
        *,
        issue: str | None = None,
        include_flagged: bool = False,
    ) -> dict[str, dict[str, Any]]:
        """Return the newest persisted prediction for each requested condition."""

        ids = tuple(dict.fromkeys(str(value) for value in (condition_ids or ()) if value))
        clauses: list[str] = []
        parameters: list[Any] = []
        if ids:
            clauses.append(f"p.condition_id IN ({','.join('?' for _ in ids)})")
            parameters.extend(ids)
        if issue is not None:
            clauses.append("p.issue=?")
            parameters.append(str(issue))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as connection:
            from .prediction_integrity import exclusion_sql, validity_records
            flagged = validity_records(connection) if include_flagged else {}
            rows = connection.execute(
                f"""SELECT p.*
                    FROM condition_predictions p
                    {where}
                      {'AND' if where else 'WHERE'} p.prediction_id=(
                          SELECT MAX(newest.prediction_id)
                          FROM condition_predictions newest
                          WHERE newest.condition_id=p.condition_id
                          {"AND newest.issue=p.issue" if issue is not None else ""}
                      )
                      AND {'1=1' if include_flagged else exclusion_sql(connection, 'p.condition_id', 'p.issue')}
                    ORDER BY p.condition_id""",
                parameters,
            ).fetchall()
        output: dict[str, dict[str, Any]] = {}
        for row in rows:
            item = dict(row)
            try:
                item["prediction"] = json.loads(item.get("prediction") or "null")
            except (TypeError, ValueError):
                pass
            marker = flagged.get((str(item['condition_id']), str(item['issue'])))
            if marker:
                item['original_prediction_status'] = item['prediction_status']
                item['prediction_status'] = marker['validity']
                item['prediction_reason'] = marker['reason']
                item['prediction'] = None
            output[str(item["condition_id"])] = item
        return output

    def settlement_count(self, condition_id: str, issue: str | None = None) -> int:
        with self._connect() as connection:
            from .prediction_integrity import exclusion_sql
            valid = exclusion_sql(connection, 's.condition_id', 's.issue')
            if issue is None:
                row = connection.execute(
                    f"SELECT COUNT(*) FROM condition_settlements s WHERE condition_id=? AND {valid}",
                    (str(condition_id),),
                ).fetchone()
            else:
                row = connection.execute(
                    f"SELECT COUNT(*) FROM condition_settlements s WHERE condition_id=? AND issue=? AND {valid}",
                    (str(condition_id), str(issue)),
                ).fetchone()
        return int(row[0])

    def save_gui_run(self, record: dict[str, Any]) -> str:
        """Persist GUI operation metadata in the isolated lab database."""
        run_id = str(record["gui_run_id"])
        with self._connect() as connection:
            connection.execute(
                """INSERT OR REPLACE INTO experiment_gui_runs
                (gui_run_id, started_at, experiment_type, parameters, snapshot_id,
                 status, result_summary, error_message)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id,
                    str(record.get("started_at") or ""),
                    str(record.get("experiment_type") or ""),
                    self._json(record.get("parameters") or {}),
                    str(record.get("snapshot_id") or ""),
                    str(record.get("status") or ""),
                    self._json(record.get("result_summary") or {}),
                    str(record.get("error_message") or ""),
                ),
            )
        return run_id

    def save_generated_conditions(
        self, conditions: list[StrategyCondition], *, test_period: str, status: str = "RUNNING",
        new_only: bool = False, population_version: str | None = None,
        validity_version: str | None = None,
    ) -> int:
        """Store generated candidates in the isolated Strategy Lab database."""
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        from .condition_retention import semantic_signature
        saved = 0
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if population_version is not None and population_version != self._population_version(connection):
                raise ValueError("条件库已被其他任务更新，请重新生成剩余数量")
            if validity_version is not None:
                from .prediction_integrity import statistics_source_version
                if validity_version != statistics_source_version(connection, ""):
                    raise ValueError("历史数据正在更新，请稍后重新生成条件")
            existing = {}
            for row in connection.execute("""SELECT g.condition_id, g.condition_params
                    FROM generated_conditions g LEFT JOIN condition_state s
                    ON s.condition_id=g.condition_id WHERE COALESCE(s.deleted,0)=0
                    ORDER BY g.created_at,g.condition_id"""):
                existing.setdefault(semantic_signature(json.loads(row[1])), str(row[0]))
            for condition in conditions:
                key = semantic_signature(condition.params, condition.data_source)
                if new_only and (key in existing or connection.execute(
                        "SELECT 1 FROM generated_conditions WHERE condition_id=?",
                        (condition.condition_id,)).fetchone()):
                    continue
                if key in existing and existing[key] != condition.condition_id:
                    continue
                if connection.execute("SELECT 1 FROM retired_generated_conditions WHERE condition_id=?",
                                      (condition.condition_id,)).fetchone():
                    continue
                connection.execute(
                    """INSERT OR REPLACE INTO generated_conditions
                    (condition_id, condition_name, condition_params, test_period, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, COALESCE((SELECT created_at FROM generated_conditions WHERE condition_id=?), ?), ?)""",
                    (
                        condition.condition_id,
                        condition.name,
                        self._json(dict(condition.params)),
                        str(test_period),
                        str(status),
                        condition.condition_id,
                        now,
                        now,
                    ),
                )
                self._upsert_state_connection(
                    connection,
                    condition.condition_id,
                    params_signature=self.params_signature(dict(condition.params)),
                    rule_version=int(dict(condition.params).get("rule_version") or 0) or None,
                )
                existing[key] = condition.condition_id
                saved += 1
        return saved

    @staticmethod
    def _population_version(connection):
        rows = [tuple(row) for row in connection.execute("""SELECT g.condition_id,g.condition_params
            FROM generated_conditions g LEFT JOIN condition_state s ON s.condition_id=g.condition_id
            WHERE COALESCE(s.deleted,0)=0 ORDER BY g.condition_id""")]
        return hashlib.sha256(json.dumps(rows, ensure_ascii=True).encode()).hexdigest()

    def generated_population_version(self):
        with self._connect() as connection:
            return self._population_version(connection)

    def generated_condition_signatures(self) -> set[str]:
        """Read all active rule identities, independently of the page row limit."""
        from .condition_retention import semantic_signature
        with self._connect() as connection:
            return {semantic_signature(json.loads(row[0])) for row in connection.execute(
                """SELECT g.condition_params FROM generated_conditions g
                   LEFT JOIN condition_state s ON s.condition_id=g.condition_id
                   WHERE COALESCE(s.deleted,0)=0""")}

    def retire_generated_conditions(self, conditions, *, reason: str, validity_version=None) -> list[str]:
        """Remove definitions/derived caches, retain original forecast evidence and IDs."""
        removed = []
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if validity_version is not None:
                from .prediction_integrity import statistics_source_version
                if statistics_source_version(connection, "") != validity_version:
                    return []
            for condition in conditions:
                row = connection.execute("SELECT condition_params,created_at FROM generated_conditions WHERE condition_id=?",
                                         (condition.condition_id,)).fetchone()
                if row is None or self.params_signature(json.loads(row[0])) != self.params_signature(dict(condition.params)):
                    continue
                connection.execute("INSERT OR IGNORE INTO retired_generated_conditions VALUES (?,?,?,?)",
                                   (condition.condition_id, row[1], reason, self._utc_now()))
                self._upsert_state_connection(connection, condition.condition_id, deleted=1, active=0, favorite=0)
                for table in ("generated_conditions", "condition_statistics", "condition_observations"):
                    connection.execute(f"DELETE FROM {table} WHERE condition_id=?", (condition.condition_id,))
                removed.append(condition.condition_id)
        return removed

    def deduplicate_generated_conditions(self) -> list[str]:
        from .condition_retention import semantic_signature
        # Oldest identity wins so references and the display ID remain stable.
        items = sorted(self.list_generated_conditions(10000),
                       key=lambda item: (item["created_at"], item["condition_id"]))
        seen = set()
        duplicates = []
        for item in items:
            params = dict(item.get("condition_params") or {})
            key = semantic_signature(params)
            if key in seen:
                duplicates.append(StrategyCondition(item["condition_id"], item["condition_name"], params))
            else:
                seen.add(key)
        return self.retire_generated_conditions(duplicates, reason="DUPLICATE_RULE") if duplicates else []

    def retired_condition_ids(self) -> set[str]:
        with self._connect() as connection:
            if not connection.execute("SELECT 1 FROM sqlite_master WHERE name='retired_generated_conditions'").fetchone():
                return set()
            return {str(row[0]) for row in connection.execute("SELECT condition_id FROM retired_generated_conditions")}

    def update_generated_condition_status(self, condition_ids: list[str], status: str) -> int:
        """Persist lifecycle state produced by the real workflow."""
        ids = [str(item) for item in condition_ids if item]
        if not ids:
            return 0
        with self._connect() as connection:
            connection.executemany(
                "UPDATE generated_conditions SET status=?, updated_at=? WHERE condition_id=?",
                [(str(status), datetime.now().astimezone().isoformat(timespec="seconds"), item) for item in ids],
            )
        return len(ids)

    def list_generated_conditions(self, limit: int = 10000) -> list[dict[str, Any]]:
        with self._connect() as connection:
            from .prediction_integrity import validity_records
            flagged = validity_records(connection)
            display_ids = self.condition_display_ids_from_connection(connection)
            rows = connection.execute(
                """SELECT g.*, s.favorite, s.active, s.deleted,
                          s.last_prediction_issue, s.last_prediction,
                          s.last_prediction_status, s.last_settled_issue,
                          s.source_version, s.params_signature, s.rule_version
                   FROM generated_conditions g
                   LEFT JOIN condition_state s ON s.condition_id=g.condition_id
                   WHERE COALESCE(s.deleted, 0)=0
                   ORDER BY g.created_at DESC, g.condition_id LIMIT ?""",
                (max(1, int(limit)),),
            ).fetchall()
        output = []
        for row in rows:
            item = self._marked_state(dict(row), flagged)
            item["display_id"] = display_ids.get(
                str(item.get("condition_id") or ""),
                str(item.get("condition_id") or ""),
            )
            try:
                item["condition_params"] = json.loads(item["condition_params"] or "{}")
            except (TypeError, ValueError):
                item["condition_params"] = {}
            output.append(item)
        return output

    def save_condition_observations(self, condition_id: str, rows: list[dict[str, Any]]) -> int:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        with self._connect() as connection:
            for row in rows:
                connection.execute(
                    """INSERT OR IGNORE INTO condition_observations
                    (condition_id, issue_no, prediction, actual, outcome, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        str(condition_id),
                        str(row.get("issue_no") or ""),
                        self._json(row.get("prediction") or ()),
                        str(row.get("actual") or ""),
                        str(row.get("outcome") or ""),
                        now,
                    ),
                )
        return len(rows)

    def rewrite_condition_observations(self, condition_id: str, rows: list[dict[str, Any]]) -> int:
        """Replace derived settlement rows while preserving prediction/actual.

        Observations are an isolated lab projection, not source history.  A
        rule-version migration may therefore rebuild this projection without
        touching VIP100/YU28 data or regenerating any prediction.
        """
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM condition_observations WHERE condition_id=?",
                (str(condition_id),),
            )
            for row in rows:
                connection.execute(
                    """INSERT INTO condition_observations
                    (condition_id, issue_no, prediction, actual, outcome, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        str(condition_id),
                        str(row.get("issue_no") or ""),
                        self._json(row.get("prediction") or ""),
                        str(row.get("actual") or ""),
                        str(row.get("outcome") or ""),
                        now,
                    ),
                )
        return len(rows)

    def save_statistics_batch(
        self,
        conditions: list[StrategyCondition],
        metrics: dict[str, dict[str, Any]],
        *,
        period: Any = None,
        source_version: str = "",
        persist_records: bool = True,
    ) -> int:
        """Persist one exact period/source projection in a single transaction."""
        now = self._utc_now()
        normalized_period = self.period_key(period)
        saved = 0
        with self._connect() as connection:
            from .prediction_integrity import statistics_source_version
            source_version = statistics_source_version(connection, source_version)
            for condition in conditions:
                condition_metrics = metrics.get(condition.condition_id) or {}
                if connection.execute("SELECT 1 FROM retired_generated_conditions WHERE condition_id=?",
                                      (condition.condition_id,)).fetchone():
                    continue
                if condition_metrics.get("legacy_rule"):
                    continue
                signature = self.params_signature(dict(condition.params))
                rule_version = int(condition.params.get("rule_version") or 2)
                connection.execute(
                    """INSERT INTO condition_statistics
                    (condition_id, period_key, source_version, params_signature,
                     rule_version, participation_count, hit_count, miss_count,
                     accuracy, max_hit_streak, max_miss_streak, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(condition_id, period_key, source_version,
                                params_signature, rule_version)
                    DO UPDATE SET
                        participation_count=excluded.participation_count,
                        hit_count=excluded.hit_count,
                        miss_count=excluded.miss_count,
                        accuracy=excluded.accuracy,
                        max_hit_streak=excluded.max_hit_streak,
                        max_miss_streak=excluded.max_miss_streak,
                        updated_at=excluded.updated_at""",
                    (
                        condition.condition_id,
                        normalized_period,
                        str(source_version),
                        signature,
                        rule_version,
                        int(condition_metrics.get("participation_count") or 0),
                        int(condition_metrics.get("hit_count") or 0),
                        int(condition_metrics.get("miss_count") or 0),
                        condition_metrics.get("accuracy"),
                        int(condition_metrics.get("max_hit_streak") or 0),
                        int(condition_metrics.get("max_miss_streak") or 0),
                        now,
                    ),
                )
                if persist_records:
                    connection.execute(
                        "DELETE FROM condition_observations WHERE condition_id=?",
                        (condition.condition_id,),
                    )
                    rows = list(condition_metrics.get("records") or ())
                    connection.executemany(
                        """INSERT INTO condition_observations
                        (condition_id, issue_no, prediction, actual, outcome, created_at)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                        [
                            (
                                condition.condition_id,
                                str(row.get("issue_no") or ""),
                                self._json(row.get("prediction") or ""),
                                str(row.get("actual") or ""),
                                str(row.get("outcome") or ""),
                                now,
                            )
                            for row in rows
                        ],
                    )
                self._upsert_state_connection(
                    connection,
                    condition.condition_id,
                    last_backtest_at=now,
                    source_version=str(source_version),
                    params_signature=signature,
                    rule_version=rule_version,
                )
                connection.execute(
                    "UPDATE generated_conditions SET status='PASS', updated_at=? WHERE condition_id=?",
                    (now, condition.condition_id),
                )
                saved += 1
        return saved

    def statistics_cache_many(
        self,
        requests: list[dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        """Read only exact cache identities; stale source/period rows never match."""
        normalized = []
        for request in requests:
            condition_id = str(request.get("condition_id") or request.get("id") or "")
            if not condition_id:
                continue
            params = dict(request.get("condition_params") or request.get("params") or {})
            normalized.append(
                (
                    condition_id,
                    self.period_key(request.get("period", request.get("test_period"))),
                    str(request.get("source_version") or ""),
                    str(request.get("params_signature") or self.params_signature(params)),
                    int(request.get("rule_version") or params.get("rule_version") or 2),
                )
            )
        if not normalized:
            return {}
        with self._connect() as connection:
            from .prediction_integrity import statistics_source_version
            versions = {source: statistics_source_version(connection, source)
                        for source in {item[2] for item in normalized}}
            normalized = [(*item[:2], versions[item[2]], *item[3:])
                          for item in normalized]
            # Query the complete cache identity in SQLite.  The previous
            # implementation fetched every period/source row for each
            # condition and filtered it in Python, which made a 1,300-row
            # library read roughly 120k rows.  Keep batches below SQLite's
            # variable limit while preserving the original dict return shape.
            exact: dict[tuple[str, str, str, str, int], dict[str, Any]] = {}
            batch_size = 180
            for start in range(0, len(normalized), batch_size):
                batch = normalized[start : start + batch_size]
                values_sql = ",".join("(?,?,?,?,?)" for _ in batch)
                values: list[Any] = []
                for item in batch:
                    values.extend(item)
                rows = connection.execute(
                    f"""WITH requested(condition_id, period_key, source_version,
                                      params_signature, rule_version) AS (
                             VALUES {values_sql}
                         )
                         SELECT cs.*
                           FROM condition_statistics AS cs
                           JOIN requested AS r
                             ON cs.condition_id = r.condition_id
                            AND cs.period_key = r.period_key
                            AND cs.source_version = r.source_version
                            AND cs.params_signature = r.params_signature
                            AND cs.rule_version = r.rule_version""",
                    values,
                ).fetchall()
                for row in rows:
                    key = (
                        str(row["condition_id"]),
                        str(row["period_key"]),
                        str(row["source_version"]),
                        str(row["params_signature"]),
                        int(row["rule_version"]),
                    )
                    exact[key] = dict(row)
        result: dict[str, dict[str, Any]] = {}
        for key in normalized:
            condition_id = key[0]
            if condition_id and key in exact:
                result[condition_id] = exact[key]
        return result

    def condition_outcomes_batch(
        self, condition_ids: list[str]
    ) -> dict[str, list[bool]]:
        ids = [str(value) for value in condition_ids if value]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        with self._connect() as connection:
            from .prediction_integrity import exclusion_sql
            rows = connection.execute(
                f"""SELECT condition_id, outcome FROM condition_observations o
                    WHERE condition_id IN ({placeholders})
                      AND outcome IN ('命中', '错误')
                      AND {exclusion_sql(connection, 'o.condition_id', 'o.issue_no')}
                    ORDER BY condition_id, CAST(issue_no AS INTEGER), observation_id""",
                ids,
            ).fetchall()
        output = {condition_id: [] for condition_id in ids}
        for condition_id, outcome in rows:
            output.setdefault(str(condition_id), []).append(str(outcome) == "命中")
        return output

    def save_simulation_run(self, record: dict[str, Any]) -> str:
        with self._connect() as connection:
            connection.execute(
                """INSERT OR REPLACE INTO simulation_runs
                (simulation_id, condition_ids, parameters, result_summary, created_at)
                VALUES (?, ?, ?, ?, ?)""",
                (
                    str(record["simulation_id"]),
                    self._json(record.get("condition_ids") or []),
                    self._json(record.get("parameters") or {}),
                    self._json(record.get("result_summary") or {}),
                    str(record.get("created_at") or ""),
                ),
            )
        return str(record["simulation_id"])

    def save_auto_run(self, record: dict[str, Any]) -> str:
        run_id = str(record["run_id"])
        with self._connect() as connection:
            connection.execute(
                """INSERT OR REPLACE INTO strategy_auto_runs
                (run_id, started_at, finished_at, status, data_status,
                 search_count, pass_count, fail_count, top_strategies,
                 frozen_strategy_status, warnings, report_json, report_html,
                 error_message)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id,
                    str(record.get("started_at") or ""),
                    str(record.get("finished_at") or ""),
                    str(record.get("status") or ""),
                    self._json(record.get("data_status") or {}),
                    int(record.get("search_count") or 0),
                    int(record.get("pass_count") or 0),
                    int(record.get("fail_count") or 0),
                    self._json(record.get("top_strategies") or []),
                    self._json(record.get("frozen_strategy_status") or []),
                    self._json(record.get("warnings") or []),
                    str(record.get("report_json") or ""),
                    str(record.get("report_html") or ""),
                    str(record.get("error_message") or ""),
                ),
            )
        return run_id

    def get_last_auto_run(self, *, successful_only: bool = False) -> dict[str, Any] | None:
        where = "WHERE status = 'PASS'" if successful_only else ""
        with self._connect() as connection:
            row = connection.execute(
                f"""SELECT * FROM strategy_auto_runs {where}
                ORDER BY started_at DESC, run_id DESC LIMIT 1"""
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        for field, fallback in (
            ("data_status", {}),
            ("top_strategies", []),
            ("frozen_strategy_status", []),
            ("warnings", []),
        ):
            try:
                result[field] = json.loads(result[field])
            except (TypeError, ValueError):
                result[field] = fallback
        return result

    def save_auto_schedule(
        self,
        *,
        enabled: bool,
        run_time: str,
        next_run: str,
        updated_at: str,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO strategy_auto_schedule
                (schedule_id, enabled, run_time, next_run, updated_at)
                VALUES (1, ?, ?, ?, ?)
                ON CONFLICT(schedule_id) DO UPDATE SET
                    enabled=excluded.enabled,
                    run_time=excluded.run_time,
                    next_run=excluded.next_run,
                    updated_at=excluded.updated_at""",
                (int(enabled), run_time, next_run, updated_at),
            )

    def get_auto_schedule(self) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM strategy_auto_schedule WHERE schedule_id = 1"
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["enabled"] = bool(result["enabled"])
        return result

    def save_experiment(self, experiment: ExperimentResult) -> str:
        with self._connect() as connection:
            connection.execute(
                """INSERT OR REPLACE INTO experiments
                (experiment_id, data_source, train_ratio, train_issue_range,
                 validation_issue_range, created_at) VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    experiment.experiment_id,
                    experiment.data_source,
                    experiment.train_ratio,
                    self._json(experiment.train_issue_range),
                    self._json(experiment.validation_issue_range),
                    experiment.created_at,
                ),
            )
            connection.execute(
                "DELETE FROM experiment_candidates WHERE experiment_id = ?",
                (experiment.experiment_id,),
            )
            for rank, candidate in enumerate(experiment.candidates, start=1):
                connection.execute(
                    """INSERT INTO experiment_candidates
                    (experiment_id, rank_no, condition_id, condition_name,
                     condition_params, training_result, validation_result,
                     overall_result, walk_forward_result, score, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        experiment.experiment_id,
                        rank,
                        candidate.condition.condition_id,
                        candidate.condition.name,
                        self._json(dict(candidate.condition.params)),
                        self._json(candidate.train.to_dict()),
                        self._json(candidate.validation.to_dict()),
                        self._json(candidate.overall.to_dict()),
                        self._json([window.to_dict() for window in candidate.walk_forward]),
                        candidate.score,
                        candidate.status,
                    ),
                )
        return experiment.experiment_id

    def save_strategy(
        self,
        experiment_id: str,
        candidate: CandidateResult,
        strategy_name: str | None = None,
    ) -> int:
        name = (strategy_name or candidate.condition.name).strip()
        if not name:
            raise ValueError("策略名称不能为空")
        with self._connect() as connection:
            cursor = connection.execute(
                """INSERT INTO saved_strategies
                (experiment_id, condition_id, strategy_name, data_source,
                 condition_params, training_result, validation_result)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    experiment_id,
                    candidate.condition.condition_id,
                    name,
                    candidate.condition.data_source,
                    self._json(dict(candidate.condition.params)),
                    self._json(candidate.train.to_dict()),
                    self._json(candidate.validation.to_dict()),
                ),
            )
            return int(cursor.lastrowid)

    def save_filter_results(
        self,
        experiment_id: str,
        decisions: tuple[FilterDecision, ...] | list[FilterDecision],
        config: FilterConfig,
    ) -> int:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM strategy_filters WHERE experiment_id = ?",
                (experiment_id,),
            )
            for decision in decisions:
                connection.execute(
                    """INSERT INTO strategy_filters
                    (experiment_id, condition_id, passed, reasons, filter_config,
                     walk_forward_pass_ratio) VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        experiment_id,
                        decision.candidate.condition.condition_id,
                        int(decision.passed),
                        self._json(list(decision.reasons)),
                        self._json(config.to_dict()),
                        decision.walk_forward_pass_ratio,
                    ),
                )
        return len(decisions)

    def save_rankings(
        self,
        experiment_id: str,
        rankings: tuple[RankingEntry, ...] | list[RankingEntry],
        weights: RankingWeights,
    ) -> int:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM strategy_rankings WHERE experiment_id = ?",
                (experiment_id,),
            )
            for entry in rankings:
                connection.execute(
                    """INSERT INTO strategy_rankings
                    (experiment_id, rank_no, condition_id, status, ranking_score,
                     ranking_metrics, ranking_weights) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        experiment_id,
                        entry.rank,
                        entry.candidate.condition.condition_id,
                        entry.status,
                        entry.ranking_score,
                        self._json(entry.to_dict()),
                        self._json(weights.to_dict()),
                    ),
                )
        return len(rankings)

    def find_cached_candidate(
        self,
        condition_params: Any,
        data_source: str,
    ) -> CandidateResult | None:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT c.*, e.data_source
                FROM experiment_candidates AS c
                JOIN experiments AS e ON e.experiment_id = c.experiment_id
                WHERE c.condition_params = ? AND e.data_source = ?
                ORDER BY e.created_at DESC, c.rank_no ASC
                LIMIT 1""",
                (self._json(dict(condition_params)), data_source),
            ).fetchone()
        return None if row is None else self._candidate_from_row(row)

    def save_search(
        self,
        search_id: str,
        search_config: Any,
        parameter_combinations: Any,
        runtime_seconds: float,
        result_summary: Any,
        created_at: str,
    ) -> str:
        with self._connect() as connection:
            connection.execute(
                """INSERT OR REPLACE INTO strategy_searches
                (search_id, search_config, parameter_combinations, runtime_seconds,
                 result_summary, created_at) VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    search_id,
                    self._json(search_config),
                    self._json(parameter_combinations),
                    float(runtime_seconds),
                    self._json(result_summary),
                    created_at,
                ),
            )
        return search_id

    def save_frozen_strategy(self, frozen: Any) -> str:
        snapshot = frozen.to_dict()
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO strategy_freeze
                (freeze_id, strategy_name, strategy_version, condition_id,
                 condition_params, training_result, validation_result, created_at,
                 status, frozen_at_issue) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    frozen.freeze_id,
                    frozen.strategy_name,
                    frozen.strategy_version,
                    frozen.condition_id,
                    self._json(snapshot["condition_params"]),
                    self._json(snapshot["training_result"]),
                    self._json(snapshot["validation_result"]),
                    frozen.created_at,
                    frozen.status,
                    frozen.frozen_at_issue,
                ),
            )
        return str(frozen.freeze_id)

    def list_frozen_strategies(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM strategy_freeze ORDER BY created_at DESC, freeze_id"
            ).fetchall()
        return [
            {
                **dict(row),
                "condition_params": json.loads(row["condition_params"]),
                "training_result": json.loads(row["training_result"]),
                "validation_result": json.loads(row["validation_result"]),
            }
            for row in rows
        ]

    def update_frozen_status(self, freeze_id: str, status: str) -> None:
        if status not in ("ACTIVE", "WATCH", "DISABLED"):
            raise ValueError(f"无效冻结状态：{status}")
        with self._connect() as connection:
            connection.execute(
                "UPDATE strategy_freeze SET status = ? WHERE freeze_id = ?",
                (status, freeze_id),
            )

    def save_tracking_result(self, result: Any, config: Any) -> str:
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO strategy_tracking
                (tracking_id, freeze_id, tracked_at, new_samples, recent_performance,
                 current_status, anomaly, reasons, tracking_config)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    result.tracking_id,
                    result.freeze_id,
                    result.tracked_at,
                    result.new_samples,
                    self._json(result.recent_performance.to_dict()),
                    result.current_status,
                    int(result.anomaly),
                    self._json(list(result.reasons)),
                    self._json(config),
                ),
            )
        return str(result.tracking_id)

    def save_comparison(self, comparison: Any) -> str:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM strategy_compare WHERE comparison_id = ?",
                (comparison.comparison_id,),
            )
            for row in comparison.rows:
                connection.execute(
                    """INSERT INTO strategy_compare
                    (comparison_id, freeze_id, comparison_snapshot, created_at)
                    VALUES (?, ?, ?, ?)""",
                    (
                        comparison.comparison_id,
                        row.freeze_id,
                        self._json(row.to_dict()),
                        comparison.created_at,
                    ),
                )
        return str(comparison.comparison_id)

    def experiment_count(self) -> int:
        with self._connect() as connection:
            row = connection.execute("SELECT COUNT(*) AS value FROM experiments").fetchone()
            return int(row["value"])

    def list_experiments(self, limit: int = 200) -> list[dict[str, Any]]:
        """Return persisted v1/search experiments for the history UI."""
        with self._connect() as connection:
            experiments = connection.execute(
                "SELECT * FROM experiments ORDER BY created_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            output: list[dict[str, Any]] = []
            for experiment in experiments:
                candidates = connection.execute(
                    "SELECT training_result, validation_result, status "
                    "FROM experiment_candidates WHERE experiment_id = ? ORDER BY rank_no",
                    (experiment["experiment_id"],),
                ).fetchall()
                train_rates: list[float] = []
                validation_rates: list[float] = []
                for candidate in candidates:
                    try:
                        train = json.loads(candidate["training_result"] or "{}")
                        validation = json.loads(candidate["validation_result"] or "{}")
                    except (TypeError, ValueError):
                        continue
                    if isinstance(train.get("hit_rate"), (int, float)):
                        train_rates.append(float(train["hit_rate"]))
                    if isinstance(validation.get("hit_rate"), (int, float)):
                        validation_rates.append(float(validation["hit_rate"]))
                output.append({
                    **dict(experiment),
                    "candidate_count": len(candidates),
                    "selected_count": sum(
                        str(candidate["status"]).upper() in {"PASS", "SELECTED", "优秀"}
                        for candidate in candidates
                    ),
                    "train_hit_rate": (
                        sum(train_rates) / len(train_rates) if train_rates else None
                    ),
                    "validation_hit_rate": (
                        sum(validation_rates) / len(validation_rates)
                        if validation_rates else None
                    ),
                })
        return output

    def get_experiment_detail(self, experiment_id: str) -> dict[str, Any] | None:
        """Return one v1 experiment and its top-ranked persisted candidate."""

        with self._connect() as connection:
            experiment = connection.execute(
                "SELECT * FROM experiments WHERE experiment_id = ?",
                (str(experiment_id),),
            ).fetchone()
            if experiment is None:
                return None
            candidate = connection.execute(
                """SELECT * FROM experiment_candidates
                   WHERE experiment_id = ?
                   ORDER BY rank_no ASC LIMIT 1""",
                (str(experiment_id),),
            ).fetchone()
        result: dict[str, Any] = {"experiment": dict(experiment), "candidate": None}
        if candidate is not None:
            decoded = dict(candidate)
            for field in (
                "condition_params",
                "training_result",
                "validation_result",
                "overall_result",
                "walk_forward_result",
            ):
                try:
                    decoded[field] = json.loads(decoded.get(field) or "{}")
                except (TypeError, ValueError):
                    decoded[field] = {} if field != "walk_forward_result" else []
            result["candidate"] = decoded
        return result

    def list_experiment_conditions(self, experiment_id: str) -> list[StrategyCondition]:
        """Restore every persisted candidate for a reproducible GUI rerun."""
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT condition_id, condition_name, condition_params
                   FROM experiment_candidates
                   WHERE experiment_id = ? ORDER BY rank_no ASC""",
                (str(experiment_id),),
            ).fetchall()
        output: list[StrategyCondition] = []
        for row in rows:
            try:
                params = json.loads(row["condition_params"] or "{}")
            except (TypeError, ValueError):
                params = {}
            output.append(
                StrategyCondition(
                    str(row["condition_id"]),
                    str(row["condition_name"] or row["condition_id"]),
                    params,
                )
            )
        return output

    def list_gui_runs(self, limit: int = 200) -> list[dict[str, Any]]:
        """Return isolated GUI run metadata without touching product data."""

        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM experiment_gui_runs ORDER BY started_at DESC, gui_run_id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        output: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            for field, fallback in (("parameters", {}), ("result_summary", {})):
                try:
                    item[field] = json.loads(item.get(field) or "{}")
                except (TypeError, ValueError):
                    item[field] = fallback
            output.append(item)
        return output

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    @staticmethod
    def _metrics_from_dict(value: dict[str, Any]) -> EvaluationMetrics:
        payload = dict(value)
        payload["details"] = tuple(dict(item) for item in payload.get("details") or ())
        return EvaluationMetrics(**payload)

    @classmethod
    def _candidate_from_row(cls, row: sqlite3.Row) -> CandidateResult:
        train = json.loads(row["training_result"])
        validation = json.loads(row["validation_result"])
        overall = json.loads(row["overall_result"])
        windows = json.loads(row["walk_forward_result"])
        condition = StrategyCondition(
            condition_id=str(row["condition_id"]),
            name=str(row["condition_name"]),
            params=json.loads(row["condition_params"]),
            data_source=str(row["data_source"]),
        )
        return CandidateResult(
            condition=condition,
            train=cls._metrics_from_dict(train),
            validation=cls._metrics_from_dict(validation),
            overall=cls._metrics_from_dict(overall),
            walk_forward=tuple(
                WalkForwardWindow(
                    index=int(window["index"]),
                    train_issue_range=tuple(window["train_issue_range"]),
                    validation_issue_range=tuple(window["validation_issue_range"]),
                    train=cls._metrics_from_dict(window["train"]),
                    validation=cls._metrics_from_dict(window["validation"]),
                )
                for window in windows
            ),
            score=float(row["score"]),
            status=str(row["status"]),
        )


__all__ = ["DEFAULT_PATH", "StrategyLabStorage"]
