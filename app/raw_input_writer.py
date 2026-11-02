"""Guarded lifecycle management for the frozen VIP100 raw-input writer.

The writer is an existing LOCAL_V2 service.  This module only starts and
monitors its CLI process; it never creates raw snapshots or changes producer
resources itself.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable

from .integration.models import IntegrationPaths, resolve_vip100_python
from .process_status import process_running


@dataclass(frozen=True)
class RawInputWriterResources:
    engine_root: Path
    config_path: Path
    data_dir: Path
    raw_inputs_dir: Path
    runtime_dir: Path
    lock_path: Path
    status_path: Path


class RawInputWriterManager:
    """Start one real raw-input writer and recover it after process failure."""

    def __init__(
        self,
        paths: IntegrationPaths | None = None,
        logger: logging.Logger | None = None,
        popen: Callable[..., Any] | None = None,
        runner: Callable[..., Any] | None = None,
        monitor_seconds: float = 5.0,
    ) -> None:
        self.paths = paths or IntegrationPaths.from_environment()
        self.logger = logger or logging.getLogger(__name__)
        self._popen = popen or subprocess.Popen
        self._runner = runner or subprocess.run
        self.monitor_seconds = max(0.25, float(monitor_seconds))
        self._process: Any | None = None
        self._owned_process = False
        self._stop_event = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        self._restart_at = 0.0
        self._restart_delay = 1.0
        self._started = False
        self._trigger_lock = threading.Lock()
        self.last_result: dict[str, Any] = {"status": "NOT_STARTED"}

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any] | None:
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, json.JSONDecodeError, TypeError):
            return None
        return value if isinstance(value, dict) else None

    def _candidate_engine_roots(self) -> list[Path]:
        candidates: list[Path] = []
        configured = os.environ.get("VIP100_ENGINE_ROOT")
        if configured:
            candidates.append(Path(configured))
        if getattr(sys, "frozen", False):
            executable_root = Path(sys.executable).resolve().parent
            candidates.extend(
                [
                    executable_root / "vip100" / "VIP100LocalEngine",
                    executable_root.parent / "vip100" / "VIP100LocalEngine",
                    executable_root / "_internal" / "vip100" / "VIP100LocalEngine",
                    Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
                    / "无忧28"
                    / "vip100"
                    / "VIP100LocalEngine",
                ]
            )
        raw = Path(self.paths.draw_raw_inputs)
        if raw.parent.name.lower() == "data":
            candidates.append(raw.parent.parent)
        production = Path(self.paths.vip100_production)
        try:
            candidates.append(production.parents[1] / "VIP100LocalEngine")
        except IndexError:
            pass
        candidates.extend(
            [
                Path.home()
                / "Documents"
                / "Codex"
                / "2026-09-25"
                / "vip"
                / "research"
                / "vip_formula_engine"
                / "VIP100LocalEngine",
                Path(
                    "D:/C_disk_move_80GB_20261002/Users/Administrator/Documents/"
                    "Codex/2026-09-25/vip/research/vip_formula_engine/VIP100LocalEngine"
                ),
            ]
        )
        result: list[Path] = []
        seen: set[str] = set()
        for candidate in candidates:
            value = Path(candidate)
            key = os.path.normcase(str(value))
            if key not in seen:
                seen.add(key)
                result.append(value)
        return result

    def locate_resources(self) -> RawInputWriterResources | None:
        expected_raw = Path(self.paths.draw_raw_inputs).resolve()
        for engine_root in self._candidate_engine_roots():
            config_path = engine_root / "config.json"
            package = engine_root / "vip100_local_engine"
            config = self._read_json(config_path)
            if config is None or not config.get("enabled", False):
                continue
            if not (package / "cli.py").is_file() or not (package / "service.py").is_file():
                continue
            configured_data = Path(str(config.get("data_dir", "data")))
            if not configured_data.is_absolute():
                configured_data = config_path.parent / configured_data
            data_dir = configured_data.resolve()
            raw_inputs = (data_dir / "raw_inputs").resolve()
            # The producer and the GUI must observe the exact same raw-input
            # directory. A mismatch would make the producer appear healthy
            # while consuming a different stream.
            if raw_inputs != expected_raw:
                continue
            runtime = data_dir / "runtime"
            return RawInputWriterResources(
                engine_root=engine_root.resolve(),
                config_path=config_path.resolve(),
                data_dir=data_dir,
                raw_inputs_dir=raw_inputs,
                runtime_dir=runtime,
                lock_path=runtime / "service.lock",
                status_path=runtime / "service_status.json",
            )
        return None

    @staticmethod
    def _pid_running(pid: object) -> bool:
        return process_running(pid, exclude_current=True)

    @staticmethod
    def _lock_held(path: Path) -> bool:
        if not path.is_file() or path.stat().st_size == 0:
            return False
        try:
            with path.open("a+b") as handle:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt

                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    except OSError:
                        return True
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                    return False
                import fcntl

                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    return True
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                return False
        except OSError:
            return False

    def status(self, resources: RawInputWriterResources | None = None) -> dict[str, Any]:
        resources = resources or self.locate_resources()
        if resources is None:
            return {"status": "OFFLINE", "reason": "resources_unavailable"}
        state = self._read_json(resources.status_path) or {}
        pid = state.get("pid")
        pid_running = self._pid_running(pid)
        lock_held = self._lock_held(resources.lock_path)
        declared = str(state.get("status", "STOPPED")).upper()
        healthy = declared == "RUNNING" and pid_running and lock_held
        if healthy:
            status = "RUNNING"
        elif declared == "RUNNING":
            status = "STALE"
        else:
            status = declared if declared in {"STOPPED", "ERROR"} else "STOPPED"
        return {
            "status": status,
            "pid": pid,
            "pid_running": pid_running,
            "lock_held": lock_held,
            "status_path": str(resources.status_path),
            "raw_inputs": str(resources.raw_inputs_dir),
        }

    @staticmethod
    def _write_status(path: Path, value: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=path.name + ".", suffix=".tmp", dir=path.parent
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(value, stream, ensure_ascii=False, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _mark_stale_status(self, resources: RawInputWriterResources, state: dict[str, Any]) -> None:
        if str(state.get("status", "")).upper() != "RUNNING":
            return
        self._write_status(
            resources.status_path,
            {
                "status": "STOPPED",
                "pid": None,
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "previous_pid": state.get("pid"),
                "reason": "stale_pid_detected",
                "config": str(resources.config_path),
            },
        )

    @staticmethod
    def _interpreter() -> str | None:
        return resolve_vip100_python()

    def _start_once(self, resources: RawInputWriterResources) -> dict[str, Any]:
        current = self.status(resources)
        if current["status"] == "RUNNING" or current["lock_held"]:
            self._owned_process = False
            return {"status": "ALREADY_RUNNING", **current}
        state = self._read_json(resources.status_path) or {}
        if current["status"] == "STALE":
            self._mark_stale_status(resources, state)
        interpreter = self._interpreter()
        if not interpreter:
            return {"status": "FAILED", "error": "VIP100_PYTHON not found"}
        command = [
            interpreter,
            "-m",
            "vip100_local_engine.cli",
            "--config",
            str(resources.config_path),
            "run-loop",
        ]
        try:
            process = self._popen(
                command,
                cwd=str(resources.engine_root),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception as exc:
            self.logger.exception("raw input writer start failed")
            return {"status": "FAILED", "error": f"{type(exc).__name__}: {exc}", "command": command}
        self._process = process
        self._owned_process = True
        return {"status": "STARTED", "pid": getattr(process, "pid", None), "command": command}

    @staticmethod
    def _raw_input_ready(path: Path, target_issue: str) -> bool:
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
            history = payload.get("history") if isinstance(payload, dict) else None
            expected = [str(int(target_issue) - offset) for offset in range(1, 8)]
            return (
                str(payload.get("target_issue")) == target_issue
                and isinstance(history, list)
                and [str(row.get("issue")) for row in history] == expected
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return False

    def trigger_for_draw(self, draw_issue: str | int) -> dict[str, Any]:
        """Materialize the immutable N+1 raw snapshot immediately after draw N."""
        value = str(draw_issue).strip()
        if not value.isdigit():
            return {"status": "ERROR", "error": f"invalid draw issue: {value}"}
        target_issue = str(int(value) + 1)
        resources = self.locate_resources()
        if resources is None:
            return {"status": "OFFLINE", "target_issue": target_issue}
        target = resources.raw_inputs_dir / f"{target_issue}.json"
        if self._raw_input_ready(target, target_issue):
            return {"status": "ALREADY_READY", "target_issue": target_issue}
        if not self._trigger_lock.acquire(blocking=False):
            return {"status": "IN_PROGRESS", "target_issue": target_issue}
        started = time.perf_counter()
        try:
            if self._raw_input_ready(target, target_issue):
                return {"status": "ALREADY_READY", "target_issue": target_issue}
            interpreter = self._interpreter()
            if not interpreter:
                return {
                    "status": "ERROR",
                    "target_issue": target_issue,
                    "error": "VIP100_PYTHON not found",
                }
            command = [
                interpreter,
                "-m",
                "vip100_local_engine.cli",
                "--config",
                str(resources.config_path),
                "run-once",
            ]
            result = self._runner(
                command,
                cwd=str(resources.engine_root),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if int(getattr(result, "returncode", 1)) != 0:
                detail = str(getattr(result, "stderr", "") or "VIP100 raw input trigger failed").strip()
                return {"status": "ERROR", "target_issue": target_issue, "error": detail}
            if not self._raw_input_ready(target, target_issue):
                return {
                    "status": "WAITING_INPUT",
                    "target_issue": target_issue,
                    "error": "N+1 raw input was not published",
                }
            return {
                "status": "READY",
                "target_issue": target_issue,
                "duration_ms": round((time.perf_counter() - started) * 1000, 3),
            }
        except Exception as exc:
            self.logger.exception("raw input immediate trigger failed issue=%s", target_issue)
            return {
                "status": "ERROR",
                "target_issue": target_issue,
                "error": f"{type(exc).__name__}: {exc}",
            }
        finally:
            self._trigger_lock.release()

    def start(self) -> dict[str, Any]:
        if self._started:
            return dict(self.last_result)
        self._started = True
        resources = self.locate_resources()
        if resources is None:
            self.last_result = {"status": "OFFLINE", "reason": "resources_unavailable"}
            return dict(self.last_result)
        self._stop_event.clear()
        self.last_result = self._start_once(resources)
        self._monitor_thread = threading.Thread(
            target=self._monitor, args=(resources,), name="raw-input-writer-watchdog", daemon=True
        )
        self._monitor_thread.start()
        return dict(self.last_result)

    def _monitor(self, resources: RawInputWriterResources) -> None:
        while not self._stop_event.wait(self.monitor_seconds):
            process = self._process
            exited = process is not None and hasattr(process, "poll") and process.poll() is not None
            # Give a process we just spawned time to acquire its lock and
            # publish service_status.json. Starting a second child during
            # that small window would create needless lock contention.
            if self._owned_process and process is not None and not exited:
                continue
            current = self.status(resources)
            if current["status"] == "RUNNING" or current["lock_held"]:
                self._restart_delay = 1.0
                continue
            if exited:
                self._process = None
                self._owned_process = False
            now = time.monotonic()
            if now < self._restart_at:
                continue
            result = self._start_once(resources)
            self.last_result = result
            if result.get("status") in {"STARTED", "ALREADY_RUNNING"}:
                self._restart_delay = 1.0
                continue
            self.logger.warning("raw input writer recovery deferred result=%s", result)
            self._restart_at = now + self._restart_delay
            self._restart_delay = min(60.0, self._restart_delay * 2.0)

    def stop(self) -> None:
        if not self._started:
            return
        self._stop_event.set()
        if self._monitor_thread and self._monitor_thread.is_alive():
            self._monitor_thread.join(timeout=2.0)
        if self._owned_process and self._process is not None:
            owned_pid = getattr(self._process, "pid", None)
            process = self._process
            terminate = getattr(self._process, "terminate", None)
            if callable(terminate):
                try:
                    terminate()
                except Exception:
                    self.logger.exception("raw input writer stop failed")
            wait = getattr(process, "wait", None)
            exited = False
            if callable(wait):
                try:
                    wait(timeout=5.0)
                    exited = True
                except Exception:
                    self.logger.warning("raw input writer did not stop within timeout")
            if not exited:
                kill = getattr(process, "kill", None)
                if callable(kill):
                    try:
                        kill()
                        if callable(wait):
                            wait(timeout=2.0)
                    except Exception:
                        self.logger.exception("raw input writer kill failed")
            resources = self.locate_resources()
            if resources is not None:
                self._write_status(
                    resources.status_path,
                    {
                        "status": "STOPPED",
                        "pid": None,
                        "previous_pid": owned_pid,
                        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                        "reason": "runtime_manager_stop",
                        "config": str(resources.config_path),
                    },
                )
        self._process = None
        self._owned_process = False
        self._started = False


__all__ = ["RawInputWriterManager", "RawInputWriterResources"]
