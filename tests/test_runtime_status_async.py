from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.database import Database
from app.ui.main_window import MainWindow, _RuntimeStatusTask
from app.ui.ui_diy import UIConfigManager


class _StatusSource:
    def __init__(self, payload: dict, delay: float = 0.0):
        self.payload = payload
        self.delay = delay
        self.calls = 0

    def status(self):
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        return dict(self.payload)


class _Gateway:
    def __init__(self):
        self.draws = _StatusSource(
            {"status": "ONLINE", "database_status": "ONLINE", "latest_issue": "100"},
            delay=0.03,
        )
        self.vip100 = _StatusSource(
            {"status": "RUNNING", "hash_status": "HASH_OK", "latest_issue": "101", "prediction_count": 100},
            delay=0.03,
        )


def test_runtime_status_task_carries_profile_and_runs_in_pool():
    app = QApplication.instance() or QApplication([])
    gateway = _Gateway()
    results = []
    task = _RuntimeStatusTask(gateway, request_id=7, generation_id=3)
    task.signals.finished.connect(results.append)
    from PySide6.QtCore import QThreadPool

    QThreadPool.globalInstance().start(task)
    deadline = time.perf_counter() + 2.0
    while not results and time.perf_counter() < deadline:
        app.processEvents()
        time.sleep(0.005)
    assert results
    result = results[0]
    assert result["request_id"] == 7
    assert result["generation_id"] == 3
    assert result["duration_ms"] >= 40
    assert result["draw"]["latest_issue"] == "100"
    assert result["prediction"]["latest_issue"] == "101"


def test_runtime_status_refresh_is_single_flight_and_rejects_stale_result():
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        window = MainWindow(
            Database(root / "isolated.db"),
            ui_only=True,
            ui_config=UIConfigManager(root / "ui"),
        )
        gateway = _Gateway()
        window.gateway = gateway
        try:
            window._refresh_runtime_status()
            first_request = window._runtime_status_request_id
            window._refresh_runtime_status()
            assert window._runtime_status_running is True
            assert window._runtime_status_request_id == first_request

            before = window.runtime_status_cards["draw"][0].text()
            window._runtime_status_generation += 1
            window._on_runtime_status_finished(
                {
                    "request_id": first_request,
                    "generation_id": first_request,
                    "draw": {"status": "ONLINE", "database_status": "ONLINE", "latest_issue": "999"},
                    "prediction": {},
                }
            )
            assert window.runtime_status_cards["draw"][0].text() == before
        finally:
            window.close()
            window.deleteLater()
            app.processEvents()
