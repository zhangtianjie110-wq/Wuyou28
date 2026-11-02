from __future__ import annotations

from contextlib import closing
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from app.vip100_history_sync import (
    FrozenCanonicalReconstructor,
    HistorySyncCoordinator,
    PROTECTED_ALGORITHM_HASH,
    history_source_signature,
)
from app.backup import RestorePreconditionError, restore_block_marker_path
from app.integration.health import readonly_sqlite
from app.vip100_replay import ReplayStore
from strategy_lab.vip100_history import Vip100HistoryDataSource


def _draw_db(path, end: int) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE yu28_draws (nbr TEXT PRIMARY KEY, draw_time TEXT, number TEXT, combination TEXT)"
        )
        connection.executemany(
            "INSERT INTO yu28_draws VALUES (?, ?, ?, ?)",
            [
                (str(issue), f"2026-01-01T00:{issue % 60:02d}:00", "1+2+3=6", "小双")
                for issue in range(1, end + 1)
            ],
        )
        connection.commit()


def _payload(issue: int) -> dict:
    records = []
    for order in range(1, 101):
        formula = f"formula-{order}"
        records.append(
            {
                "algorithm_id": f"ALG-{order:03d}",
                "algorithm_order": order,
                "prediction": order % 28,
                "combination": ("大" if order % 2 else "小") + ("单" if order % 2 else "双"),
                "formula": formula,
                "formula_hash": hashlib.sha256(formula.encode()).hexdigest(),
            }
        )
    return {
        "target_issue": str(issue),
        "source_type": "RECONSTRUCTED",
        "engine_version": "VIP100LocalEngine/FROZEN_CANONICAL",
        "algorithm_hash": PROTECTED_ALGORITHM_HASH,
        "generated_at": "2026-01-01T00:00:00+00:00",
        "as_of_issue": str(issue - 1),
        "input_start_issue": str(issue - 7),
        "input_end_issue": str(issue - 1),
        "input_count": 7,
        "prediction_count": 100,
        "replay_version": "VIP100_REPLAY_V1",
        "input_snapshot_hash": f"snapshot-{issue}",
        "records": records,
    }


def _history_db(path, start: int = 8, end: int = 17) -> None:
    store = ReplayStore(path)
    store.initialize()
    connection = sqlite3.connect(path)
    try:
        for issue in range(start, end + 1):
            ReplayStore._write_batch(
                connection,
                _payload(issue),
                actual_result="1+2+3=6",
                actual_combination="小双",
            )
        connection.commit()
    finally:
        connection.close()


def _coordinator(tmp_path, gap: int, *, retention: int = 10, evaluator=None, replace=None):
    history = tmp_path / "vip100_history.sqlite3"
    draws = tmp_path / "le28.db"
    _history_db(history)
    _draw_db(draws, 17 + gap)
    if evaluator is None:
        evaluator = lambda formula, target, history, *, as_of=None: SimpleNamespace(
            prediction=(int(target) + len(formula)) % 28
        )
    reconstructor = FrozenCanonicalReconstructor(history, evaluator=evaluator)
    return HistorySyncCoordinator(
        history,
        draws,
        reconstructor=reconstructor,
        retention_limit=retention,
        replace=replace,
    ), history


@pytest.mark.parametrize("gap", [0, 1, 10, 100, 4524])
def test_incremental_matrix_is_isolated_and_future_safe(tmp_path, gap):
    coordinator, history = _coordinator(tmp_path, gap, retention=max(10, gap + 10))
    before = history.read_bytes()
    result = coordinator.sync()
    assert result.status == ("NOOP" if gap == 0 else "SUCCESS")
    assert result.appended_count == gap
    assert result.final_latest == str(17 + gap)
    assert result.future_leak_count == 0
    with sqlite3.connect(history) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        expected_rows = min(5000, 10 + gap)
        assert connection.execute("SELECT COUNT(*) FROM vip100_reconstructed_runs").fetchone()[0] == expected_rows
        assert connection.execute("SELECT COUNT(*) FROM vip100_reconstructed_predictions").fetchone()[0] == expected_rows * 100
        assert connection.execute(
            "SELECT COUNT(*) FROM vip100_reconstructed_runs WHERE as_of_issue>=target_issue OR input_end_issue>=target_issue"
        ).fetchone()[0] == 0
    if gap == 0:
        assert history.read_bytes() == before


