from __future__ import annotations

import os
import unittest
from threading import Event
from time import monotonic, perf_counter, sleep
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QThreadPool, QTimer, Qt
from PySide6.QtWidgets import QApplication

from app.integration.models import DrawRecord, Vip100Batch, Vip100Prediction
from app.ui.home_page import (
    HomePage,
    _ACTIVE_HOME_DATA_TASKS,
    _HomeDataTask,
    _ScratchOverlay,
    _plan_display_labels,
)


class FakeDraws:
    def latest(self):
        return DrawRecord("3486500", "2026-09-26T12:00:00+08:00", "8+2+5=15", "大单")

    def recent(self, _limit):
        return [self.latest()]


class FakeVip100:
    def latest(self):
        return None


class HighLoadVip100:
    def __init__(self, batches):
        self._batches = {batch.issue: batch for batch in batches}

    def list_issues(self, limit):
        return sorted(self._batches, key=int, reverse=True)[:limit]

    def get(self, issue):
        return self._batches.get(str(issue))

    def latest(self):
        issues = self.list_issues(1)
        return self.get(issues[0]) if issues else None


class FakeStrategies:
    def status(self):
        return {
            "database_status": "ONLINE",
            "lifecycle_counts": {"RESEARCH_ONLY": 2, "CANDIDATE": 1, "VERIFIED": 1},
        }

    def list_strategies(self, _limit):
        return []


class FakeDataCenter:
    def snapshot(self, recent_limit=10):
        return {
            "recent": [
                {
                    "issue": "3486500",
                    "draw_status": "DRAWN",
                    "vip100_count": 100,
                    "hash_status": "HASH_OK",
                    "outcome_status": "SETTLED",
                    "strategy_ingest_status": "INGESTED",
                    "data_time": "2026-09-26T12:00:00+08:00",
                }
            ]
        }


class FakeGateway:
    draws = FakeDraws()
    vip100 = FakeVip100()
    strategies = FakeStrategies()
    data_center = FakeDataCenter()

    def health(self):
        return {
            "DRAW_SOURCE_STATUS": "ONLINE",
            "DRAW_LATEST_ISSUE": "3486500",
            "VIP100_STATUS": "RUNNING",
            "VIP100_LATEST_ISSUE": "3486501",
            "VIP100_PREDICTION_COUNT": 100,
            "VIP100_HASH_STATUS": "HASH_OK",
            "STRATEGY_ENGINE_STATUS": "RUNNING",
            "DATA_FRESHNESS": "FRESH",
        }


def _batch(issue: str, values: list[str]) -> Vip100Batch:
    return Vip100Batch(
        issue=issue,
        generated_at="2026-09-26T12:00:00+08:00",
        engine_version="VIP100LocalEngine/1.0.0",
        algorithm_hash="protected",
        history_hash="protected",
        input_hash="protected",
        source="VIP100_LOCAL_V2",
        actual_result=None,
        predictions=tuple(
            Vip100Prediction(
                position=index,
                algorithm_id=f"algorithm-{index}",
                algorithm_name=str(index),
                formula="protected",
                prediction=15,
                combination=value,
                hit=None,
            )
            for index, value in enumerate(values, 1)
        ),
    )


class HomePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_home_uses_official_snapshot_and_shows_core_status(self):
        page = HomePage(object(), gateway=FakeGateway())
        try:
            self.assertEqual("3486500", page.draw_issue.text())
            self.assertEqual("8 + 2 + 5", page.draw_numbers.text())
            self.assertIn("大 · 单 · 大单", page.draw_summary.text())
            self.assertEqual("100/100", page.status_cards["vip"].value_label.text())
            self.assertEqual(1, page.recent_table.rowCount())
        finally:
            page.close()

    def test_closing_home_keeps_inflight_snapshot_task_alive_until_worker_returns(self):
        entered = Event()
        release = Event()

        class BlockingGateway(FakeGateway):
            def health(self):
                entered.set()
                release.wait(3.0)
                raise RuntimeError("controlled test stop")

        page = HomePage(object(), gateway=BlockingGateway())
        page._start_background_load()
        task = page._background_task
        page_closed = False
        try:
            self.assertIsNotNone(task)
            self.assertTrue(entered.wait(1.0), "snapshot worker did not start")
            self.assertFalse(task.autoDelete())
            self.assertIn(task, _ACTIVE_HOME_DATA_TASKS)
            page.close()
            page.deleteLater()
            self.app.processEvents()
            page_closed = True
            release.set()
            deadline = monotonic() + 3.0
            while task in _ACTIVE_HOME_DATA_TASKS and monotonic() < deadline:
                self.app.processEvents()
                sleep(0.01)
            self.assertNotIn(task, _ACTIVE_HOME_DATA_TASKS)
        finally:
            release.set()
            if not page_closed:
                page.close()
                page.deleteLater()
                self.app.processEvents()

    def test_home_classic_result_uses_saved_scratch_setting(self):
        class SettingsDatabase:
            scratch_enabled = True

            def get_setting(self, key, default=""):
                if key == "scratch_enabled":
                    return "1" if self.scratch_enabled else "0"
                return default

        database = SettingsDatabase()
        page = HomePage(database, gateway=FakeGateway())
        try:
            page._render_draw(FakeDraws().latest())
            self.assertTrue(page._scratch_enabled)
            self.assertTrue(page.scratch_button.isHidden())
            self.assertFalse(page.scratch_overlay.isHidden())

            database.scratch_enabled = False
            page._render_draw(FakeDraws().latest())
            self.assertFalse(page._scratch_enabled)
            self.assertTrue(page.scratch_button.isHidden())
            self.assertTrue(page.scratch_overlay.isHidden())

            database.scratch_enabled = True
            page._render_draw(DrawRecord("3486501", "", "", ""))
            self.assertTrue(page.scratch_button.isHidden())
            self.assertTrue(page.scratch_overlay.isHidden())

            page._render_draw(FakeDraws().latest())
            self.assertTrue(page.scratch_button.isHidden())
            self.assertFalse(page.scratch_overlay.isHidden())
        finally:
            page.close()

    def test_home_scratch_entry_stays_hidden_for_classic_layout(self):
        class SettingsDatabase:
            def get_setting(self, key, default=""):
                return "1" if key == "scratch_enabled" else default

        page = HomePage(SettingsDatabase(), gateway=FakeGateway())
        try:
            page.resize(1200, 800)
            page.show()
            self.app.processEvents()
            self.assertTrue(page.scratch_button.isHidden())
            self.assertFalse(page.scratch_overlay.isHidden())
        finally:
            page.close()

    def test_scratch_drag_batches_brush_stamps_into_one_paint_operation(self):
        app = QApplication.instance() or QApplication([])
        overlay = _ScratchOverlay()
        overlay.resize(300, 50)
        overlay.show()
        app.processEvents()
        overlay.reset()
        overlay._last_point = QPointF(10, 25)
        calls = []
        original_erase = overlay._erase_points

        def record_erase(points):
            points = tuple(points)
            calls.append(len(points))
            original_erase(points)

        class MoveEvent:
            @staticmethod
            def buttons():
                return Qt.MouseButton.LeftButton

            @staticmethod
            def position():
                return QPointF(100, 25)

        overlay._erase_points = record_erase
        overlay._check_reveal = lambda: None
        try:
            overlay.mouseMoveEvent(MoveEvent())
            self.assertEqual(1, len(calls))
            self.assertGreater(calls[0], 1)
        finally:
            overlay.close()

    def test_prediction_display_accepts_only_the_four_combination_labels(self):
        for combination in ("大单", "大双", "小单", "小双"):
            self.assertEqual((combination,), _plan_display_labels(combination, "组合"))

    def test_background_load_keeps_core_data_when_strategy_storage_is_missing(self):
        class MissingStrategies:
            def status(self):
                raise FileNotFoundError("strategy_research.sqlite3")

            def list_strategies(self, _limit):
                raise FileNotFoundError("strategy_research.sqlite3")

        class Gateway(FakeGateway):
            strategies = MissingStrategies()

        finished = []
        failed = []
        task = _HomeDataTask(Gateway())
        task.signals.finished.connect(finished.append)
        task.signals.failed.connect(failed.append)
        task.run()

        self.assertFalse(failed)
        self.assertEqual(1, len(finished))
        self.assertEqual("3486500", finished[0]["latest"].issue)
        self.assertEqual({}, finished[0]["strategy_status"])
        self.assertEqual((), finished[0]["strategies"])

    def test_source_refresh_is_replayed_when_draw_arrives_during_background_load(self):
        page = HomePage(object(), gateway=FakeGateway())
        try:
            starts = []
            page._background_loading = True
            page._home_payload = {"stale": True}
            page._start_background_load = lambda: starts.append("started")

            page.refresh_from_source()
            self.assertTrue(page._source_refresh_pending)
            self.assertIsNone(page._home_payload)

            page._background_loading = False
            page.refresh_from_source()
            self.assertFalse(page._source_refresh_pending)
            self.assertEqual(["started"], starts)
        finally:
            page.close()

    def test_manual_refresh_reports_success_failure_and_coalesces_clicks(self):
        page = HomePage(object(), gateway=FakeGateway())
        started = []
        completed = []
        failed = []
        page.refresh_started.connect(lambda: started.append(True))
        page.refresh_completed.connect(completed.append)
        page.refresh_failed.connect(failed.append)
        try:
            with patch.object(
                page, "start_prediction_sync", return_value=True
            ) as start_sync, patch.object(page, "refresh_from_source"):
                page._background_loading = True
                self.assertTrue(page.request_manual_refresh())
                self.assertFalse(page.request_manual_refresh())
                self.assertEqual(1, start_sync.call_count)
            self.assertEqual([True], started)

            page._background_request_id = 11
            page._background_loading = True
            with patch.object(page, "_apply_background_payload", return_value=True):
                page._on_background_load_finished({"_request_id": 11})
            self.assertEqual(["首页数据刷新完成"], completed)
            self.assertFalse(page._manual_refresh_pending)

            with patch.object(page, "start_prediction_sync", return_value=False), patch.object(
                page, "refresh_from_source"
            ):
                page._background_loading = True
                self.assertTrue(page.request_manual_refresh())
            task = _HomeDataTask(FakeGateway(), request_id=12)
            task._done.set()
            page._background_task = task
            page._background_request_id = 12
            page._on_background_load_failed("injected read failure")
            self.assertEqual(["首页刷新失败：injected read failure"], failed)
            self.assertFalse(page._manual_refresh_pending)
        finally:
            page.close()

    def test_next_prediction_counts_and_manual_result(self):
        page = HomePage(object(), gateway=FakeGateway())
        try:
            values = ["大单"] * 26 + ["大双"] * 27 + ["小单"] * 27 + ["小双"] * 20
            page._current_draw = DrawRecord("100", "", "", "")
            page._render_next_prediction_counts(_batch("101", values), ())
            self.assertEqual(
                {"大单": "26", "大双": "27", "小单": "27", "小双": "20"},
                {key: label.text() for key, label in page.next_prediction_counts.items()},
            )
            page.next_result_input.setText("11")
            page._calculate_next_prediction_result()
            self.assertEqual("正确 27  ·  错误 73", page.next_result_summary.text())
        finally:
            page.close()

    def test_next_prediction_uses_exact_next_issue_without_future_fallback(self):
        page = HomePage(object(), gateway=FakeGateway())
        try:
            values = ["大单"] * 25 + ["大双"] * 25 + ["小单"] * 25 + ["小双"] * 25
            page._current_draw = DrawRecord("100", "", "", "")
            page._render_next_prediction_counts(_batch("102", values), (_batch("103", values),))
            self.assertEqual("101期", page.next_prediction_issue.text())
            self.assertTrue(all(label.text() == "等待预测" for label in page.next_prediction_counts.values()))
        finally:
            page.close()

    def test_home_plan_stats_run_off_gui_thread_with_bounded_event_loop_delay(self):
        page = HomePage(object(), gateway=FakeGateway())
        pool = QThreadPool()
        pool.setMaxThreadCount(1)
        timer = QTimer()
        timer.setInterval(5)
        tick_gaps = []
        last_tick = [perf_counter()]

        def record_tick():
            now = perf_counter()
            tick_gaps.append((now - last_tick[0]) * 1000.0)
            last_tick[0] = now

        timer.timeout.connect(record_tick)
        try:
            page._legacy_prediction_ui_removed = False
            page._render_plan_cards = lambda: None
            page._render_plan_detail = lambda: None
            batches = [
                _batch(str(3486401 + index), ["大单"] * 100)
                for index in range(100)
            ]
            draws = {
                str(3486401 + index): DrawRecord(
                    str(3486401 + index), "2026-09-26T12:00:00+08:00", "8+2+5=15", "大单"
                )
                for index in range(100)
            }
            high_load_gateway = FakeGateway()
            high_load_gateway.draws = type(
                "HighLoadDraws",
                (),
                {
                    "recent": lambda self, limit: list(draws.values())[:limit],
                    "latest": lambda self: list(draws.values())[-1],
                },
            )()
            high_load_gateway.vip100 = HighLoadVip100(batches)
            task = _HomeDataTask(high_load_gateway, request_id=17)
            finished = []
            failed = []
            task.signals.finished.connect(finished.append)
            task.signals.failed.connect(failed.append)

            # Start timing after fixture construction; the first tick must
            # measure worker/event-loop delay, not building 10,000 predictions.
            last_tick[0] = perf_counter()
            timer.start()
            worker_started = perf_counter()
            pool.start(task)
            deadline = monotonic() + 5.0
            while not finished and not failed and monotonic() < deadline:
                self.app.processEvents()
                sleep(0.001)
            worker_ms = (perf_counter() - worker_started) * 1000.0
            self.assertFalse(failed)
            self.assertTrue(finished, "100x100 homepage worker timed out")

            payload = finished[0]
            apply_started = perf_counter()
            with patch(
                "app.ui.home_page._compute_plan_stats",
                side_effect=AssertionError("GUI recomputed prebuilt plan statistics"),
            ):
                page._draw_records = draws
                page._set_plan_data(
                    payload["vip_batch"],
                    payload["vip_batches"],
                    plan_stats=payload["plan_stats"],
                )
            apply_ms = (perf_counter() - apply_started) * 1000.0
            until = monotonic() + 0.02
            while monotonic() < until:
                self.app.processEvents()
                sleep(0.001)
            timer.stop()
            event_loop_delay_ms = max(tick_gaps, default=worker_ms)
            print(
                "HOME_100X100 "
                f"worker_ms={worker_ms:.3f} gui_apply_ms={apply_ms:.3f} "
                f"event_loop_delay_ms={event_loop_delay_ms:.3f}"
            )
            self.assertEqual(100, len(page._plan_stats))
            self.assertEqual(100, len(page._plan_stats[1].history))
            self.assertLess(
                event_loop_delay_ms,
                250.0,
                f"homepage event loop stalled for {event_loop_delay_ms:.3f}ms",
            )
        finally:
            timer.stop()
            pool.waitForDone(5000)
            page.close()

    def test_stale_background_result_cannot_overwrite_newer_request(self):
        page = HomePage(object(), gateway=FakeGateway())
        try:
            page._background_request_id = 8
            page._background_loading = True
            page._background_task = None
            with patch.object(page, "_apply_background_payload") as apply_payload:
                page._on_background_load_finished({"_request_id": 7})
            apply_payload.assert_not_called()
            self.assertIsNone(page._home_payload)
        finally:
            page.close()

    def test_closed_home_rejects_late_background_result_and_new_task(self):
        page = HomePage(object(), gateway=FakeGateway())
        try:
            page.show()
            self.app.processEvents()
            page.close()
            self.assertTrue(page._closed)
            closed_request_id = page._background_request_id
            with patch.object(page, "_apply_background_payload") as apply_payload:
                page._on_background_load_finished(
                    {"_request_id": closed_request_id}
                )
            apply_payload.assert_not_called()
            page._background_load_started = False
            page._start_background_load()
            self.assertIsNone(page._background_task)
        finally:
            page.close()

    def test_next_prediction_marks_partial_batch_incomplete(self):
        page = HomePage(object(), gateway=FakeGateway())
        try:
            values = ["大单"] * 25 + ["大双"] * 25 + ["小单"] * 25
            page._current_draw = DrawRecord("100", "", "", "")
            page._render_next_prediction_counts(_batch("101", values), ())
            self.assertTrue(all(label.text() == "数据不完整" for label in page.next_prediction_counts.values()))
        finally:
            page.close()

    def test_sync_completion_refreshes_gui_without_manual_action(self):
        page = HomePage(object(), gateway=FakeGateway())
        try:
            refreshed = []
            page.refresh_from_source = lambda: refreshed.append("refresh")
            page._prediction_sync_running = True
            trace = {f"t{index}": float(index) for index in range(1, 10)}

            page._on_prediction_sync_finished(
                {"status": "SUCCESS", "_stage4_timing": trace}
            )

            self.assertEqual(["refresh"], refreshed)
            self.assertFalse(page._prediction_sync_running)
            self.assertEqual(trace, page._stage4_trace_pending)
            metrics = page._timing_metrics({**trace, "t10": 10.0})
            self.assertEqual(1000.0, metrics["DRAW_TO_TRIGGER"])
            self.assertEqual(9000.0, metrics["TOTAL_DRAW_TO_DISPLAY"])
        finally:
            page.close()

    def test_targeted_sync_transient_failure_retries_same_issue(self):
        page = HomePage(object(), gateway=FakeGateway())
        try:
            refreshed = []
            page.refresh_from_source = lambda: refreshed.append("refresh")
            page._prediction_sync_running = True
            with patch("app.ui.home_page.QTimer.singleShot") as single_shot:
                page._on_prediction_sync_finished(
                    {
                        "status": "ERROR",
                        "target_issue": "101",
                        "error_type": "TRANSPORT_FAILURE",
                        "retryable": True,
                        "_stage4_timing": {"t7": 7.0},
                    }
                )
            self.assertEqual(1, single_shot.call_count)
            self.assertEqual(250, single_shot.call_args.args[0])
            self.assertEqual(1, page._prediction_sync_retries["101"])
            self.assertEqual(
                [],
                refreshed,
                "failed remote sync must not trigger another full homepage reload",
            )
        finally:
            page.close()

    def test_targeted_sync_permanent_failure_is_not_retried(self):
        page = HomePage(object(), gateway=FakeGateway())
        try:
            page._prediction_sync_running = True
            with patch("app.ui.home_page.QTimer.singleShot") as single_shot:
                page._on_prediction_sync_finished(
                    {
                        "status": "ERROR",
                        "target_issue": "101",
                        "error_type": "INVALID_DOCUMENT",
                        "retryable": False,
                    }
                )
            single_shot.assert_not_called()
            self.assertNotIn("101", page._prediction_sync_retries)
        finally:
            page.close()

    def test_duplicate_active_issue_is_coalesced_without_pending_worker(self):
        page = HomePage(object(), gateway=FakeGateway())
        try:
            page._prediction_sync_running = True
            page._prediction_sync_task = type("ActiveTask", (), {"issue": "101"})()

            started = page.start_prediction_sync("101", trace={"duplicate": 1})

            self.assertFalse(started)
            self.assertIsNone(page._prediction_sync_pending)
        finally:
            page._prediction_sync_task = None
            page.close()


if __name__ == "__main__":
    unittest.main()
