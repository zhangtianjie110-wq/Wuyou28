from __future__ import annotations

from collections import namedtuple
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import zipfile

import pytest

from app.backup import (
    create_backup_bundle,
    database_integrity,
    restore_backup_bundle,
)
from app.database import Database
from app.diagnostics import export_diagnostics
from app.protection import (
    DiskSpaceGuard,
    ProductionTestWriteError,
    SchemaMismatchError,
    ensure_database_creation_path,
    ensure_test_database_isolated,
    inspect_schema,
    prediction_display_guard,
    time_sanity,
)
from strategy_lab.storage import DEFAULT_PATH as STRATEGY_LAB_DEFAULT_PATH
from strategy_lab.storage import StrategyLabStorage


def _sqlite(path: Path, table: str = "sample") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, value TEXT)")
        connection.execute(f"INSERT INTO {table}(value) VALUES ('formal')")


def test_complete_backup_bundle_is_integrity_checked_and_retained(tmp_path: Path):
    data = tmp_path / "data"
    main = data / "le28.db"
    lab = data / "strategy_lab.db"
    research = data / "strategy_research.sqlite3"
    _sqlite(main)
    _sqlite(lab)
    _sqlite(research)

    bundles = []
    for _ in range(4):
        bundles.append(
            create_backup_bundle(
                main,
                tmp_path / "backup",
                strategy_db_path=research,
                retain=2,
                weekly_retain=1,
            )
        )

    live = sorted((tmp_path / "backup").glob("wuyou28_bundle_*"))
    assert len(live) == 2
    latest = live[-1]
    manifest = json.loads((latest / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["database_integrity"] is True
    assert all(manifest["sqlite_integrity"].values())
    assert database_integrity(latest / "database.sqlite3")
    assert database_integrity(latest / "databases" / "strategy_lab.db")
    assert database_integrity(latest / "strategy" / "strategy_research.sqlite3")


def test_corrupt_backup_is_rejected_before_restore(tmp_path: Path):
    main = tmp_path / "data" / "le28.db"
    _sqlite(main)
    bundle = create_backup_bundle(main, tmp_path / "backup")
    before = main.read_bytes()
    (bundle / "database.sqlite3").write_bytes(b"not a sqlite database")

    with pytest.raises(ValueError, match="哈希校验失败"):
        restore_backup_bundle(bundle, main, backup_dir=tmp_path / "safety")

    assert main.read_bytes() == before
    assert not list((tmp_path / "safety").glob("wuyou28_bundle_*"))


def test_disk_guard_reports_healthy_warning_and_critical():
    Usage = namedtuple("Usage", "total used free")
    values = iter(
        (
            Usage(100 * 1024**3, 80 * 1024**3, 20 * 1024**3),
            Usage(100 * 1024**3, 94 * 1024**3, 6 * 1024**3),
            Usage(100 * 1024**3, 99 * 1024**3, 1 * 1024**3),
        )
    )
    guard = DiskSpaceGuard(usage=lambda _path: next(values))
    result = guard.check({"logs": ".", "backup": ".", "runtime": "."})

    assert result["locations"]["logs"]["status"] == "HEALTHY"
    assert result["locations"]["backup"]["status"] == "WARNING"
    assert result["locations"]["runtime"]["status"] == "CRITICAL"
    assert result["status"] == "CRITICAL"


def test_time_and_prediction_guards_reject_future_stale_and_partial():
    now = datetime(2026, 10, 7, 12, tzinfo=timezone(timedelta(hours=8)))
    assert time_sanity(now.isoformat(), now=now)["status"] == "HEALTHY"
    assert time_sanity(now.isoformat(), now=now.astimezone(timezone.utc))["status"] == "WARNING"
    future = now + timedelta(minutes=20)
    assert time_sanity(future.isoformat(), now=now)["status"] == "CRITICAL"

    stale = SimpleNamespace(issue="100", predictions=tuple(range(100)))
    future_batch = SimpleNamespace(issue="103", predictions=tuple(range(100)))
    partial = SimpleNamespace(issue="102", predictions=tuple(range(99)))
    guard = prediction_display_guard("101", (stale, future_batch, partial))
    assert guard["status"] == "INCOMPLETE"
    assert guard["selected"] is partial
    assert guard["future_rejected"] == 1
    assert guard["stale_rejected"] == 1
    assert prediction_display_guard("101", ())["status"] == "WAITING"
    complete = SimpleNamespace(issue="102", predictions=tuple(range(100)))
    assert prediction_display_guard("101", (complete,))["status"] == "READY"


def test_test_mode_and_packaged_database_paths_are_isolated(tmp_path: Path, monkeypatch):
    formal = tmp_path / "formal"
    canonical = formal / "data" / "le28.db"
    isolated = tmp_path / "test" / "copy.db"
    monkeypatch.setenv("WUYOU28_TEST_MODE", "1")
    with pytest.raises(ProductionTestWriteError):
        ensure_test_database_isolated(
            canonical, canonical_path=canonical, formal_root=formal
        )
    ensure_test_database_isolated(
        isolated, canonical_path=canonical, formal_root=formal
    )

    monkeypatch.setattr("app.protection.sys.frozen", True, raising=False)
    with pytest.raises(FileNotFoundError):
        ensure_database_creation_path(
            tmp_path / "wrong" / "empty.db", canonical_path=canonical
        )
    existing_wrong = tmp_path / "wrong" / "existing-empty.db"
    existing_wrong.parent.mkdir(parents=True)
    existing_wrong.touch()
    with pytest.raises(FileNotFoundError):
        ensure_database_creation_path(existing_wrong, canonical_path=canonical)
    packaged_test = Path(tempfile.gettempdir()) / "wuyou28-packaged-test.db"
    monkeypatch.setenv("WUYOU28_PACKAGED_SELF_TEST", "1")
    ensure_database_creation_path(packaged_test, canonical_path=canonical)
    ensure_database_creation_path(canonical, canonical_path=canonical)


def test_frozen_dev_database_is_limited_to_disjoint_dev_home(tmp_path: Path, monkeypatch):
    formal_root = tmp_path / "local-app-data" / "无忧28"
    canonical = formal_root / "data" / "le28.db"
    dev_home = tmp_path / "candidate-preview" / "独立数据"
    formal_root.mkdir(parents=True)
    canonical.parent.mkdir()
    canonical.write_bytes(b"formal-database-sentinel")
    formal_queue = formal_root / "queue.json"
    formal_queue.write_bytes(b"formal-queue-sentinel")
    formal_user_data = formal_root / "config" / "settings.json"
    formal_user_data.parent.mkdir()
    formal_user_data.write_bytes(b"formal-user-data-sentinel")
    pointer = tmp_path / "install" / "current.json"
    pointer.parent.mkdir()
    pointer.write_bytes(b'{"build_id":"formal"}')
    protected_before = {
        path: path.read_bytes()
        for path in (canonical, formal_queue, formal_user_data, pointer)
    }

    monkeypatch.setattr("app.protection.sys.frozen", True, raising=False)
    monkeypatch.setenv("WUYOU28_APP_MODE", "DEV")
    monkeypatch.setenv("WUYOU28_DEV_HOME", str(dev_home))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local-app-data"))
    monkeypatch.delenv("WUYOU28_PACKAGED_SELF_TEST", raising=False)

    isolated_db = dev_home / "ui-only" / "ui_only.db"
    ensure_database_creation_path(isolated_db, canonical_path=canonical)
    database = Database(isolated_db)
    assert database.path.resolve() == isolated_db.resolve()
    assert isolated_db.is_file()

    # DEV mode cannot target the formal DB or arbitrary paths; normal runtime
    # retains its existing canonical-path allowance.
    with pytest.raises(FileNotFoundError, match="non-canonical runtime database"):
        ensure_database_creation_path(canonical, canonical_path=canonical)
    monkeypatch.setenv("WUYOU28_APP_MODE", "RUNTIME")
    ensure_database_creation_path(canonical, canonical_path=canonical)
    monkeypatch.setenv("WUYOU28_APP_MODE", "DEV")
    for rejected in (
        formal_root / "data" / "other.db",
        tmp_path / "outside-dev-home.db",
    ):
        with pytest.raises(FileNotFoundError, match="non-canonical runtime database"):
            ensure_database_creation_path(rejected, canonical_path=canonical)

    monkeypatch.setenv("WUYOU28_DEV_HOME", str(formal_root / "preview"))
    with pytest.raises(FileNotFoundError, match="non-canonical runtime database"):
        ensure_database_creation_path(
            formal_root / "preview" / "ui-only.db", canonical_path=canonical
        )

    assert {path: path.read_bytes() for path in protected_before} == protected_before


def test_frozen_runtime_hook_writes_version_log_inside_dev_home(
    tmp_path: Path, monkeypatch
):
    from app import runtime_manifest

    dev_home = tmp_path / "candidate-preview"
    local_appdata = tmp_path / "local-app-data"
    runtime_root = tmp_path / "runtime"
    runtime_root.mkdir()
    executable = runtime_root / "无忧28.exe"
    executable.touch()

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable))
    monkeypatch.setattr(
        runtime_manifest,
        "validate_runtime",
        lambda _root: (True, "DEV-ISOLATED"),
    )
    monkeypatch.setenv("WUYOU28_APP_MODE", "DEV")
    monkeypatch.setenv("WUYOU28_DEV_HOME", str(dev_home))
    monkeypatch.setenv("LOCALAPPDATA", str(local_appdata))

    runpy.run_path(
        str(Path(__file__).parents[1] / "packaging" / "qt_runtime_hook.py")
    )

    assert (dev_home / "logs" / "runtime.log").read_text(
        encoding="utf-8"
    ) == "RUNTIME_VERSION_MATCH DEV-ISOLATED\n"
    assert not (local_appdata / "无忧28" / "logs" / "runtime.log").exists()


