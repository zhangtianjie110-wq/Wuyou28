"""Runtime service orchestration for the desktop application."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from .raw_input_writer import RawInputWriterManager
from .vip100_auto_recovery import Vip100AutoRecovery


class RuntimeManager:
    """Start and stop the live draw service owned by the GUI."""

    def __init__(
        self,
        yu28_controller: Any,
        logger: logging.Logger | None = None,
        vip100_recovery: Vip100AutoRecovery | None = None,
        raw_input_writer: RawInputWriterManager | None = None,
    ):
        self.yu28_controller = yu28_controller
        self.logger = logger or logging.getLogger(__name__)
        self.vip100_recovery = vip100_recovery or Vip100AutoRecovery(logger=self.logger)
        self.raw_input_writer = raw_input_writer or RawInputWriterManager(logger=self.logger)
        self._recovery_thread: threading.Thread | None = None
        self._prediction_threads: dict[str, threading.Thread] = {}
        self._prediction_lock = threading.Lock()
        self.started = False
        self.audit = {
            "RUNTIME_MANAGER_START": 0,
            "CAPTURE_SERVICE_START": 0,
            "YU28_REALTIME_START": 0,
            "DRAW_DATABASE_WRITE_SERVICE": 0,
            "LE28_COLLECTOR_START": 0,
            "RAW_INPUT_WRITER_START": 0,
            "VIP100_AUTO_RECOVERY_START": 0,
        }

    def start(self) -> dict[str, int]:
        if self.started:
            return dict(self.audit)
        self.started = True
        self.audit.update(
            RUNTIME_MANAGER_START=1,
            CAPTURE_SERVICE_START=1,
            YU28_REALTIME_START=1,
            DRAW_DATABASE_WRITE_SERVICE=1,
            LE28_COLLECTOR_START=0,
        )
        self.logger.info("RuntimeManager starting live draw services audit=%s", self.audit)
        # YU28Controller owns polling, retrieval and database writes.
        self.yu28_controller.start()
        # The raw writer consumes the same real YU28 source and publishes the
        # immutable raw snapshot stream consumed by LOCAL_V2. It has its own
        # service lock and watchdog, so this call never creates a second writer.
        writer_result = self.raw_input_writer.start()
        self.audit["RAW_INPUT_WRITER_START"] = int(
            writer_result.get("status") in {"STARTED", "ALREADY_RUNNING"}
        )
        self.logger.info("raw input writer start result=%s", writer_result)
        # Resource validation and process startup are deliberately off the Qt
        # thread. The publisher's service.lock remains the single-instance
        # guard for the production loop.
        self.audit["VIP100_AUTO_RECOVERY_START"] = 1
        self._recovery_thread = threading.Thread(
            target=self._run_vip100_recovery,
            name="vip100-auto-recovery",
            daemon=True,
        )
        self._recovery_thread.start()
        return dict(self.audit)

    def trigger_next_prediction(self, draw: object, callback=None) -> dict[str, Any]:
        """Immediately enqueue N+1 after the committed YU28 draw signal."""
        payload = dict(draw) if isinstance(draw, dict) else {"nbr": str(draw)}
        issue = str(payload.get("nbr") or payload.get("issue") or "").strip()
        if not issue.isdigit():
            return {"status": "ERROR", "error": f"invalid draw issue: {issue}"}
        target_issue = str(int(issue) + 1)
        with self._prediction_lock:
            active = self._prediction_threads.get(target_issue)
            if active is not None and active.is_alive():
                return {
                    "status": "DUPLICATE_SUPPRESSED",
                    "draw_issue": issue,
                    "target_issue": target_issue,
                }
            trace = dict(payload.get("_stage4_timing") or {})
            trace.setdefault("t3", time.perf_counter())

            def work() -> None:
                result: dict[str, Any] = {
                    "status": "ERROR",
                    "draw_issue": issue,
                    "target_issue": target_issue,
                    "trace": trace,
                }
                try:
                    raw = self.raw_input_writer.trigger_for_draw(issue)
                    prediction = self.vip100_recovery.trigger_for_draw(issue)
                    for source, target in (
                        ("engine_started_at", "t4"),
                        ("engine_completed_at", "t5"),
                        ("prediction_committed_at", "t6"),
                        ("server_ready_at", "t7"),
                    ):
                        if prediction.get(source) is not None:
                            trace[target] = prediction[source]
                    result = {
                        "status": prediction.get("status", "ERROR"),
                        "draw_issue": issue,
                        "target_issue": target_issue,
                        "raw_input": raw,
                        "prediction": prediction,
                        "trace": trace,
                    }
                except Exception as exc:
                    self.logger.exception("instant prediction trigger failed issue=%s", target_issue)
                    result["error"] = f"{type(exc).__name__}: {exc}"
                finally:
                    with self._prediction_lock:
                        self._prediction_threads.pop(target_issue, None)
                    if callable(callback):
                        try:
                            callback(result)
                        except Exception:
                            self.logger.exception(
                                "instant prediction callback failed issue=%s", target_issue
                            )

            thread = threading.Thread(
                target=work,
                name=f"vip100-next-{target_issue}",
                daemon=True,
            )
            self._prediction_threads[target_issue] = thread
            thread.start()
        return {
            "status": "ENQUEUED",
            "draw_issue": issue,
            "target_issue": target_issue,
            "trace": trace,
        }

    def _run_vip100_recovery(self) -> None:
        try:
            result = self.vip100_recovery.recover()
            self.logger.info("VIP100 auto recovery result=%s", result)
        except Exception:
            self.logger.exception("VIP100 auto recovery failed")

    def stop(self) -> None:
        if not self.started:
            return
        # Stop the recovery-owned producer before its input source so no new
        # production work can start while the runtime is winding down.
        try:
            self.vip100_recovery.stop()
        except Exception:
            self.logger.exception("VIP100 recovery stop failed")
        if self._recovery_thread and self._recovery_thread.is_alive():
            self._recovery_thread.join(timeout=5.0)
        self._recovery_thread = None
        with self._prediction_lock:
            prediction_threads = tuple(self._prediction_threads.values())
        for thread in prediction_threads:
            if thread.is_alive():
                thread.join(timeout=5.0)
        self.yu28_controller.stop()
        self.raw_input_writer.stop()
        self.started = False
        self.logger.info("RuntimeManager stopped live draw services")
