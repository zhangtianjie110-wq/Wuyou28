from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from app.integration.models import IntegrationPaths
from app.vip100_auto_recovery import Vip100AutoRecovery


def _production_module():
    resources = Vip100AutoRecovery(IntegrationPaths.from_environment()).locate_resources()
    if resources is None or not resources.script_path.is_file():
        pytest.skip("active VIP100 production source is not available")
    module_name = "wuyou28_vip100_production_diagnostics_test"
    spec = importlib.util.spec_from_file_location(module_name, resources.script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    # Match Python's normal script entry point: sibling guard/queue modules
    # live beside the active producer, outside this repository's import root.
    with pytest.MonkeyPatch.context() as isolated:
        isolated.syspath_prepend(str(resources.script_path.parent))
        spec.loader.exec_module(module)
    return module


def test_all_six_production_stages_record_start_end_and_exception(tmp_path):
    module = _production_module()
    diagnostic_path = tmp_path / "diagnostics.jsonl"
    module.DIAGNOSTICS_PATH = diagnostic_path
    module._DIAG_CONTEXT.clear()
    module._DIAG_CONTEXT.update(
        run_id="isolated-run",
        target_issue="9001",
        stage=None,
        queue_total=4,
        queue_pending=2,
    )
    stages = (
        "hash_lifecycle_validation",
        "history_result_read",
        "queue_audit_ready_retry_processing",
        "completed_prediction_import",
        "research_and_forward_statistics",
        "final_state_write",
    )
    for stage in stages:
        if stage == "queue_audit_ready_retry_processing":
            with pytest.raises(RuntimeError, match="diagnostic test"):
                with module.diagnostic_stage(stage):
                    raise RuntimeError("diagnostic test token=must-not-appear")
        else:
            with module.diagnostic_stage(stage):
                pass

    events = [json.loads(line) for line in diagnostic_path.read_text(encoding="utf-8").splitlines()]
    for stage in stages:
        stage_events = [event for event in events if event["stage"] == stage]
        assert [event["event"] for event in stage_events] == ["stage_start", "stage_end"]
        assert all(event["run_id"] == "isolated-run" for event in stage_events)
        assert all(event["pid"] == os.getpid() for event in stage_events)
        assert all(event["target_issue"] == "9001" for event in stage_events)
        assert all(event["queue_total"] == 4 and event["queue_pending"] == 2 for event in stage_events)
        assert stage_events[-1]["duration_ms"] >= 0
    failed = next(
        event for event in events
        if event["stage"] == "queue_audit_ready_retry_processing"
        and event["event"] == "stage_end"
    )
    assert failed["status"] == "ERROR"
    assert failed["error_type"] == "RuntimeError"
    assert "[REDACTED]" in failed["error_summary"]


def test_diagnostic_write_failure_does_not_replace_stage_exception(tmp_path, capsys):
    module = _production_module()
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("occupied", encoding="utf-8")
    module.DIAGNOSTICS_PATH = blocker / "diagnostics.jsonl"
    module._DIAG_CONTEXT.clear()
    module._DIAG_CONTEXT.update(run_id="write-failure", target_issue="42")

    with pytest.raises(RuntimeError, match="original-stage-error"):
        with module.diagnostic_stage("history_result_read"):
            raise RuntimeError("original-stage-error")

    assert "VIP100_DIAGNOSTIC_WRITE_FAILED" in capsys.readouterr().err


def test_run_once_emits_all_six_stages_without_running_real_work(tmp_path, monkeypatch):
    module = _production_module()
    data = tmp_path / "data"
    (data / "predictions").mkdir(parents=True)
    (data / "outcomes").mkdir()
    diagnostic_path = tmp_path / "diagnostics" / "run.jsonl"
    module.DATA = data
    module.STATE_PATH = data / "state.json"
    module.DIAGNOSTICS_PATH = diagnostic_path
    monkeypatch.setenv("VIP100_RUN_ID", "orchestrated-run")
    monkeypatch.setenv("VIP100_RUN_DIAGNOSTICS", str(diagnostic_path))
    monkeypatch.setattr(module, "ensure_v2_hash", lambda *_args: None)
    monkeypatch.setattr(module, "require_verified_lifecycle", lambda: {"status": "FROZEN_VERIFIED"})
    monkeypatch.setattr(module, "initialize_state", lambda: {})
    monkeypatch.setattr(module, "all_outcomes", lambda: {})
    monkeypatch.setattr(module, "_queue_current_issue", lambda _outcomes: 9001)
    fake_queue = SimpleNamespace(path=data / "issue_queue.sqlite3", outbox=lambda _issue: None)
    queue_result = {
        "generated": [],
        "status": {
            "WAITING_INPUT": 1,
            "READY": 1,
            "RETRY": 1,
            "QUEUE_PENDING": 2,
            "QUEUE_RETRY": 1,
            "MISSED_FORWARD": 0,
            "ORPHAN_RECEIPTS": 0,
            "PUBLISHED_NOT_INGESTED": 0,
        },
    }
    monkeypatch.setattr(module, "_run_issue_queue_once", lambda _state, _outcomes: (fake_queue, queue_result))
    monkeypatch.setattr(module, "process_completed_predictions", lambda **_kwargs: {"imported": [], "audits": []})
    monkeypatch.setattr(module, "_latest_contiguous_published", lambda: None)
    monkeypatch.setattr(module, "_read_queue_status_snapshot",
                        lambda _path: (queue_result["status"], {"started_at": "test-start", "completed_at": "test-complete"}))
    written = []
    monkeypatch.setattr(module, "write_derived", lambda path, state: written.append((path, dict(state))))

    result = module.run_once()

    assert result["status"] == "RUNNING"
    assert written and written[0][0] == module.STATE_PATH
    events = [json.loads(line) for line in diagnostic_path.read_text(encoding="utf-8").splitlines()]
    starts = [event["stage"] for event in events if event["event"] == "stage_start"]
    ends = [event["stage"] for event in events if event["event"] == "stage_end"]
    expected = [
        "hash_lifecycle_validation",
        "history_result_read",
        "queue_audit_ready_retry_processing",
        "completed_prediction_import",
        "research_and_forward_statistics",
        "final_state_write",
    ]
    assert starts == expected
    assert ends == expected
    queue_end = next(
        event for event in events
        if event["stage"] == expected[2] and event["event"] == "stage_end"
    )
    assert queue_end["queue_pending"] == 3
    assert queue_end["queue_total"] == 3

