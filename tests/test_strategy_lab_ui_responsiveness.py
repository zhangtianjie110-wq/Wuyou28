from __future__ import annotations

import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer, QThreadPool
from PySide6.QtWidgets import QApplication, QLabel

from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage
from strategy_lab.condition_compare_page import StrategyLabConditionComparePage
from strategy_lab.experiment_history_page import StrategyLabExperimentHistoryPage
from strategy_lab.phase2_page import StrategyLabPhase2Page
from strategy_lab.simulation_page import StrategyLabSimulationPage
from strategy_lab.sortable import IDENTITY_ROLE, SORT_VALUE_ROLE


class SlowStorage:
    def __init__(self):
        self.load_calls = 0

    def deduplicate_generated_conditions(self):
        return []

    def list_generated_conditions(self, limit=500):
        self.load_calls += 1
        time.sleep(0.4)
        return []

    def statistics_cache_many(self, requests):
        return {}

    def retired_condition_ids(self):
        return set()

    def condition_outcomes_batch(self, condition_ids):
        return {}


class FakeAdapter:
    history_source = None


class SlowBatchAdapter:
    def __init__(self, delay=0.35):
        self.delay = float(delay)
        self.load_calls = 0
        self.batch_calls = 0
        self.record_limits = []

    def load(self, *, force=False):
        self.load_calls += 1
        return {
            "available": True,
            "latest_issue": "5000",
            "conditions": [
                {"id": "C-001", "name": "条件一", "prediction": "大", "status": "已完成"},
                {"id": "C-020", "name": "条件二", "prediction": "小", "status": "已完成"},
            ],
        }

    def condition_metrics_many(self, condition_ids, windows):
        self.batch_calls += 1
        time.sleep(self.delay)
        output = {}
        for condition_id in condition_ids:
            output[condition_id] = {}
            for window in windows:
                text = str(window)
                digits = "".join(value for value in text if value.isdigit())
                participation = int(digits or 5000)
                output[condition_id][window] = {
                    "runs": participation,
                    "hits": participation // 2,
                    "errors": participation - participation // 2,
                    "accuracy": "50.0%",
                    "win": 2,
                    "loss": 2,
                    "streak": "命中1期",
                }
        return output

    def condition_records(self, _condition_id, limit):
        self.record_limits.append(int(limit))
        return [(str(limit), "触发", "大", "大", "命中")]


class StrategyLabUiResponsivenessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_condition_library_storage_read_does_not_block_ui_or_filtering(self):
        # Other modules can leave cancelled widgets queued on the shared pool.
        # Measure this worker on its own pool, as a single-job responsiveness test.
        pool = QThreadPool()
        pool.setMaxThreadCount(1)
        patcher = patch("strategy_lab.condition_library_page._LIBRARY_LOAD_POOL", pool)
        patcher.start()
        self.addCleanup(patcher.stop)
        storage = SlowStorage()
        page = StrategyLabConditionLibraryPage(
            storage=storage,
            data_adapter=FakeAdapter(),
            defer_initial_refresh=True,
        )
        try:
            started = time.perf_counter()
            page.refresh()
            elapsed = time.perf_counter() - started
            self.assertLess(elapsed, 0.15, f"refresh blocked for {elapsed:.3f}s")

            loop = QEventLoop()
            page._load_task.signals.completed.connect(lambda _payload: loop.quit())
            page._load_task.signals.failed.connect(lambda _payload: loop.quit())
            QTimer.singleShot(3000, loop.quit)
            loop.exec()

            self.assertIsNone(page._load_task)
            self.assertEqual(0, page.condition_table.rowCount())
            self.assertEqual(1, storage.load_calls)

            page.search_input.setText("not-present")
            self.app.processEvents()
            self.assertEqual(1, storage.load_calls)
        finally:
            page.close()
            pool.waitForDone(5000)


if __name__ == "__main__":
    unittest.main()


class SlowSimulationWorkflow:
    def __init__(self):
        self.calls = 0

    def simulate(self, conditions, *, period):
        self.calls += 1
        time.sleep(0.35)
        return SimpleNamespace(
            samples=20,
            hits=11,
            errors=9,
            accuracy=55.0,
            max_win=3,
            max_loss=4,
        )


class HistoryStorage:
    def __init__(self, count=25):
        self.load_calls = 0
        self.runs = [
            {
                "gui_run_id": f"GUI-{index:02d}",
                "started_at": f"2026-10-{index + 1:02d}T12:00:00",
                "experiment_type": "真实回测",
                "parameters": {"condition_count": 3, "period": "最近20期"},
                "snapshot_id": "VIP100_HISTORY",
                "status": "已完成",
                "result_summary": {
                    "experiment_id": f"EXP-{index:02d}",
                    "period": "最近20期",
                    "condition_count": 3,
                    "completed_at": f"2026-10-{index + 1:02d}T12:01:00",
                },
                "error_message": "",
            }
            for index in range(count)
        ]

    def list_gui_runs(self, limit=200):
        self.load_calls += 1
        return self.runs[:limit]


class StrategyLabCrossPageResponsivenessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_simulation_runs_in_worker_without_blocking_gui(self):
        workflow = SlowSimulationWorkflow()
        page = StrategyLabSimulationPage(workflow=workflow)
        try:
            page.set_conditions([SimpleNamespace(condition_id="C-1", name="test condition")])
            page.period_selector.setCurrentText("最近20期")
            started = time.perf_counter()
            page._run()
            elapsed = time.perf_counter() - started
            self.assertLess(elapsed, 0.12, f"simulation blocked GUI for {elapsed:.3f}s")
            self.assertFalse(page.run_button.isEnabled())

            deadline = time.monotonic() + 3.0
            while page._simulation_task is not None and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            self.app.processEvents()

            self.assertIsNone(page._simulation_task)
            self.assertEqual(1, workflow.calls)
            self.assertIn("模拟完成", page.notice.text())
            self.assertEqual(1, page.record_table.rowCount())
            self.assertEqual("最近20期", page._simulation_records[0]["period"])
        finally:
            page.close()
            self.app.processEvents()

    def test_compare_batch_refresh_is_non_blocking_and_deduplicates_inflight_request(self):
        adapter = SlowBatchAdapter()
        page = StrategyLabConditionComparePage(
            data_adapter=adapter, defer_initial_load=True
        )
        timer = QTimer()
        ticks = []
        timer.timeout.connect(lambda: ticks.append(time.perf_counter()))
        timer.start(10)
        try:
            started = time.perf_counter()
            page.refresh()
            page.refresh()
            elapsed = time.perf_counter() - started
            self.assertLess(elapsed, 0.12, f"compare refresh blocked for {elapsed:.3f}s")

            deadline = time.monotonic() + 3.0
            while page._load_task is not None and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.005)
            self.app.processEvents()

            self.assertIsNone(page._load_task)
            self.assertEqual(1, adapter.batch_calls)
            self.assertEqual(2, page.compare_table.rowCount())
            gaps = [later - earlier for earlier, later in zip(ticks, ticks[1:])]
            self.assertTrue(gaps)
            self.assertLess(max(gaps), 0.25)
            self.assertLess(page.last_refresh_timing["gui_apply_ms"], 250.0)
        finally:
            timer.stop()
            page.close()
            self.app.processEvents()

    def test_detail_refresh_coalesces_to_latest_period_without_blocking_gui(self):
        adapter = SlowBatchAdapter(delay=0.25)
        page = StrategyLabPhase2Page(
            condition={"id": "C-001", "name": "条件一", "status": "已完成"},
            data_adapter=adapter,
            storage=SimpleNamespace(),
            defer_initial_refresh=True,
        )
        timer = QTimer()
        ticks = []
        timer.timeout.connect(lambda: ticks.append(time.perf_counter()))
        timer.start(10)
        try:
            started = time.perf_counter()
            page.refresh_period()
            page.period_selector.setCurrentText("最近1000期")
            page.refresh_period()
            elapsed = time.perf_counter() - started
            self.assertLess(elapsed, 0.12, f"detail refresh blocked for {elapsed:.3f}s")

            deadline = time.monotonic() + 4.0
            while (
                page._refresh_task is not None or page._pending_request is not None
            ) and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.005)
            self.app.processEvents()

            self.assertIsNone(page._refresh_task)
            self.assertEqual([100, 1000], adapter.record_limits)
            self.assertEqual("1000", page.record_table.item(0, 0).text())
            self.assertIn("最近1000期", page.period_hint.text())
            gaps = [later - earlier for earlier, later in zip(ticks, ticks[1:])]
            self.assertTrue(gaps)
            self.assertLess(max(gaps), 0.25)
            self.assertLess(page.last_refresh_timing["gui_apply_ms"], 250.0)
        finally:
            timer.stop()
            page.close()
            self.app.processEvents()

    def test_compare_identity_is_rendered_once_after_refresh_and_sort(self):
        page = StrategyLabConditionComparePage(
            data_adapter=SlowBatchAdapter(delay=0), defer_initial_load=True
        )
        conditions = [
            {"id": "C-2", "name": "短编号", "prediction": "大", "status": "已完成"},
            {"id": "CONDITION-LONG-0000001", "name": "长编号", "prediction": "小", "status": "已完成"},
            {"id": "C-010", "name": "普通编号", "prediction": "大", "status": "已完成"},
        ]
        metrics = {
            item["id"]: {
                "participation_count": 20,
                "hit_count": 10,
                "miss_count": 10,
                "accuracy": 50.0,
                "max_hit_streak": 2,
                "max_miss_streak": 2,
            }
            for item in conditions
        }
        payload = {
            "request_id": 1,
            "period": "最近20期",
            "conditions": conditions,
            "selected_ids": [item["id"] for item in conditions],
            "metrics": metrics,
        }
        try:
            page.resize(1800, 700)
            page.show()
            for _ in range(2):
                page._apply_refresh_payload(payload)
                self.app.processEvents()
                self.assertEqual(3, page.compare_table.rowCount())
                for row in range(3):
                    item = page.compare_table.item(row, 0)
                    identity = str(item.data(IDENTITY_ROLE))
                    self.assertEqual(identity, item.text())
                    self.assertEqual(identity, item.data(SORT_VALUE_ROLE))
                    self.assertIsNone(page.compare_table.cellWidget(row, 0))

            page.compare_sort._header_clicked(0)
            self.app.processEvents()
            page.compare_sort._header_clicked(0)
            self.app.processEvents()
            for row in range(3):
                item = page.compare_table.item(row, 0)
                identity = str(item.data(IDENTITY_ROLE))
                self.assertEqual(identity, item.text())
                self.assertIsNone(page.compare_table.cellWidget(row, 0))
        finally:
            page.close()
            self.app.processEvents()

    def test_detail_close_invalidates_running_result(self):
        adapter = SlowBatchAdapter(delay=0.25)
        page = StrategyLabPhase2Page(
            condition={"id": "C-001", "name": "条件一", "status": "已完成"},
            data_adapter=adapter,
            storage=SimpleNamespace(),
            defer_initial_refresh=True,
        )
        page.refresh_period()
        page.close()
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertIsNone(page._refresh_task)
        self.assertEqual(0, page.record_table.rowCount())

    def test_simulation_display_history_is_bounded(self):
        page = StrategyLabSimulationPage(workflow=SlowSimulationWorkflow())
        try:
            page._simulation_records = [
                {
                    "created_at": "2026-10-21 00:00:00",
                    "period": "最近20期",
                    "samples": "20",
                    "hits": "10",
                    "errors": "10",
                    "accuracy": "50.0%",
                    "max_win": "2",
                    "max_loss": "2",
                }
                for _ in range(page.MAX_VISIBLE_RECORDS)
            ]
            page._simulation_request_id = 7
            page._on_simulation_completed(
                7,
                SimpleNamespace(
                    samples=20, hits=10, errors=10, accuracy=50.0,
                    max_win=2, max_loss=2,
                ),
            )
            self.assertEqual(page.MAX_VISIBLE_RECORDS, len(page._simulation_records))
            self.assertEqual(page.MAX_VISIBLE_RECORDS, page.record_table.rowCount())
        finally:
            page.close()
            self.app.processEvents()

    def test_empty_experiment_history_fallback_does_not_block_navigation(self):
        class EmptyHistoryStorage:
            def list_gui_runs(self, limit=200):
                return []

        class SlowHistoryAdapter:
            history_source = None

            def load(self, *, force=False):
                time.sleep(0.35)
                return {
                    "available": True,
                    "source": "test-history",
                    "last_updated": "2026-10-20",
                    "latest_issue": "100",
                    "algorithm_count": 100,
                    "period_count": 5000,
                    "periods": [1],
                }

        started = time.perf_counter()
        page = StrategyLabExperimentHistoryPage(
            storage=EmptyHistoryStorage(),
            data_adapter=SlowHistoryAdapter(),
            defer_initial_refresh=False,
        )
        elapsed = time.perf_counter() - started
        try:
            self.assertLess(elapsed, 0.15, f"history route blocked for {elapsed:.3f}s")
            deadline = time.monotonic() + 2.0
            while page._load_task is not None and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.005)
            self.app.processEvents()
            self.assertIsNone(page._load_task)
            self.assertFalse(hasattr(page, "task_table"))
            self.assertEqual(1, page.experiment_table.rowCount())
            self.assertEqual("VIP100", page.experiment_table.item(0, 0).text())
            self.assertEqual(
                "VIP100_HISTORY", page.experiment_table.item(0, 0).data(256)
            )
            self.assertEqual("VIP100真实历史", page.experiment_table.item(0, 1).text())
        finally:
            page.close()
            self.app.processEvents()

    def test_experiment_history_filters_paginates_without_reloading_storage(self):
        storage = HistoryStorage()
        page = StrategyLabExperimentHistoryPage(
            storage=storage,
            data_adapter=FakeAdapter(),
            defer_initial_refresh=False,
        )
        try:
            deadline = time.monotonic() + 2.0
            while page._load_task is not None and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.005)
            self.app.processEvents()
            self.assertIsNone(page._load_task)
            self.assertFalse(hasattr(page, "task_table"))
            self.assertEqual(10, page.experiment_table.rowCount())
            self.assertEqual("第 1 / 3 页 · 共 25 条实验", page.page_label.text())
            self.assertEqual("上一页", page.previous_page_button.text())
            self.assertEqual("下一页", page.next_page_button.text())
            self.assertFalse(hasattr(page, "page_size_selector"))
            self.assertEqual(1, storage.load_calls)

            page.search_input.setText("GUI-14")
            self.app.processEvents()
            self.assertEqual(1, page.experiment_table.rowCount())
            self.assertEqual("E015", page.experiment_table.item(0, 0).text())
            self.assertEqual("GUI-14", page.experiment_table.item(0, 0).data(256))
            self.assertEqual(1, storage.load_calls)

            page.status_filter.setCurrentText("运行中")
            self.app.processEvents()
            self.assertEqual(0, page.experiment_table.rowCount())
            self.assertEqual(1, storage.load_calls)
        finally:
            page.close()
            self.app.processEvents()
