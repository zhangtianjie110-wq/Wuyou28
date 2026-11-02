from __future__ import annotations

import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

from app.integration.models import IntegrationPaths
from app.vip100_auto_recovery import Vip100AutoRecovery


def _paths(root: Path) -> IntegrationPaths:
    return IntegrationPaths(
        draw_db=root / "draws.db",
        draw_raw_inputs=root / "raw_inputs",
        vip100_production=root / "data" / "vip100_production_v2",
        vip100_hash_status=root / "data" / "vip100_v2_control" / "hash_status.json",
        strategy_db=root / "strategy.db",
        strategy_runtime_status=root / "runtime.json",
    )


def _resources(root: Path) -> None:
    production = root / "data" / "vip100_production_v2"
    production.mkdir(parents=True)
    (root / "data" / "vip100_v2_control").mkdir(parents=True)
    (root / "versions" / "VIP100_v2").mkdir(parents=True)
    (root / "versions" / "VIP100_v2" / "algorithms.json").write_text(
        json.dumps([{"algorithm_id": str(index)} for index in range(100)]),
        encoding="utf-8",
    )
    (root / "data" / "vip100_v2_control" / "hash_status.json").write_text(
        json.dumps({"status": "HASH_OK", "current_sha256": "h", "standard_sha256": "h"}),
        encoding="utf-8",
    )
    (root / "versions" / "VIP100_v2" / "lifecycle_state.json").write_text(
        json.dumps({"status": "FROZEN_VERIFIED", "algorithm_set_sha256": "h"}),
        encoding="utf-8",
    )
    (root / "vip100_production_v2.py").write_text("# test publisher\n", encoding="utf-8")


def test_offline_resources_are_validated_and_loop_is_started(tmp_path):
    _resources(tmp_path)
    calls = []

    class Process:
        pid = 12345

    def popen(command, **kwargs):
        calls.append((command, kwargs))
        return Process()

    result = Vip100AutoRecovery(_paths(tmp_path), popen=popen).recover()

    assert result["resource_status"] == "PASS"
    assert result["algorithm_count"] == 100
    assert result["hash_status"] == "HASH_OK"
    assert result["frozen_status"] == "FROZEN_VERIFIED"
    assert result["production_loop"]["started"] is True
    assert len(calls) == 1


def test_running_state_prevents_duplicate_start(tmp_path):
    _resources(tmp_path)
    lock = tmp_path / "data" / "vip100_production_v2" / "service.lock"
    lock.write_bytes(b"0")
    recovery = Vip100AutoRecovery(_paths(tmp_path))
    recovery._pid_running = lambda pid: True
    assert Vip100AutoRecovery._service_lock_held(lock) is False
    resources = recovery.locate_resources()
    assert resources is not None
    assert recovery._production_running(resources, {"status": "RUNNING", "pid": 12345}) is True


def test_lag_is_measured_against_next_prediction_issue():
    assert Vip100AutoRecovery._lag("3490806", "3490807") == 0
    assert Vip100AutoRecovery._lag("3490806", "3490806") == 1
    assert Vip100AutoRecovery._lag("3490806", "3490804") == 3


def test_draw_trigger_is_idempotent_for_complete_next_prediction(tmp_path):
    _resources(tmp_path)
    prediction = tmp_path / "data" / "vip100_production_v2" / "predictions" / "101.json"
    prediction.parent.mkdir(parents=True)
    prediction.write_text(
        json.dumps(
            {
                "issue": "101",
                "source": "VIP100_LOCAL_V2",
                "algorithm_hash": "h",
                "prediction_count": 100,
                "records": [
                    {"algorithm_id": f"algorithm-{index:03d}"}
                    for index in range(100)
                ],
            }
        ),
        encoding="utf-8",
    )
    calls = []
    recovery = Vip100AutoRecovery(
        _paths(tmp_path), runner=lambda *_args, **_kwargs: calls.append(True)
    )

    result = recovery.trigger_for_draw("100")

    assert result["status"] == "ALREADY_READY"
    assert result["target_issue"] == "101"
    assert calls == []