def test_reconstruction_failure_keeps_last_known_good(tmp_path):
    def fail(formula, target, history, *, as_of=None):
        raise RuntimeError("injected reconstruction failure")

    coordinator, history = _coordinator(tmp_path, 1, evaluator=fail)
    before = history.read_bytes()
    assert coordinator.sync().status == "FAILED"
    assert history.read_bytes() == before


def test_current_history_still_prunes_old_rows(tmp_path):
    coordinator, history = _coordinator(tmp_path, 0, retention=5)
    result = coordinator.sync()
    assert result.status == "SUCCESS"
    assert result.appended_count == 0
    assert result.row_count == 5
    with closing(sqlite3.connect(history)) as db:
        assert db.execute("SELECT MIN(target_issue) FROM vip100_reconstructed_runs").fetchone()[0] == 13
    assert coordinator.sync().status == "NOOP"


@pytest.mark.parametrize("issue", [12, 17])
def test_partial_batch_is_rebuilt_even_when_latest_run_exists(tmp_path, issue):
    coordinator, history = _coordinator(tmp_path, 0)
    with closing(sqlite3.connect(history)) as db:
        db.execute("DELETE FROM vip100_reconstructed_predictions WHERE target_issue=? AND algorithm_order=50", (issue,))
        db.commit()
    result = coordinator.sync()
    assert result.status == "SUCCESS"
    assert result.appended_count == 1
    assert result.prediction_row_count == 1000
    assert coordinator.sync().status == "NOOP"


@pytest.mark.parametrize("mutation", [
    "UPDATE vip100_reconstructed_predictions SET formula=formula||'tampered' WHERE target_issue=12 AND algorithm_order=1",
    "UPDATE vip100_reconstructed_predictions SET hit=NULL WHERE target_issue=12 AND algorithm_order=1",
    "UPDATE vip100_reconstructed_predictions SET algorithm_id='CHANGED' WHERE target_issue=12 AND algorithm_order=1",
    "UPDATE vip100_reconstructed_runs SET actual_result='changed' WHERE target_issue=12",
])
def test_native_retained_comparison_rejects_changed_values(tmp_path, monkeypatch, mutation):
    coordinator, history = _coordinator(tmp_path, 1)
    before = history.read_bytes()
    validate = coordinator._validate_stage

    def tamper_stage(path, keep, latest):
        with closing(sqlite3.connect(path)) as db:
            db.execute(mutation)
            db.commit()
        return validate(path, keep, latest)

    monkeypatch.setattr(coordinator, "_validate_stage", tamper_stage)
    result = coordinator.sync()
    assert result.status == "FAILED"
    assert result.failure_stage == "stage_validation"
    assert "preserved records changed" in result.last_error
    assert history.read_bytes() == before


