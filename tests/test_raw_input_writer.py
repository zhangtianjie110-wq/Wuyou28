from __future__ import annotations

import json
from pathlib import Path
import tempfile

from app.integration.models import IntegrationPaths
from app.raw_input_writer import RawInputWriterManager


def _paths(root: Path) -> IntegrationPaths:
    engine = root / "VIP100LocalEngine"
    return IntegrationPaths(
        draw_db=root / "draws.db",
        draw_raw_inputs=engine / "data" / "raw_inputs",
        vip100_production=root / "production",
        vip100_hash_status=root / "hash.json",
        strategy_db=root / "strategy.db",
        strategy_runtime_status=root / "runtime.json",
    )


def _engine(root: Path) -> None:
    engine = root / "VIP100LocalEngine"
    (engine / "vip100_local_engine").mkdir(parents=True)
    (engine / "vip100_local_engine" / "cli.py").write_text("", encoding="utf-8")
    (engine / "vip100_local_engine" / "service.py").write_text("", encoding="utf-8")
    (engine / "config.json").write_text(
        json.dumps({"enabled": True, "data_dir": "data"}), encoding="utf-8"
    )


def test_stale_running_status_is_not_healthy():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        _engine(root)
        resources = RawInputWriterManager(_paths(root)).locate_resources()
        assert resources is not None
        resources.runtime_dir.mkdir(parents=True)
        resources.status_path.write_text(
            json.dumps({"status": "RUNNING", "pid": 999999}), encoding="utf-8"
        )
        manager = RawInputWriterManager(_paths(root))
        status = manager.status(resources)
        assert status["status"] == "STALE"
        assert status["pid_running"] is False


def test_start_uses_engine_cwd_and_single_cli_command():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        _engine(root)
        calls = []

        class Process:
            pid = 12345

            @staticmethod
            def poll():
                return None

            @staticmethod
            def terminate():
                return None

        def popen(command, **kwargs):
            calls.append((command, kwargs))
            return Process()

        manager = RawInputWriterManager(_paths(root), popen=popen, monitor_seconds=60)
        result = manager.start()
        manager.stop()
        assert result["status"] == "STARTED"
        assert len(calls) == 1
        command, kwargs = calls[0]
        assert command[-1] == "run-loop"
        assert command[1:3] == ["-m", "vip100_local_engine.cli"]
        assert Path(kwargs["cwd"]).resolve() == (root / "VIP100LocalEngine").resolve()


def test_draw_trigger_is_idempotent_when_next_raw_input_exists(tmp_path: Path):
    _engine(tmp_path)
    target = tmp_path / "VIP100LocalEngine" / "data" / "raw_inputs" / "101.json"
    target.parent.mkdir(parents=True)
    target.write_text(
        json.dumps(
            {
                "target_issue": "101",
                "history": [{"issue": str(issue)} for issue in range(100, 93, -1)],
            }
        ),
        encoding="utf-8",
    )
    calls = []
    manager = RawInputWriterManager(
        _paths(tmp_path), runner=lambda *_args, **_kwargs: calls.append(True)
    )

    result = manager.trigger_for_draw("100")

    assert result["status"] == "ALREADY_READY"
    assert result["target_issue"] == "101"
    assert calls == []