def test_active_run_loop_prevents_duplicate_run_once(tmp_path):
    _resources(tmp_path)
    calls = []
    recovery = Vip100AutoRecovery(
        _paths(tmp_path), runner=lambda *_args, **_kwargs: calls.append(True)
    )
    recovery._pid_running = lambda _pid: True
    production = tmp_path / "data" / "vip100_production_v2"
    (production / "state.json").write_text(
        json.dumps({"status": "RUNNING", "pid": 12345}), encoding="utf-8"
    )

    with Vip100AutoRecovery._exclusive_service_lock(
        production / "service.lock", create=True
    ) as acquired:
        assert acquired is True
        result = recovery.trigger_for_draw("100")

    assert result == {
        "status": "IN_PROGRESS",
        "target_issue": "101",
        "producer": "RUN_LOOP",
    }
    assert calls == []


def test_windows_lock_open_denial_is_treated_as_active_owner(tmp_path):
    lock = tmp_path / "service.lock"
    lock.write_bytes(b"1")

    with patch.object(Path, "open", side_effect=PermissionError(13, "access denied")):
        assert Vip100AutoRecovery._service_lock_held(lock) is True


def test_child_lock_race_is_reported_as_in_progress(tmp_path):
    _resources(tmp_path)
    calls = []

    def locked_child(*_args, **_kwargs):
        calls.append("child")
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "status": "IN_PROGRESS",
                    "producer": "LOCK_OWNER",
                    "executed": False,
                }
            ),
            stderr="",
        )

    recovery = Vip100AutoRecovery(
        _paths(tmp_path), runner=locked_child
    )
    result = recovery.trigger_for_draw("100")

    assert result == {
        "status": "IN_PROGRESS",
        "target_issue": "101",
        "producer": "LOCK_OWNER",
    }
    assert calls == ["child"]


def test_timeout_does_not_leave_gui_single_flight_guard_held(tmp_path):
    _resources(tmp_path)
    calls = []

    def timing_out_runner(*_args, **_kwargs):
        calls.append("timeout")
        raise subprocess.TimeoutExpired(["python", "run-once"], 180)

    recovery = Vip100AutoRecovery(_paths(tmp_path), runner=timing_out_runner)
    timed_out = recovery.trigger_for_draw("200")
    assert timed_out["status"] == "ERROR"
    assert "TimeoutExpired" in timed_out["error"]

    recovery._runner = lambda *_args, **_kwargs: calls.append("retry") or SimpleNamespace(
        returncode=0, stdout="", stderr=""
    )
    retried = recovery.trigger_for_draw("201")
    assert retried["status"] == "WAITING_INPUT"
    assert calls == ["timeout", "retry"]


def test_abnormal_exit_releases_lock_and_stale_file_is_reusable(tmp_path):
    _resources(tmp_path)
    lock = tmp_path / "data" / "vip100_production_v2" / "service.lock"
    lock.write_bytes(b"0")
    failing = Vip100AutoRecovery(
        _paths(tmp_path),
        runner=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("injected producer crash")
        ),
    )

    failed = failing.trigger_for_draw("300")

    assert failed["status"] == "ERROR"
    assert Vip100AutoRecovery._service_lock_held(lock) is False
    calls = []
    recovered = Vip100AutoRecovery(
        _paths(tmp_path),
        runner=lambda *_args, **_kwargs: calls.append(True)
        or SimpleNamespace(returncode=0, stderr=""),
    )
    result = recovered.trigger_for_draw("301")
    assert result["status"] == "WAITING_INPUT"
    assert calls == [True]
    assert Vip100AutoRecovery._service_lock_held(lock) is False


def test_successful_run_releases_service_lock(tmp_path):
    _resources(tmp_path)
    production = tmp_path / "data" / "vip100_production_v2"

    def successful_runner(*_args, **_kwargs):
        target = production / "predictions" / "401.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(
                {
                    "issue": "401",
                    "source": "VIP100_LOCAL_V2",
                    "algorithm_hash": "h",
                    "prediction_count": 100,
                    "records": [
                        {"algorithm_id": f"algorithm-{index:03d}"}
                        for index in range(100)
                    ],
                }
            ),
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0, stderr="")

    recovery = Vip100AutoRecovery(_paths(tmp_path), runner=successful_runner)

    result = recovery.trigger_for_draw("400")

    assert result["status"] == "READY"
    lock = production / "service.lock"
    assert Vip100AutoRecovery._service_lock_held(lock) is False


