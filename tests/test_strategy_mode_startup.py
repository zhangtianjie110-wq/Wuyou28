"""Smoke coverage for the strategy-only startup mode."""

from __future__ import annotations

import os
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.database import Database
from app.ui.main_window import MainWindow
from strategy_lab.storage import StrategyLabStorage


class _HistorySource:
    def backtest_records(self):
        return [{"issue_no": str(index)} for index in range(5000)]


def test_strategy_mode_disables_realtime_start_and_keeps_strategy_lab(tmp_path):
    application = QApplication.instance() or QApplication([])
    database = Database(tmp_path / "le28.db")
    database.save_yu28_draw(
        {
            "nbr": "20260929001",
            "time": "2026-09-29 00:00:00",
            "number": "1+2+3=6",
            "combination": "小双",
            "countdown": "",
        }
    )
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")

    with (
        patch("app.ui.main_window.YU28Controller.start") as start,
        patch("strategy_lab.page.Vip100HistoryDataSource", return_value=_HistorySource()),
        patch("strategy_lab.page.StrategyLabStorage", return_value=storage),
    ):
        window = MainWindow(database, app_mode="STRATEGY")
        page = window.strategy_experiment_page.ensure_loaded()
        application.processEvents()

        assert window.strategy_mode is True
        assert start.call_count == 0
        assert window.startup_audit["LE28_WINDOW_SCAN"] == 0
        assert window.startup_audit["LE28_UIA_START"] == 0
        assert window.startup_audit["LE28_OCR_START"] == 0
        assert window.startup_audit["LE28_COLLECTOR_START"] == 0
        assert window.startup_audit["CAPTURE_SERVICE_START"] == 0
        assert window.startup_audit["VIP_REALTIME_CAPTURE_START"] == 0
        assert window.yu28_controller.latest["nbr"] == "20260929001"
        assert page.sample_label.text() == "可用样本 5000"

        window.close()
        window.deleteLater()
    application.processEvents()
