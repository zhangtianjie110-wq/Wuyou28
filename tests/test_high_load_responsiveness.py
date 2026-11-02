from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import QApplication

from app.database import Database
from app.ui.main_window import MainWindow
from app.ui.ui_diy import UIConfigManager


def test_strategy_route_burst_coalesces_to_latest_destination(tmp_path: Path):
    application = QApplication.instance() or QApplication([])
    window = MainWindow(
        Database(tmp_path / "isolated.db"),
        ui_only=True,
        ui_config=UIConfigManager(tmp_path / "ui"),
        app_mode="DEV",
    )
    try:
        window.show_page_by_name("条件生成")
        for _ in range(100):
            for name in ("条件生成", "条件预测"):
                window.show_page_by_name(name)
        # The route is intentionally coalesced by a 30 ms single-shot timer;
        # processEvents() alone does not advance a timer whose deadline has
        # not elapsed yet. Verify the final destination rather than observing
        # a signal whose callback order is an implementation detail.
        from PySide6.QtTest import QTest
        QTest.qWait(60)
        application.processEvents()
        assert window._strategy_route_pending is None
        assert window.stack.currentWidget() is window.strategy_experiment_page
        page = window.strategy_experiment_page.ensure_loaded()
        assert page.page_stack.currentWidget() is page.library_page
    finally:
        window.close()
        window.deleteLater()
        application.processEvents()
        QThreadPool.globalInstance().waitForDone(5000)
        application.processEvents()


def test_high_load_pool_is_bounded_and_watchdog_is_available(tmp_path: Path):
    application = QApplication.instance() or QApplication([])
    window = MainWindow(
        Database(tmp_path / "isolated.db"),
        ui_only=True,
        ui_config=UIConfigManager(tmp_path / "ui"),
        app_mode="DEV",
    )
    try:
        assert window._task_pool_limit <= 4
        snapshot = window.gui_watchdog_snapshot()
        assert set(snapshot) == {"count", "max_ms", "p95_ms", "over_250_ms"}
    finally:
        window.close()
        window.deleteLater()
        application.processEvents()