def test_run_once_timeout_records_last_child_stage_and_redacts_partial_output(tmp_path, caplog):
    _resources(tmp_path)
    run_id_box = {}

    def timeout_runner(_command, **kwargs):
        run_id = kwargs["env"]["VIP100_RUN_ID"]
        run_id_box["id"] = run_id
        diagnostic_path = Path(kwargs["env"]["VIP100_RUN_DIAGNOSTICS"])
        diagnostic_path.parent.mkdir(parents=True, exist_ok=True)
        diagnostic_path.write_text(
            json.dumps(
                {
                    "run_id": run_id,
                    "event": "heartbeat",
                    "stage": "queue_audit_ready_retry_processing",
                    "pid": 4321,
                    "target_issue": "101",
                    "queue_pending": 3,
                }
            ) + "\n",
            encoding="utf-8",
        )
        raise subprocess.TimeoutExpired(
            _command,
            180,
            output="token=do-not-log partial output",
            stderr=None,
        )

    recovery = Vip100AutoRecovery(_paths(tmp_path), runner=timeout_runner)
    result = recovery.trigger_for_draw("100")

    assert result["status"] == "ERROR"
    assert "TimeoutExpired after 180s" in result["error"]
    diagnostic_path = (
        tmp_path / "data" / "vip100_production_v2" / "diagnostics"
        / f"run-once-{run_id_box['id']}.jsonl"
    )
    events = [json.loads(line) for line in diagnostic_path.read_text(encoding="utf-8").splitlines()]
    timeout = next(event for event in events if event["event"] == "parent_timeout")
    assert timeout["exception_type"] == "TimeoutExpired"
    assert timeout["last_event"]["stage"] == "queue_audit_ready_retry_processing"
    assert timeout["last_event"]["queue_pending"] == 3
    assert "[REDACTED]" in timeout["partial_stdout"]["excerpt"]
    assert "do-not-log" not in caplog.text


def test_timeout_diagnostic_handles_missing_partial_output(tmp_path):
    _resources(tmp_path)

    def timeout_runner(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(["python", "run-once"], 180)

    recovery = Vip100AutoRecovery(_paths(tmp_path), runner=timeout_runner)
    result = recovery.trigger_for_draw("200")

    assert result["status"] == "ERROR"
    assert "TimeoutExpired after 180s" in result["error"]
    diagnostic_path = next(
        (tmp_path / "data" / "vip100_production_v2" / "diagnostics").glob("run-once-*.jsonl")
    )
    events = [
        json.loads(line)
        for line in diagnostic_path.read_text(encoding="utf-8").splitlines()
    ]
    timeout = next(event for event in events if event["event"] == "parent_timeout")
    assert timeout["partial_stdout"] == {"available": False, "length": 0, "excerpt": ""}
    assert timeout["partial_stderr"] == {"available": False, "length": 0, "excerpt": ""}


def test_timeout_diagnostic_write_failure_preserves_timeout(tmp_path, caplog):
    _resources(tmp_path)

    def timeout_runner(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(["python", "run-once"], 180)

    recovery = Vip100AutoRecovery(_paths(tmp_path), runner=timeout_runner)
    original_open = Path.open

    def deny_append(path, mode="r", *args, **kwargs):
        if "a" in mode and path.parent.name == "diagnostics":
            raise PermissionError("diagnostics denied")
        return original_open(path, mode, *args, **kwargs)

    with patch.object(Path, "open", new=deny_append):
        result = recovery.trigger_for_draw("201")

    assert result["status"] == "ERROR"
    assert "TimeoutExpired after 180s" in result["error"]
    assert "last_event=None" in result["error"]
    assert "diagnostic write failed" in caplog.text.lower()