def test_sqlite_signature_preserves_existing_canonical_encoding(tmp_path):
    _, history = _coordinator(tmp_path, 0)
    with closing(sqlite3.connect(history)) as db:
        db.execute("UPDATE vip100_reconstructed_runs SET engine_version=?", ('中文 🧪 \\ \" \n \t \x01',))
        db.commit()
    digest = hashlib.sha256()
    with closing(sqlite3.connect(history)) as db:
        for table in ("vip100_reconstructed_predictions", "vip100_reconstructed_runs"):
            schema = db.execute("SELECT sql FROM sqlite_master WHERE name=?", (table,)).fetchone()[0]
            info = list(db.execute(f'PRAGMA table_info("{table}")'))
            columns = [row[1] for row in info if row[1] != "formula"]
            keys = [row[1] for row in sorted(info, key=lambda row: row[5]) if row[5]]
            digest.update(schema.encode("utf-8"))
            for row in db.execute(f'SELECT {",".join(columns)} FROM {table} ORDER BY {",".join(keys)}'):
                digest.update(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                digest.update(b"\n")
    assert history_source_signature(history) == "content-sha256:" + digest.hexdigest()
    equivalent = tmp_path / "equivalent.sqlite3"
    shutil.copy2(history, equivalent)
    assert history_source_signature(equivalent) == history_source_signature(history)
    with closing(sqlite3.connect(equivalent)) as db:
        db.execute("UPDATE vip100_reconstructed_predictions SET hit=NULL WHERE target_issue=12 AND algorithm_order=1")
        db.commit()
    assert history_source_signature(equivalent) != history_source_signature(history)


def test_cached_signature_cannot_bypass_recovery_block(tmp_path):
    _, history = _coordinator(tmp_path, 0)
    assert history_source_signature(history)
    restore_block_marker_path(history).write_text("{}", encoding="utf-8")
    with pytest.raises(RestorePreconditionError):
        history_source_signature(history)


def test_atomic_replace_failure_keeps_last_known_good(tmp_path):
    calls = 0

    def failing_replace(source, destination):
        nonlocal calls
        calls += 1
        raise OSError("injected atomic replace failure")

    coordinator, history = _coordinator(tmp_path, 1, replace=failing_replace)
    before = history.read_bytes()
    result = coordinator.sync()
    assert result.status == "FAILED"
    assert result.failure_stage == "publish"
    assert calls == 1
    assert history.read_bytes() == before


def test_transient_windows_replace_conflict_retries_and_succeeds(tmp_path, monkeypatch):
    calls = 0

    def flaky_replace(source, destination):
        nonlocal calls
        calls += 1
        if calls <= 2:
            error = PermissionError(13, "injected sharing conflict")
            error.winerror = 32
            raise error
        os.replace(source, destination)

    monkeypatch.setattr("app.vip100_history_sync.time.sleep", lambda _delay: None)
    coordinator, history = _coordinator(tmp_path, 1, replace=flaky_replace)

    result = coordinator.sync()

    assert result.status == "SUCCESS"
    assert calls == 3
    with sqlite3.connect(history) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_access_denied_is_not_retried_as_sharing_conflict(tmp_path, monkeypatch):
    calls = 0

    def locked_replace(_source, _destination):
        nonlocal calls
        calls += 1
        error = PermissionError(13, "injected access denied")
        error.winerror = 5
        raise error

    monkeypatch.setattr("app.vip100_history_sync.time.sleep", lambda _delay: None)
    coordinator, history = _coordinator(tmp_path, 1, replace=locked_replace)
    before = history.read_bytes()

    result = coordinator.sync()

    assert result.status == "FAILED"
    assert result.failure_stage == "publish"
    assert result.error_type == "PermissionError"
    assert calls == 1
    assert history.read_bytes() == before


def test_persistent_sharing_conflict_has_finite_retries(tmp_path, monkeypatch):
    calls = 0

    def locked_replace(_source, _destination):
        nonlocal calls
        calls += 1
        error = PermissionError(13, "injected persistent sharing conflict")
        error.winerror = 32
        raise error

    monkeypatch.setattr("app.vip100_history_sync.time.sleep", lambda _delay: None)
    coordinator, history = _coordinator(tmp_path, 1, replace=locked_replace)
    before = history.read_bytes()

    result = coordinator.sync()

    assert result.status == "FAILED"
    assert result.failure_stage == "publish"
    assert calls == 5
    assert history.read_bytes() == before


def test_sqlite_write_failure_rolls_back(tmp_path, monkeypatch):
    coordinator, history = _coordinator(tmp_path, 1)
    before = history.read_bytes()

    def fail_write(*args, **kwargs):
        raise sqlite3.OperationalError("injected sqlite write failure")

    monkeypatch.setattr(ReplayStore, "_write_batch", staticmethod(fail_write))
    assert coordinator.sync().status == "FAILED"
    assert history.read_bytes() == before


def test_integrity_failure_rolls_back(tmp_path):
    coordinator, history = _coordinator(tmp_path, 1)
    before = history.read_bytes()
    original_validate = coordinator._validate_stage

    def fail_validation(path, keep_issues, production_latest):
        raise RuntimeError("injected integrity failure")

    coordinator._validate_stage = fail_validation
    assert coordinator.sync().status == "FAILED"
    assert history.read_bytes() == before
    coordinator._validate_stage = original_validate


def test_post_replace_failure_restores_lkg(tmp_path, monkeypatch):
    coordinator, history = _coordinator(tmp_path, 1)
    before = history.read_bytes()
    original_validate = coordinator._validate_stage
    validations = 0

    def fail_published_validation(path, keep_issues, production_latest):
        nonlocal validations
        validations += 1
        if validations == 2:
            raise sqlite3.DatabaseError("injected post-publish validation failure")
        return original_validate(path, keep_issues, production_latest)

    monkeypatch.setattr(coordinator, "_validate_stage", fail_published_validation)
    result = coordinator.sync()

    assert result.status == "FAILED"
    assert result.failure_stage == "post_publish_validation"
    assert not result.recovery_blocked
    assert history.read_bytes() == before
    with sqlite3.connect(history) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


@pytest.mark.skipif(os.name != "nt", reason="Windows delete-share semantics")
def test_open_sqlite_reader_is_rejected_before_replace(tmp_path):
    replace_calls = 0

    def tracked_replace(source, destination):
        nonlocal replace_calls
        replace_calls += 1
        os.replace(source, destination)

    coordinator, history = _coordinator(tmp_path, 1, replace=tracked_replace)
    before = history.read_bytes()
    reader = sqlite3.connect(f"file:{history.resolve().as_posix()}?mode=ro", uri=True)
    try:
        reader.execute("SELECT COUNT(*) FROM vip100_reconstructed_runs").fetchone()
        result = coordinator.sync()
    finally:
        reader.close()

    assert result.status == "FAILED"
    assert result.failure_stage == "replacement_preflight"
    assert result.error_type == "PermissionError"
    assert replace_calls == 0
    assert history.read_bytes() == before


@pytest.mark.parametrize("suffix", ["-wal", "-shm"])
def test_sqlite_sidecars_are_rejected_before_replace(tmp_path, monkeypatch, suffix):
    coordinator, history = _coordinator(tmp_path, 1)
    sidecar = history.with_name(history.name + suffix)
    sidecar.write_bytes(b"unsafe-sidecar")

    with pytest.raises(Exception, match="SQLite sidecars exist"):
        coordinator._assert_replacement_ready()


def test_rollback_failure_blocks_history_readers(tmp_path, monkeypatch):
    replace_calls = 0

    def publish_then_fail_rollback(source, destination):
        nonlocal replace_calls
        replace_calls += 1
        if replace_calls == 1:
            os.replace(source, destination)
            return
        error = PermissionError(13, "injected rollback access denied")
        error.winerror = 5
        raise error

    coordinator, history = _coordinator(
        tmp_path, 1, replace=publish_then_fail_rollback
    )
    original_validate = coordinator._validate_stage
    validations = 0

    def fail_published_validation(path, keep_issues, production_latest):
        nonlocal validations
        validations += 1
        if validations == 2:
            raise sqlite3.DatabaseError("injected post-publish validation failure")
        return original_validate(path, keep_issues, production_latest)

    monkeypatch.setattr(coordinator, "_validate_stage", fail_published_validation)
    result = coordinator.sync()

    marker = restore_block_marker_path(history)
    assert result.status == "FAILED"
    assert result.failure_stage == "rollback"
    assert result.recovery_blocked
    assert result.cleanup_ok is False
    assert marker.is_file()
    assert result.evidence_path and os.path.isdir(result.evidence_path)
    with pytest.raises(RestorePreconditionError, match="恢复回滚失败标记"):
        Vip100HistoryDataSource(history).connect()
    with pytest.raises(RestorePreconditionError, match="恢复回滚失败标记"):
        with readonly_sqlite(history):
            pass


def test_cleanup_failure_preserves_stage_evidence(tmp_path, monkeypatch, caplog):
    coordinator, _history = _coordinator(tmp_path, 1)
    real_rmtree = shutil.rmtree

    def fail_cleanup(_path):
        error = PermissionError(13, "injected cleanup access denied")
        error.winerror = 5
        raise error

    monkeypatch.setattr("app.vip100_history_sync.shutil.rmtree", fail_cleanup)

    with caplog.at_level(logging.WARNING, logger="app.vip100_history_sync"):
        result = coordinator.sync()

    assert result.status == "SUCCESS"
    assert result.cleanup_ok is False
    assert result.evidence_path and os.path.isdir(result.evidence_path)
    assert "cleanup failed" in caplog.text
    # The test owns this isolated evidence directory and can remove it after
    # asserting that production code retained it for diagnosis.
    monkeypatch.undo()
    real_rmtree(result.evidence_path)


def test_single_flight_coalesces_second_request(tmp_path):
    started = threading.Event()
    release = threading.Event()

    def slow(formula, target, history, *, as_of=None):
        started.set()
        release.wait(5)
        return SimpleNamespace(prediction=(int(target) + len(formula)) % 28)

    coordinator, _history = _coordinator(tmp_path, 1, evaluator=slow)
    future = coordinator.sync_async()
    assert started.wait(5)
    assert coordinator.request_sync().status == "COALESCED"
    release.set()
    assert future.result(timeout=15).status in {"SUCCESS", "NOOP"}
