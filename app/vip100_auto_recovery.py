"""Read-only validation and guarded startup for the LOCAL_V2 producer.

The production publisher remains the authority for prediction generation.  This
module only locates and validates its frozen resources, starts the existing
publisher when it is not already running, and reports whether real YU28 input
is ahead of the latest published batch.  It never writes the draw database or
creates a prediction itself.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from uuid import uuid4
from typing import Any, Callable, Iterator

from .integration.draw_repository import DrawRepository
from .integration.health import read_json_object
from .integration.models import IntegrationPaths, resolve_vip100_python
from .integration.vip100_repository import Vip100Repository


EXPECTED_ALGORITHM_COUNT = 100
PRODUCTION_SCRIPT = "vip100_production_v2.py"


@dataclass(frozen=True)
class ValidatedResources:
    root: Path
    production_dir: Path
    hash_status_path: Path
    lifecycle_path: Path
    algorithms_path: Path
    script_path: Path
    algorithm_hash: str


class Vip100AutoRecovery:
    """Coordinate safe recovery of the existing LOCAL_V2 production loop."""

    def __init__(
        self,
        paths: IntegrationPaths | None = None,
        logger: logging.Logger | None = None,
        popen: Callable[..., Any] | None = None,
        runner: Callable[..., Any] | None = None,
    ) -> None:
        self.paths = paths or IntegrationPaths.from_environment()
        self.logger = logger or logging.getLogger(__name__)
        self._popen = popen or subprocess.Popen
        self._runner = runner or subprocess.run
        self._process: Any | None = None
        self._process_lock = threading.RLock()
        self._trigger_lock = threading.Lock()
        self._stop_requested = threading.Event()

    @staticmethod
    def _read(path: Path) -> dict:
        value = read_json_object(path)
        return value

    def _candidate_roots(self) -> list[Path]:
        configured = Path(os.environ["VIP100_FORMULA_ENGINE_ROOT"]) if os.environ.get("VIP100_FORMULA_ENGINE_ROOT") else None
        candidates = [configured] if configured else []
        if getattr(sys, "frozen", False):
            executable_root = Path(sys.executable).resolve().parent
            # Release layout: <install>\\app\\无忧28.exe and
            # <install>\\vip100\\{VIP100LocalEngine,data,...}.  Resolve this
            # before legacy Documents paths so an upgrade cannot silently
            # fall back to a stale developer checkout.
            candidates.extend(
                [
                    executable_root / "vip100",
                    executable_root.parent / "vip100",
                    executable_root / "_internal" / "vip100",
                    Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
                    / "无忧28"
                    / "vip100",
                ]
            )
        production = Path(self.paths.vip100_production)
        # Resolve junctions/mapped migration directories before deriving the
        # root, so a C: path can safely launch the copy hosted on D:.
        for value in (production, production.resolve()):
            try:
                candidates.append(value.parents[1])
            except IndexError:
                continue
        candidates.extend(
            [
                Path.home() / "Documents" / "Codex" / "2026-09-25" / "vip" / "research" / "vip_formula_engine",
                Path("D:/C_disk_move_80GB_20261002/Users/Administrator/Documents/Codex/2026-09-25/vip/research/vip_formula_engine"),
            ]
        )
        result: list[Path] = []
        seen: set[str] = set()
        for candidate in candidates:
            if candidate is None:
                continue
            candidate = Path(candidate)
            key = os.path.normcase(str(candidate))
            if key not in seen:
                seen.add(key)
                result.append(candidate)
        return result

    def locate_resources(self) -> ValidatedResources | None:
        for root in self._candidate_roots():
            production = root / "data" / "vip100_production_v2"
            hash_status = root / "data" / "vip100_v2_control" / "hash_status.json"
            lifecycle = root / "versions" / "VIP100_v2" / "lifecycle_state.json"
            algorithms = root / "versions" / "VIP100_v2" / "algorithms.json"
            if not algorithms.is_file():
                algorithms = root / "VIP100LocalEngine" / "algorithms.json"
            script = root / PRODUCTION_SCRIPT
            if all(path.is_file() for path in (hash_status, lifecycle, algorithms, script)) and production.is_dir():
                try:
                    hash_doc = self._read(hash_status)
                    lifecycle_doc = self._read(lifecycle)
                    algorithm_doc = json.loads(algorithms.read_text(encoding="utf-8-sig"))
                    if not isinstance(algorithm_doc, list) or len(algorithm_doc) != EXPECTED_ALGORITHM_COUNT:
                        continue
                    if hash_doc.get("status") != "HASH_OK":
                        continue
                    current = str(hash_doc.get("current_sha256", ""))
                    if not current or current != str(hash_doc.get("standard_sha256", "")):
                        continue
                    if lifecycle_doc.get("status") != "FROZEN_VERIFIED":
                        continue
                    if str(lifecycle_doc.get("algorithm_set_sha256", "")) != current:
                        continue
                    return ValidatedResources(
                        root=root,
                        production_dir=production,
                        hash_status_path=hash_status,
                        lifecycle_path=lifecycle,
                        algorithms_path=algorithms,
                        script_path=script,
                        algorithm_hash=current,
                    )
                except (OSError, ValueError, json.JSONDecodeError, TypeError):
                    self.logger.exception("VIP100 resource validation failed root=%s", root)
        return None

    @staticmethod
    def _pid_running(pid: object) -> bool:
        from .process_status import process_running

        return process_running(pid, exclude_current=True)

    def _active_producer(
        self, resources: ValidatedResources, state: dict | None
    ) -> str | None:
        state_process_running = bool(
            state
            and str(state.get("status")) in {"RUNNING", "STALE"}
            and self._pid_running(state.get("pid"))
        )
        if self._service_lock_held(resources.production_dir / "service.lock"):
            return "RUN_LOOP" if state_process_running else "LOCK_OWNER"
        if state_process_running:
            return "STATE_PID"
        return None

    def _production_running(self, resources: ValidatedResources, state: dict | None) -> bool:
        return self._active_producer(resources, state) is not None

    @staticmethod
    @contextmanager
    def _exclusive_service_lock(
        path: Path, *, create: bool
    ) -> Iterator[bool]:
        """Hold the producer byte lock for the lifetime of one guarded action."""
        handle = None
        try:
            if not create and (not path.is_file() or path.stat().st_size == 0):
                yield False
                return
            if create:
                path.parent.mkdir(parents=True, exist_ok=True)
            handle = path.open("a+b")
            if create and handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            if handle is not None:
                handle.close()
            yield False
            return
        try:
            yield True
        finally:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()

    @staticmethod
    def _service_lock_held(path: Path) -> bool:
        """Probe the OS byte lock; an unlocked stale file is not an owner."""
        try:
            if not path.is_file() or path.stat().st_size == 0:
                return False
        except OSError:
            return True
        with Vip100AutoRecovery._exclusive_service_lock(
            path, create=False
        ) as acquired:
            return not acquired

    @staticmethod
    def _child_result_payload(result: object) -> dict[str, Any] | None:
        """Read a structured child status without treating arbitrary output as data."""
        output = getattr(result, "stdout", None)
        if not isinstance(output, str) or not output.strip():
            return None
        try:
            payload = json.loads(output)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
        return payload if isinstance(payload, dict) else None

    def _start_loop(self, resources: ValidatedResources) -> dict[str, Any]:
        if self._stop_requested.is_set():
            return {"started": False, "error": "recovery_stopped"}
        interpreter = resolve_vip100_python()
        if not interpreter:
            return {
                "started": False,
                "error": "未找到可执行 VIP100 生产脚本的 Python 解释器，请设置 VIP100_PYTHON",
            }
        command = [interpreter, str(resources.script_path), "run-loop", "--poll-seconds", "30"]
        try:
            process = self._popen(
                command,
                cwd=str(resources.root),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception as exc:
            self.logger.exception("VIP100 production loop start failed")
            return {"started": False, "error": f"{type(exc).__name__}: {exc}", "command": command}
        with self._process_lock:
            self._process = process
        return {"started": True, "pid": getattr(process, "pid", None), "command": command}

    @staticmethod
    def _complete_prediction(resources: ValidatedResources, issue: str) -> bool:
        path = resources.production_dir / "predictions" / f"{issue}.json"
        try:
            document = read_json_object(path)
            records = document.get("records")
            identifiers = (
                [str(row.get("algorithm_id") or "") for row in records]
                if isinstance(records, list)
                else []
            )
            return (
                str(document.get("issue")) == issue
                and document.get("source") == "VIP100_LOCAL_V2"
                and document.get("algorithm_hash") == resources.algorithm_hash
                and int(document.get("prediction_count") or 0) == EXPECTED_ALGORITHM_COUNT
                and len(identifiers) == EXPECTED_ALGORITHM_COUNT
                and len(set(identifiers)) == EXPECTED_ALGORITHM_COUNT
                and all(identifiers)
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return False

    @staticmethod
    def _diagnostic_path(resources: ValidatedResources, run_id: str) -> Path:
        return resources.production_dir / "diagnostics" / f"run-once-{run_id}.jsonl"

    @staticmethod
    def _safe_output_summary(value: object, *, limit: int = 1200) -> dict[str, Any]:
        if value is None:
            return {"available": False, "length": 0, "excerpt": ""}
        text = value.decode("utf-8", errors="replace") if isinstance(value, bytes) else str(value)
        text = re.sub(
            r"(?i)(password|passwd|token|secret|api[_-]?key)(\s*[=:]\s*)[^\s,;]+",
            r"\1\2[REDACTED]",
            text,
        )
        return {"available": True, "length": len(text), "excerpt": text[-limit:]}

    @staticmethod
    def _read_last_diagnostic(path: Path, run_id: str) -> dict[str, Any] | None:
        last = None
        try:
            with path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                    except (TypeError, ValueError):
                        continue
                    if isinstance(event, dict) and event.get("run_id") == run_id:
                        last = event
        except OSError:
            return None
        return last

    @staticmethod
    def _append_parent_diagnostic(path: Path, payload: dict[str, Any]) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        except Exception:
            try:
                logging.getLogger(__name__).exception(
                    "VIP100 parent diagnostic write failed run_id=%s",
                    payload.get("run_id"),
                )
            except Exception:
                pass

    def trigger_for_draw(self, draw_issue: str | int) -> dict[str, Any]:
        """Run the existing frozen publisher once for N+1, with idempotency."""
        value = str(draw_issue).strip()
        if not value.isdigit():
            return {"status": "ERROR", "error": f"invalid draw issue: {value}"}
        target_issue = str(int(value) + 1)
        resources = self.locate_resources()
        if resources is None:
            return {"status": "OFFLINE", "target_issue": target_issue}
        if self._complete_prediction(resources, target_issue):
            now = time.perf_counter()
            return {
                "status": "ALREADY_READY",
                "target_issue": target_issue,
                "engine_started_at": now,
                "engine_completed_at": now,
                "prediction_committed_at": now,
                "server_ready_at": now,
            }
        if not self._trigger_lock.acquire(blocking=False):
            return {"status": "IN_PROGRESS", "target_issue": target_issue}
        try:
            if self._complete_prediction(resources, target_issue):
                now = time.perf_counter()
                return {
                    "status": "ALREADY_READY",
                    "target_issue": target_issue,
                    "engine_started_at": now,
                    "engine_completed_at": now,
                    "prediction_committed_at": now,
                    "server_ready_at": now,
                }
            state = None
            state_path = resources.production_dir / "state.json"
            if state_path.is_file():
                try:
                    state = self._read(state_path)
                except (OSError, ValueError):
                    state = None
            active_producer = self._active_producer(resources, state)
            if active_producer is not None:
                # The long-running publisher owns service.lock and polls real
                # input continuously. Starting a second run-once process races
                # the same queues and can spend minutes repeating research.
                # Runtime status polling will emit READY when N+1 is committed.
                return {
                    "status": "IN_PROGRESS",
                    "target_issue": target_issue,
                    "producer": active_producer,
                }
            interpreter = resolve_vip100_python()
            if not interpreter:
                return {
                    "status": "ERROR",
                    "target_issue": target_issue,
                    "error": "VIP100_PYTHON not found",
                }
            lock_path = resources.production_dir / "service.lock"
            if self._service_lock_held(lock_path):
                return {
                    "status": "IN_PROGRESS",
                    "target_issue": target_issue,
                    "producer": "LOCK_OWNER",
                }
            if self._complete_prediction(resources, target_issue):
                now = time.perf_counter()
                return {
                    "status": "ALREADY_READY",
                    "target_issue": target_issue,
                    "engine_started_at": now,
                    "engine_completed_at": now,
                    "prediction_committed_at": now,
                    "server_ready_at": now,
                }
            engine_started = time.perf_counter()
            run_id = uuid4().hex
            diagnostic_path = self._diagnostic_path(resources, run_id)
            self._append_parent_diagnostic(
                diagnostic_path,
                {
                    "event": "parent_start",
                    "run_id": run_id,
                    "pid": os.getpid(),
                    "target_issue": target_issue,
                    "timestamp": time.time(),
                },
            )
            child_env = os.environ.copy()
            child_env["VIP100_RUN_ID"] = run_id
            child_env["VIP100_RUN_DIAGNOSTICS"] = str(diagnostic_path)
            try:
                result = self._runner(
                    [interpreter, str(resources.script_path), "run-once"],
                    cwd=str(resources.root),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=180,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    env=child_env,
                )
            except subprocess.TimeoutExpired as exc:
                last = self._read_last_diagnostic(diagnostic_path, run_id)
                output = getattr(exc, "stdout", None)
                if output is None:
                    output = getattr(exc, "output", None)
                partial_output = self._safe_output_summary(output)
                partial_stderr = self._safe_output_summary(
                    getattr(exc, "stderr", None)
                )
                self._append_parent_diagnostic(
                    diagnostic_path,
                    {
                        "event": "parent_timeout",
                        "run_id": run_id,
                        "pid": os.getpid(),
                        "target_issue": target_issue,
                        "timestamp": time.time(),
                        "timeout_seconds": 180,
                        "exception_type": type(exc).__name__,
                        "last_event": last,
                        "partial_stdout": partial_output,
                        "partial_stderr": partial_stderr,
                    },
                )
                self.logger.error(
                    "VIP100 run-once timeout run_id=%s target_issue=%s last_event=%s stdout=%s stderr=%s",
                    run_id,
                    target_issue,
                    last,
                    partial_output,
                    partial_stderr,
                )
                return {
                    "status": "ERROR",
                    "target_issue": target_issue,
                    "error": f"TimeoutExpired after 180s; run_id={run_id}; last_event={last}",
                }
            engine_completed = time.perf_counter()
            if int(getattr(result, "returncode", 1)) != 0:
                detail = str(
                    getattr(result, "stderr", "")
                    or "VIP100 production trigger failed"
                ).strip()
                return {
                    "status": "ERROR",
                    "target_issue": target_issue,
                    "error": detail,
                }
            child_payload = self._child_result_payload(result)
            if child_payload and child_payload.get("status") == "IN_PROGRESS":
                return {
                    "status": "IN_PROGRESS",
                    "target_issue": target_issue,
                    "producer": str(child_payload.get("producer") or "LOCK_OWNER"),
                }
            if not self._complete_prediction(resources, target_issue):
                return {
                    "status": "WAITING_INPUT",
                    "target_issue": target_issue,
                    "error": "N+1 complete prediction was not published",
                }
            committed = time.perf_counter()
            return {
                "status": "READY",
                "target_issue": target_issue,
                "prediction_count": EXPECTED_ALGORITHM_COUNT,
                "algorithm_hash": resources.algorithm_hash,
                "engine_started_at": engine_started,
                "engine_completed_at": engine_completed,
                "prediction_committed_at": committed,
                "server_ready_at": committed,
                "engine_duration_ms": round(
                    (engine_completed - engine_started) * 1000, 3
                ),
            }
        except Exception as exc:
            self.logger.exception("VIP100 immediate trigger failed issue=%s", target_issue)
            return {
                "status": "ERROR",
                "target_issue": target_issue,
                "error": f"{type(exc).__name__}: {exc}",
            }
        finally:
            self._trigger_lock.release()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop only the producer process started by this recovery instance."""
        self._stop_requested.set()
        with self._process_lock:
            process = self._process
            self._process = None
        if process is None:
            return
        poll = getattr(process, "poll", None)
        if callable(poll) and poll() is not None:
            return
        terminate = getattr(process, "terminate", None)
        if callable(terminate):
            try:
                terminate()
            except Exception:
                self.logger.exception("VIP100 producer terminate failed")
        wait = getattr(process, "wait", None)
        if callable(wait):
            try:
                wait(timeout=max(0.1, float(timeout)))
                return
            except Exception:
                self.logger.warning("VIP100 producer did not stop within timeout")
        kill = getattr(process, "kill", None)
        if callable(kill):
            try:
                kill()
                if callable(wait):
                    wait(timeout=2.0)
            except Exception:
                self.logger.exception("VIP100 producer kill failed")

    def _latest_draw_issue(self) -> str | None:
        try:
            latest = DrawRepository(
                Path(self.paths.draw_db),
                Path(self.paths.draw_raw_inputs),
            ).latest()
            return latest.issue if latest else None
        except Exception:
            self.logger.exception("YU28 draw latest issue read failed")
            return None

    @staticmethod
    def _lag(draw_issue: str | None, prediction_issue: str | None) -> int | None:
        if not draw_issue or not prediction_issue or not str(draw_issue).isdigit() or not str(prediction_issue).isdigit():
            return None
        # A batch for issue N is the prediction made after draw N-1.  Compare
        # against the required next issue, otherwise a missing N+1 batch is
        # incorrectly reported as caught up when the latest batch is N.
        expected_issue = int(draw_issue) + 1
        return max(0, expected_issue - int(prediction_issue))

    def recover(self) -> dict[str, Any]:
        self._stop_requested.clear()
        resources = self.locate_resources()
        result: dict[str, Any] = {
            "resource_status": "PASS" if resources else "FAIL",
            "algorithm_count": EXPECTED_ALGORITHM_COUNT if resources else 0,
            "hash_status": "HASH_OK" if resources else "OFFLINE",
            "frozen_status": "FROZEN_VERIFIED" if resources else "OFFLINE",
            "production_loop": "NOT_STARTED",
            "catch_up": "NOT_REQUIRED",
        }
        if resources is None:
            result["error"] = "正式 VIP100_LOCAL_V2 资源未找到或校验未通过"
            return result

        repository = Vip100Repository(
            resources.production_dir,
            resources.hash_status_path,
            self.paths.strategy_db,
        )
        try:
            initial = repository.status()
        except Exception as exc:
            initial = {"status": "ERROR", "error": f"{type(exc).__name__}: {exc}"}
        result["initial_status"] = initial
        state = None
        state_path = resources.production_dir / "state.json"
        if state_path.is_file():
            try:
                state = self._read(state_path)
            except (OSError, ValueError):
                state = None
        if self._production_running(resources, state):
            result["production_loop"] = "ALREADY_RUNNING"
        else:
            result["production_loop"] = self._start_loop(resources)

        latest = repository.latest_issue()
        draw_issue = self._latest_draw_issue()
        lag = self._lag(draw_issue, latest)
        result.update({"latest_prediction_issue": latest, "latest_draw_issue": draw_issue, "lag": lag})
        if lag and lag > 0:
            # The publisher consumes only signed/real YU28 raw snapshots and
            # enforces its own deadline and historical-gap protections.  The
            # recovery layer merely records that its loop must catch up.
            result["catch_up"] = "REQUESTED_REAL_YU28_INPUT"
        else:
            result["catch_up"] = "UP_TO_DATE" if lag == 0 else "WAITING_FOR_YU28_INPUT"
        return result


__all__ = ["Vip100AutoRecovery", "ValidatedResources", "EXPECTED_ALGORITHM_COUNT"]
