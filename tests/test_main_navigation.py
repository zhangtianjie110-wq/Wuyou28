from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, QThreadPool
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from app.database import Database
from app.ui.main_window import MainWindow
from app.ui.ui_diy import UIConfigManager
from app.ui.widgets import (
    PAGE_BOTTOM_MARGIN,
    PAGE_SIDE_MARGIN,
    PAGE_TOP_MARGIN,
    PageHeader,
)


EXPECTED_NAVIGATION = [
    "首页",
    "冷热图",
    "走势图",
    "遗漏图",
    "设置",
]

EXPECTED_HISTORY_RANGES = [
    "30",
    "50",
    "100",
    "200",
    "500",
    "1000",
    "5000",
    "10000",
    "50000",
    "全部",
]


class MainNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        gateway_patches = (
            patch("app.integration.gateway.IntegrationGateway.history_omission", return_value={"rows": (), "quality": {}, "actual_sample": 0}),
            patch("app.integration.gateway.IntegrationGateway.history_hot_cold", return_value={"rows": (), "quality": {}, "actual_sample": 0}),
        )
        self.patchers = gateway_patches
        for patcher in self.patchers:
            patcher.start()
        self.window = MainWindow(
            Database(root / "isolated.db"),
            ui_only=True,
            ui_config=UIConfigManager(root / "ui"),
        )

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.application.processEvents()
        # Pages use the global pool for read-only snapshots. Drain those jobs
        # before deleting the per-test SQLite directory, otherwise Windows can
        # reject TemporaryDirectory cleanup while a worker still owns a DB file.
        QThreadPool.globalInstance().waitForDone(5000)
        from strategy_lab.condition_library_page import _LIBRARY_LOAD_POOL
        from strategy_lab.phase2_page import _DETAIL_POOL
        _LIBRARY_LOAD_POOL.waitForDone(10000)
        _DETAIL_POOL.waitForDone(10000)
        self.application.processEvents()
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.temp.cleanup()

    def test_final_navigation_order_and_removed_tools_entry(self):
        actual = [button.text().strip().split()[-1] for button in self.window.nav_buttons]
        self.assertEqual(actual, EXPECTED_NAVIGATION)
        self.assertNotIn("界面设置", self.window.page_indices)
        self.assertIsNone(self.window.strategy_lab_group_title)
        self.assertEqual(
            ["条件生成", "条件预测"],
            [button.text() for button in self.window.strategy_lab_nav_buttons],
        )
        self.assertTrue(
            all(button.objectName() == "NavButton" for button in self.window.strategy_lab_nav_buttons)
        )
        self.window.show()
        self.application.processEvents()
        self.assertTrue(all(button.isVisible() for button in self.window.strategy_lab_nav_buttons))
        self.assertTrue(all(not button.isHidden() for button in self.window.strategy_lab_nav_buttons))
        visible_primary_buttons = [
            button
            for button in self.window.findChildren(QPushButton, "NavButton")
            if button.isVisible()
        ]
        nav_layout = self.window.strategy_lab_nav_buttons[0].parentWidget().layout()
        visible_primary_labels = [
            button.text().strip()
            for button in sorted(visible_primary_buttons, key=nav_layout.indexOf)
        ]
        self.assertEqual(
            ["首页", "冷热图", "走势图", "遗漏图", "条件生成", "条件预测", "设置"],
            visible_primary_labels,
        )
        self.assertNotIn("走势图分析", actual)
        self.assertNotIn("组合走势", actual)

    def test_dev_preview_does_not_construct_runtime_services(self):
        root = Path(self.temp.name) / "dev-preview"
        with (
            patch.dict(
                os.environ,
                {
                    "WUYOU28_DEV_HOME": str(root),
                    "WUYOU28_SYNC_ENABLED": "0",
                },
            ),
            patch("app.ui.main_window.RuntimeManager") as runtime_manager,
        ):
            window = MainWindow(
                Database(root / "ui-only" / "ui_only.db"),
                ui_only=True,
                ui_config=UIConfigManager(root / "ui"),
                app_mode="DEV",
            )
            try:
                self.assertIsNone(window.runtime_manager)
                runtime_manager.assert_not_called()
            finally:
                window.close()
                window.deleteLater()
                self.application.processEvents()

    def test_runtime_start_launches_history_sync_for_homepage_catchup(self):
        calls = []
        self.window._offer_legacy_credential_migration = lambda: calls.append("migration")
        self.window.runtime_manager = type(
            "RuntimeManagerStub",
            (),
            {
                "start": lambda _self: {"runtime": "started"},
                "stop": lambda _self: None,
            },
        )()
        self.window._schedule_history_sync = lambda: calls.append("history-sync")

        self.window._start_runtime_services()

        self.assertEqual(["migration", "history-sync"], calls)
        self.assertEqual("started", self.window.startup_audit["runtime"])

    def test_successful_history_sync_schedules_strategy_lab_closed_loop(self):
        calls = []
        self.window._schedule_strategy_lab_recovery = lambda: calls.append("lab-recovery")
        self.window.home_page.home_history_page.force_refresh = lambda: calls.append("home")

        self.window._apply_history_sync_result({"status": "SUCCESS"})

        self.assertEqual(["home", "lab-recovery"], calls)

    def test_deferred_saved_default_does_not_override_user_navigation(self):
        from PySide6.QtTest import QTest

        self.window.show_page_by_name("回测统计")
        self.window._show_saved_default_page()
        QTest.qWait(60)
        self.assertTrue(self.window._user_navigation_started)
        self.assertIs(
            self.window.stack.currentWidget(), self.window.strategy_experiment_page
        )
        page = self.window.strategy_experiment_page.ensure_loaded()
        self.assertIs(page.page_stack.currentWidget(), page.page_stack.widget(0))

    def test_strategy_lab_subnavigation_owns_the_active_selection(self):
        from PySide6.QtTest import QTest

        self.window.show_page_by_name("冷热图")
        hot_cold_button = next(
            button for button in self.window.nav_buttons if button.text() == "冷热图"
        )
        self.assertTrue(hot_cold_button.isChecked())

        self.window._show_strategy_lab_route("library")
        QTest.qWait(60)
        self.assertFalse(any(button.isChecked() for button in self.window.nav_buttons))
        self.assertTrue(self.window.strategy_lab_nav_routes["library"].isChecked())
        self.assertFalse(self.window.strategy_lab_nav_routes["home"].isChecked())

        # Navigating out clears child selection and cancels any delayed route.
        hot_cold_button.click()
        self.assertTrue(hot_cold_button.isChecked())
        self.assertFalse(any(button.isChecked() for button in self.window.strategy_lab_nav_buttons))
        self.assertIsNone(self.window._strategy_route_pending)

    def test_all_strategy_lab_routes_keep_content_and_selection_in_sync(self):
        from PySide6.QtTest import QTest

        route_pages = {
            "home": lambda page: page.page_stack.widget(0),
            "library": lambda page: page.library_page,
        }
        page = self.window.strategy_experiment_page.ensure_loaded()

        # Exercise rapid clicks first. Only the newest route may be applied.
        for route in route_pages:
            self.window._show_strategy_lab_route(route)
        QTest.qWait(80)
        self.assertIs(page.page_stack.currentWidget(), page.library_page)
        self.assertTrue(self.window.strategy_lab_nav_routes["library"].isChecked())

        for route, expected_page in route_pages.items():
            self.window.strategy_lab_nav_routes[route].click()
            QTest.qWait(80)
            self.assertIs(
                self.window.stack.currentWidget(),
                self.window.strategy_experiment_page,
                route,
            )
            self.assertIs(page.page_stack.currentWidget(), expected_page(page), route)
            self.assertTrue(self.window.strategy_lab_nav_routes[route].isChecked(), route)
            self.assertEqual(
                [route],
                [
                    key
                    for key, button in self.window.strategy_lab_nav_routes.items()
                    if button.isChecked()
                ],
            )
            if route == "library":
                from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage

                self.assertIsInstance(page.page_stack.currentWidget(), StrategyLabConditionLibraryPage)
                self.assertIsNot(page.page_stack.currentWidget(), page.page_stack.widget(0))

        page._show_home()
        self.application.processEvents()
        self.assertIs(page.page_stack.currentWidget(), page.page_stack.widget(0))
        self.assertTrue(self.window.strategy_lab_nav_routes["home"].isChecked())

        self.window.show_page_by_name("首页")
        self.application.processEvents()
        self.assertIs(self.window.stack.currentWidget(), self.window.home_page)
        self.assertFalse(any(button.isChecked() for button in self.window.strategy_lab_nav_buttons))

    def test_home_background_load_is_started_from_main_window(self):
        self.application.processEvents()
        self.assertTrue(self.window.home_page._background_load_started)

    def test_home_manual_refresh_uses_background_loader_without_sync_service(self):
        calls = []
        self.window.home_page.refresh = lambda **kwargs: self.fail(
            "full homepage refresh must not run synchronously on the GUI thread"
        )
        self.window.home_page.request_manual_refresh = (
            lambda: calls.append("background") or True
        )
        self.window.stack.setCurrentWidget(self.window.home_page)

        self.window._refresh_current_page()

        self.assertEqual(["background"], calls)

    def test_home_refresh_signals_expose_started_success_and_failure(self):
        self.window.home_page.refresh_started.emit()
        self.assertIn("正在刷新首页数据", self.window.statusBar().currentMessage())
        self.window.home_page.refresh_completed.emit("首页数据刷新完成")
        self.assertEqual("首页数据刷新完成", self.window.statusBar().currentMessage())
        self.window.home_page.refresh_failed.emit("首页刷新失败：测试错误")
        self.assertEqual("首页刷新失败：测试错误", self.window.statusBar().currentMessage())

    def test_home_data_changed_refresh_uses_background_loader(self):
        calls = []
        self.window.home_page.refresh = lambda **kwargs: self.fail(
            "data-changed signal must not run a synchronous homepage refresh"
        )
        self.window.home_page.refresh_from_source = lambda: calls.append("background")
        self.window.stack.setCurrentWidget(self.window.home_page)

        self.window.refresh_all()

        self.assertEqual(["background"], calls)

    def test_every_navigation_page_opens(self):
        for name in EXPECTED_NAVIGATION:
            page = self.window.stack.widget(self.window.page_indices[name])
            page.refresh = lambda: None
            self.window.show_page_by_name(name)
            self.assertIs(self.window.stack.currentWidget(), page, name)

    def test_legacy_pages_remain_instantiated_but_are_hidden_from_primary_nav(self):
        actual = [button.text().strip().split()[-1] for button in self.window.nav_buttons]
        self.assertIsNotNone(self.window.strategy_research_page)
        self.assertIsNotNone(self.window.hot_cold_page)
        self.assertNotIn("策略研究", actual)
        self.assertNotIn("遗漏间隔", actual)

    def test_final_navigation_targets_original_pages(self):
        actual = [button.text().strip().split()[-1] for button in self.window.nav_buttons]
        self.assertNotIn("历史分析", actual)
        for name, page in (
            ("冷热图", self.window.data_analysis_page),
            ("走势图", self.window.trend_page),
            ("遗漏图", self.window.omission_page),
        ):
            self.assertIn(name, actual)
            self.assertIs(self.window.stack.widget(self.window.page_indices[name]), page)
        self.assertIs(
            self.window.stack.widget(self.window.page_indices["策略实验室"]),
            self.window.strategy_experiment_page,
        )

    def test_legacy_names_open_the_new_menu_targets(self):
        for old_name, page in (
            ("数据分析", self.window.data_analysis_page),
            ("开奖走势", self.window.trend_page),
            ("遗漏分析", self.window.omission_page),
        ):
            self.window.show_page_by_name(old_name)
            self.assertIs(self.window.stack.currentWidget(), page)

    def test_removed_experiment_routes_fall_back_to_home(self):
        self.window.show_page_by_name("实验室")
        self.assertIs(self.window.stack.currentWidget(), self.window.home_page)

        for name in ("实验历史", "条件对比"):
            self.window.show_page_by_name(name)
            self.assertIs(self.window.stack.currentWidget(), self.window.home_page)

    def test_lazy_pages_expand_to_full_available_width(self):
        from PySide6.QtTest import QTest

        self.window.resize(1920, 1080)
        self.window.show()
        self.window.show_page_by_name("走势图")
        page = self.window.trend_page.ensure_loaded()
        QTest.qWait(80)

        self.assertEqual(16777215, page.maximumWidth())
        self.assertGreaterEqual(page.width(), self.window.stack.width() - 8)

    def test_all_primary_pages_share_home_border_alignment(self):
        expected = (
            PAGE_SIDE_MARGIN,
            PAGE_TOP_MARGIN,
            PAGE_SIDE_MARGIN,
            PAGE_BOTTOM_MARGIN,
        )
        home_margins = self.window.home_page.confirmed_home_layout.contentsMargins()
        self.assertEqual(
            expected,
            (
                home_margins.left(),
                home_margins.top(),
                home_margins.right(),
                home_margins.bottom(),
            ),
        )

        for lazy_page in (
            self.window.data_analysis_page,
            self.window.trend_page,
            self.window.omission_page,
            self.window.settings_page,
            self.window.strategy_experiment_page,
        ):
            page = lazy_page.ensure_loaded()
            margins = page.layout().contentsMargins()
            self.assertEqual(
                expected,
                (margins.left(), margins.top(), margins.right(), margins.bottom()),
                page.objectName(),
            )

        compact = self.window.home_page.home_history_page.layout().contentsMargins()
        self.assertEqual((0, 0, 0, 10), (
            compact.left(), compact.top(), compact.right(), compact.bottom()
        ))
        analysis_inner = self.window.data_analysis_page.ensure_loaded().content.layout().contentsMargins()
        self.assertEqual((0, 0, 0, 0), (
            analysis_inner.left(), analysis_inner.top(),
            analysis_inner.right(), analysis_inner.bottom()
        ))

    def test_history_analysis_legacy_alias_opens_trend_page(self):
        self.window.show_page_by_name("历史分析")
        self.assertIs(
            self.window.stack.currentWidget(),
            self.window.trend_page,
        )

    def test_repeated_navigation_reuses_pages_and_keeps_one_visible_window(self):
        history = self.window.history_page.ensure_loaded()
        history.refresh = lambda: None
        original_table = history.table
        self.window.show()

        for _ in range(100):
            self.window.show_page_by_name("历史数据旧版")
            self.window.show_page_by_name("首页")
        self.application.processEvents()

        self.assertIs(history, self.window.history_page.ensure_loaded())
        self.assertIs(original_table, history.table)
        self.assertIs(history.parentWidget(), self.window.history_page)
        visible_windows = [
            widget for widget in self.application.topLevelWidgets() if widget.isVisible()
        ]
        self.assertEqual([self.window], visible_windows)

    def test_strategy_lab_first_navigation_keeps_compatibility_widgets_embedded(self):
        self.window.show()
        self.window.show_page_by_name("策略实验室")
        self.application.processEvents()

        visible_windows = [
            widget
            for widget in self.application.topLevelWidgets()
            if widget.isVisible()
        ]
        orphan_widgets = [
            widget
            for widget in self.application.topLevelWidgets()
            if widget is not self.window and widget.parent() is None
        ]
        self.assertEqual([self.window], visible_windows)
        self.assertEqual([], orphan_widgets)
        self.assertIs(
            self.window.strategy_experiment_page.parentWidget(),
            self.window.stack,
        )

    def test_history_reentry_bypasses_navigation_refresh_cache(self):
        history = self.window.history_page.ensure_loaded()
        calls = []
        history.refresh = lambda: calls.append("refresh")
        index = self.window.page_indices["历史数据旧版"]
        self.window._navigation_refreshed.add(index)
        self.window.stack.setCurrentIndex(index)
        self.window._pending_page_refresh = index

        self.window._run_pending_page_refresh()

        assert calls == ["refresh"]

    def test_page_header_never_exposes_subtitle_as_a_top_level_window(self):
        shown_top_levels = []

        class Recorder(QObject):
            def eventFilter(self, watched, event):
                if (
                    event.type() == QEvent.Type.Show
                    and isinstance(watched, QWidget)
                    and watched.isWindow()
                ):
                    shown_top_levels.append(watched.objectName())
                return False

        recorder = Recorder()
        self.application.installEventFilter(recorder)
        host = QWidget()
        try:
            header = PageHeader("历史数据", "查看历史记录", host)
            self.application.processEvents()
            self.assertIs(header.subtitle_label.parentWidget(), header)
            self.assertNotIn("PageHeaderSubtitle", shown_top_levels)
        finally:
            host.close()
            host.deleteLater()
            self.application.removeEventFilter(recorder)
            self.application.processEvents()

    def test_new_draw_forces_cached_omission_page_to_reload(self):
        page = self.window.omission_page.ensure_loaded()
        calls = []
        page.force_refresh = lambda: calls.append("forced")
        self.window.home_page.refresh_from_source = lambda: calls.append("home")
        self.window.stack.setCurrentWidget(self.window.omission_page)

        self.window._sync_draw_pages("3488991")
        self.application.processEvents()

        self.assertGreaterEqual(calls.count("home"), 1)
        self.assertEqual(1, calls.count("forced"))
        self.assertLess(calls.index("home"), calls.index("forced"))

    def test_new_draw_defers_strategy_lab_refresh_until_history_sync(self):
        calls = []
        page = self.window.strategy_experiment_page.ensure_loaded()
        page.refresh = lambda: calls.append("lab")
        self.window.home_page.refresh_from_source = lambda: calls.append("home")
        self.window.stack.setCurrentWidget(self.window.strategy_experiment_page)
        # Drain the lazy page's one-time startup refresh before exercising the
        # draw path; that startup refresh is unrelated to the draw event.
        self.application.processEvents()
        calls.clear()

        self.window._sync_draw_pages("3488991", sync_predictions=False)
        self.application.processEvents()

        self.assertEqual(["home"], calls)

    def test_new_draw_triggers_prediction_before_targeted_sync(self):
        calls = []
        self.window._schedule_history_sync = lambda: calls.append(("history-sync",))
        self.window._sync_draw_pages = lambda issue, **kwargs: calls.append(
            ("draw", issue, kwargs.get("sync_predictions"))
        )
        self.window.home_page.start_prediction_sync = lambda issue=None, trace=None: calls.append(
            ("sync", issue, trace)
        ) or True

        def trigger(payload, callback=None):
            calls.append(("trigger", payload["nbr"]))
            callback(
                {
                    "status": "READY",
                    "target_issue": "3488992",
                    "trace": {"t7": 7.0},
                }
            )
            return {"status": "ENQUEUED"}

        # DEV mode deliberately has no live runtime manager. This test owns
        # an isolated trigger so it never constructs or calls formal services.
        from types import SimpleNamespace
        with patch.object(self.window, "runtime_manager", SimpleNamespace(trigger_next_prediction=trigger)):
            self.window._on_new_draw({"nbr": "3488991"})

        self.assertEqual(
            [
                ("draw", "3488991", False),
                ("history-sync",),
                ("trigger", "3488991"),
                ("sync", "3488992", {"t7": 7.0}),
            ],
            calls,
        )

    def test_prediction_sync_waits_for_ready_status(self):
        calls = []
        self.window.home_page.start_prediction_sync = lambda issue=None, trace=None: calls.append(
            (issue, trace)
        )

        self.window._on_prediction_ready(
            {"status": "IN_PROGRESS", "target_issue": "3488992", "trace": {"wait": 1}}
        )
        self.window._on_prediction_ready(
            {"status": "ERROR", "target_issue": "3488992", "trace": {"failed": 1}}
        )
        self.assertEqual([], calls)

        self.window._on_prediction_ready(
            {"status": "READY", "target_issue": "3488992", "trace": {"ready": 1}}
        )
        self.assertEqual([("3488992", {"ready": 1})], calls)


if __name__ == "__main__":
    unittest.main()
