from __future__ import annotations

import os
import sqlite3
import threading
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.backup import restore_database
from app.vip100_history_sync import HistorySyncCoordinator, HistorySyncResult
from strategy_lab.condition_generator_page import StrategyLabConditionGeneratorPage
from strategy_lab.phase1_page import StrategyLabPhase1Page
from strategy_lab.simulation_page import StrategyLabSimulationPage


class _SlowSimulationWorkflow:
    def __init__(self) -> None:
        self.calls = 0
        self.started = threading.Event()
        self.release = threading.Event()

    def simulate(self, conditions, *, period):
        self.calls += 1
        self.started.set()
        self.release.wait(3)
        return SimpleNamespace(
            samples=20,
            hits=10,
            errors=10,
            accuracy=50.0,
            max_win=2,
            max_loss=2,
        )


def test_cancelled_simulation_cannot_start_parallel_worker():
    application = QApplication.instance() or QApplication([])
    workflow = _SlowSimulationWorkflow()
    page = StrategyLabSimulationPage(workflow=workflow)
    try:
        page.set_conditions([SimpleNamespace(condition_id="C-1", name="condition")])
        page._run()
        assert workflow.started.wait(1)

        page.cancel_pending_tasks()
        page._run()
        assert workflow.calls == 1
        assert page._simulation_task is not None

        workflow.release.set()
        deadline = time.monotonic() + 2
        while page._simulation_task is not None and time.monotonic() < deadline:
            application.processEvents()
            time.sleep(0.005)
        application.processEvents()

        assert page._simulation_task is None
        assert workflow.calls == 1
        assert page.run_button.isEnabled()
        assert not page._simulation_records
    finally:
        workflow.release.set()
        page.close()
        application.processEvents()


class _EmptyGenerationWorkflow:
    def load_generated_conditions(self):
        return []

    def predict_many(self, conditions):
        return {}

    def statistics_for_conditions(self, conditions, *, period):
        return {}


def test_generator_stop_keeps_physical_worker_single_flight():
    application = QApplication.instance() or QApplication([])
    page = StrategyLabConditionGeneratorPage(workflow=_EmptyGenerationWorkflow())
    try:
        marker = object()
        page._generation_id = 7
        page._generation_task_id = 7
        page._generation_task = marker

        page._stop_generation()
        page._start_generation()

        assert page._generation_task is marker
        assert not page.start_button.isEnabled()
        page._generation_completed({"generation_id": 7})
        assert page._generation_task is None
        assert page.start_button.isEnabled()
        assert not page.generated_conditions
    finally:
        page.close()
        application.processEvents()


def test_phase1_stop_keeps_physical_worker_single_flight(tmp_path):
    application = QApplication.instance() or QApplication([])
    database = SimpleNamespace(path=tmp_path / "history.db")
    page = StrategyLabPhase1Page(database=database)
    try:
        marker = object()
        page._generation_id = 11
        page._generation_task_id = 11
        page._generation_task = marker

        page._stop_generation()
        page._start_real_generation()

        assert page._generation_task is marker
        assert not page.generate_button.isEnabled()
        page._on_generation_completed({"generation_id": 11})
        assert page._generation_task is None
        assert page.generate_button.isEnabled()
        assert not page._generated_conditions
    finally:
        page.close()
        application.processEvents()


def test_history_sync_shutdown_drops_coalesced_rerun(tmp_path):
    coordinator = HistorySyncCoordinator(tmp_path / "history.db", tmp_path / "draw.db")
    started = threading.Event()
    release = threading.Event()
    calls = 0

    def slow_sync(_started_at):
        nonlocal calls
        calls += 1
        started.set()
        release.wait(3)
        return HistorySyncResult(status="NOOP")

    coordinator._sync_once = slow_sync
    future = coordinator.sync_async()
    assert started.wait(1)
    assert coordinator.request_sync().status == "COALESCED"
    coordinator.shutdown(wait=False)
    release.set()

    assert future.result(timeout=3).status == "NOOP"
    assert calls == 1
    assert coordinator.request_sync().status == "STOPPED"
    assert coordinator.sync_async().result(timeout=1).status == "STOPPED"


def test_restore_copy_failure_removes_partial_temporary_file(tmp_path, monkeypatch):
    source = tmp_path / "backup.db"
    target = tmp_path / "data" / "live.db"
    source.write_bytes(b"source")

    class _Destination:
        def __init__(self, path):
            self.path = path

        def commit(self):
            return None

        def close(self):
            return None

    class _Source:
        def backup(self, destination):
            destination.path.write_bytes(b"partial")
            raise sqlite3.OperationalError("injected copy failure")

        def close(self):
            return None

    connections = iter((_Source(), _Destination(None)))

    def fake_connect(path, *args, **kwargs):
        connection = next(connections)
        if isinstance(connection, _Destination):
            connection.path = path
        return connection

    monkeypatch.setattr("app.backup.sqlite3.connect", fake_connect)

    try:
        restore_database(source, target, overwrite=True)
    except sqlite3.OperationalError:
        pass
    else:
        raise AssertionError("copy failure was not propagated")

    assert not target.exists()
    assert not list(target.parent.glob(".live.db.restore-*.tmp"))