def test_schema_guard_is_explicit_and_database_sets_version(tmp_path: Path):
    path = tmp_path / "database.db"
    db = Database(path)
    with db.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1

    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 0")
    migrated = Database(path)
    assert migrated.schema_state["status"] == "LEGACY"
    with migrated.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1

    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 99")
    with pytest.raises(SchemaMismatchError):
        inspect_schema(path, expected_version=1, required_tables=Database.REQUIRED_TABLES)

    malformed = tmp_path / "malformed.db"
    _sqlite(malformed)
    before = malformed.read_bytes()
    with pytest.raises(SchemaMismatchError):
        Database(malformed)
    assert malformed.read_bytes() == before

    lab = StrategyLabStorage(tmp_path / "strategy_lab.db")
    with sqlite3.connect(lab.path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == StrategyLabStorage.SCHEMA_VERSION


def test_implicit_strategy_lab_test_database_is_redirected_from_formal_path():
    storage = StrategyLabStorage()
    assert storage.path.resolve() != STRATEGY_LAB_DEFAULT_PATH.resolve()
    assert "Wuyou28-tests" in str(storage.path)


def test_diagnostic_zip_contains_status_not_databases_or_secrets(tmp_path: Path):
    main = tmp_path / "data" / "le28.db"
    lab = tmp_path / "data" / "strategy_lab.db"
    research = tmp_path / "data" / "strategy_research.sqlite3"
    for path in (main, lab, research):
        _sqlite(path)
    log = tmp_path / "wuyou28.log"
    log.write_text(
        "2026 ERROR password=hunter2 api_token=token-should-not-leak\n",
        encoding="utf-8",
    )

    gateway = SimpleNamespace(
        paths=SimpleNamespace(strategy_db=research),
        health=lambda: {
            "HEALTH_COMPONENTS": {
                name: "HEALTHY"
                for name in (
                    "VIP100",
                    "YU28",
                    "Database",
                    "Sync",
                    "Strategy Lab",
                    "Update",
                    "Disk",
                    "Time",
                    "Runtime",
                )
            },
            "api_key": "super-secret-value",
        },
    )
    result = export_diagnostics(
        tmp_path / "diagnostics",
        gateway=gateway,
        database_path=main,
        install_root=tmp_path / "install",
        log_path=log,
    )

    with zipfile.ZipFile(result) as archive:
        assert archive.namelist() == ["diagnostics.json"]
        text = archive.read("diagnostics.json").decode("utf-8")
    assert "hunter2" not in text
    assert "token-should-not-leak" not in text
    assert "super-secret-value" not in text
    assert "[REDACTED]" in text
    assert ".db\"" not in " ".join(zipfile.ZipFile(result).namelist())
