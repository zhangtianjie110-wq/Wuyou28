from __future__ import annotations

import os
import sqlite3
import threading
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from strategy_lab.conditions import StrategyConditionGenerator
from strategy_lab.engine import StrategyLabEngine
from strategy_lab.models import ExperimentResult
from strategy_lab.page import StrategyExperimentPage
from strategy_lab.search import SearchConfig, StrategySearchEngine
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.v2.experiment import V2ExperimentRunner
from strategy_lab.v2.experiment_audit import ExperimentAuditStore
from strategy_lab.v2.snapshot import SnapshotBuilder

from .helpers import make_candidate, make_records
from .test_page import _Database, _Vip100HistorySource
from .test_v2_experiment_reproducibility import _history


def _page(tmp_path, count: int = 1200) -> StrategyExperimentPage:
    QApplication.instance() or QApplication([])
    return StrategyExperimentPage(
        _Database(),
        storage=StrategyLabStorage(tmp_path / "strategy_lab.db"),
        history_source=_Vip100HistorySource(count),
    )


def test_data_range_uses_filtered_history_and_updates_real_sample_count(tmp_path):
    page = _page(tmp_path)
    assert page.sample_value.text() == "1,200"
    page.data_range.setCurrentText("最近500")
    assert len(page._records()) == 500
    assert page.sample_value.text() == "500"
    page.data_range.setCurrentText("最近1000")
    assert len(page._records()) == 1000
    assert page.sample_value.text() == "1,000"
    page.close()


def test_result_table_uses_real_trigger_status_and_detail_from_same_run(tmp_path):
    page = _page(tmp_path)
    candidate = make_candidate("DETAIL-1", triggers=286, samples=500)
    result = ExperimentResult(
        experiment_id="RUN-SAME-1",
        data_source="VIP",
        candidates=(candidate,),
        created_at="2026-10-01T00:00:00+08:00",
    )
    page._active_data_range = "最近500"
    page._active_sample_count = 500
    page._capture_result_context(result, "RUN-SAME-1")
    page._accept_result(result)

    assert page.results.item(0, 1).text() == "286"
    status = page.results.cellWidget(0, 5)
    detail = page.results.cellWidget(0, 6)
    assert isinstance(status, QLabel)
    assert status.text() == "● 已完成"
    assert isinstance(detail, QPushButton)
    assert detail.text() == "详情"

    detail.click()
    QApplication.processEvents()
    text = page._detail_dialog.content.toPlainText()
    assert "实验 RUN ID：RUN-SAME-1" in text
    assert "数据范围：最近500" in text
    assert "有效样本：500" in text
    assert "触发次数：286" in text
    assert "完整策略条件" in text
    page._detail_dialog.close()
    page.close()


def test_engine_cooperative_cancel_returns_only_completed_candidates():
    cancel_event = threading.Event()

    def progress(current: int, _total: int) -> None:
        if current == 2:
            cancel_event.set()

    result = StrategyLabEngine().scan(
        make_records(80),
        StrategyConditionGenerator().generate(8),
        min_sample_size=1,
        progress=progress,
        should_cancel=cancel_event.is_set,
    )
    assert len(result.candidates) == 2


def test_cancelled_search_is_not_persisted_as_complete(tmp_path):
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    cancel_event = threading.Event()

    def progress(current: int, _total: int) -> None:
        if current == 2:
            cancel_event.set()

    result = StrategySearchEngine(storage).search(
        make_records(80),
        config=SearchConfig(max_candidates=50, min_sample_size=1),
        progress=progress,
        should_cancel=cancel_event.is_set,
    )
    assert result.result_summary["cancelled"] is True
    assert len(result.experiment.candidates) == 2
    with sqlite3.connect(storage.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM experiments").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM strategy_searches").fetchone()[0] == 0


def test_v2_cancelled_audit_is_safe_and_next_run_can_complete(tmp_path):
    history_path = tmp_path / "vip100_history.sqlite3"
    _history(history_path)
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    audit = ExperimentAuditStore(storage.path)
    runner = V2ExperimentRunner(
        storage=storage,
        audit_store=audit,
        snapshot_builder=SnapshotBuilder(history_path),
    )
    cancel_event = threading.Event()

    def progress(current: int, _total: int) -> None:
        if current == 2:
            cancel_event.set()

    cancelled = runner.run(
        make_records(80),
        config=SearchConfig(max_candidates=50, min_sample_size=1),
        progress=progress,
        should_cancel=cancel_event.is_set,
    )
    assert audit.get_run(cancelled.run_id)["status"] == "CANCELLED"
    assert len(cancelled.search.experiment.candidates) == 2

    completed = runner.run(
        make_records(80),
        config=SearchConfig(max_candidates=50, min_sample_size=1),
    )
    assert audit.get_run(completed.run_id)["status"] == "PASS"
    assert len(completed.search.experiment.candidates) == 50


def test_stop_requests_cancel_and_partial_results_remain_visible(tmp_path):
    page = _page(tmp_path)

    class Worker:
        cancelled = False

        def cancel(self):
            self.cancelled = True

    worker = Worker()
    page._worker = worker
    page._thread = SimpleNamespace(isRunning=lambda: True)
    page._active_task_id = "RUN-CANCEL-1"
    page._active_data_range = "最近500"
    page._active_sample_count = 500
    page._begin_run("RUN-CANCEL-1", 5)
    page._set_scan_controls(True)
    page.stop_scan()
    assert worker.cancelled is True
    assert page.start_button.text() == "正在停止"

    partial = ExperimentResult(
        experiment_id="PARTIAL-1",
        data_source="VIP",
        candidates=(make_candidate("A"), make_candidate("B")),
        created_at="2026-10-01T00:00:00+08:00",
    )
    page._scan_cancelled(partial)
    assert page.results.rowCount() == 2
    assert page.run_status_title.text() == "实验已停止"
    assert page.run_progress_value.text() == "40%"
    with sqlite3.connect(page.storage.path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM experiments").fetchone()[0] == 0
    page._thread = None
    page._worker = None
    page.close()
