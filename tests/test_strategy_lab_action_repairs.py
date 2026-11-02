from __future__ import annotations

import csv
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage
from strategy_lab.models import StrategyCondition
from strategy_lab.rules import SIZE_PARITY, STRATEGY_HIT_RULE_VERSION
from strategy_lab.simulation_page import StrategyLabSimulationPage
from strategy_lab.storage import StrategyLabStorage


def _condition(condition_id: str) -> StrategyCondition:
    return StrategyCondition(
        condition_id,
        condition_id,
        {
            "condition_type": SIZE_PARITY,
            "rule_version": STRATEGY_HIT_RULE_VERSION,
            "prediction": "大",
            "min_value_min": 1 if condition_id == "OTHER" else 0,
        },
    )


def test_prediction_page_hides_previous_target_without_deleting_favorite(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    storage = StrategyLabStorage(tmp_path / "lab.db")
    storage.save_generated_conditions(
        [_condition("FAVORITE"), _condition("OTHER")],
        test_period="最近20期",
        status="PASS",
    )
    storage.set_favorite("FAVORITE", True)
    storage.save_prediction("FAVORITE", "101", ["大"])
    page = StrategyLabConditionLibraryPage(
        storage=storage,
        data_adapter=SimpleNamespace(history_source=None, lab_storage_path=storage.path),
        defer_initial_refresh=True,
    )
    try:
        task = page._load_task = None
        stored = storage.list_generated_conditions()
        page._stored_cache = [item for item in stored if item.get("favorite")]
        page._current_prediction_issue = "101"
        page._apply_filters()
        assert page.condition_table.rowCount() == 1
        assert page._selected_condition_id() == "FAVORITE"
        page._current_prediction_issue = "102"
        page._apply_filters()
        assert page.condition_table.rowCount() == 0
        assert next(
            item for item in storage.list_generated_conditions()
            if item["condition_id"] == "FAVORITE"
        )["favorite"]
    finally:
        page.cancel_pending_tasks()
        page.close()
        app.processEvents()


def test_simulation_view_and_csv_export_are_real_actions(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    page = StrategyLabSimulationPage(workflow=SimpleNamespace())
    output = tmp_path / "records.csv"
    try:
        page.condition_display_ids = {"RAW": "C001"}
        page._simulation_records = [
            {
                "created_at": "2026-10-23 12:34:00",
                "period": "最近20期",
                "condition_ids": ("RAW",),
                "samples": "20",
                "hits": "12",
                "errors": "8",
                "accuracy": "60.0%",
                "max_win": "3",
                "max_loss": "2",
            }
        ]
        page._render_records()
        page.record_table.cellWidget(0, 9).click()
        assert page.stat_cards["accuracy"].value_label.text() == "60.0%"
        assert "C001" in page.notice.text()
        with patch(
            "strategy_lab.simulation_page.QFileDialog.getSaveFileName",
            return_value=(str(output), "CSV 文件 (*.csv)"),
        ):
            page.export_button.click()
        with output.open("r", encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        assert rows[0][:3] == ["测试时间", "测试周期", "条件编号"]
        assert rows[1][2] == "C001"
        assert "已导出" in page.notice.text()
    finally:
        page.close()
        app.processEvents()


def test_storage_restores_all_conditions_for_history_rerun(tmp_path: Path):
    storage = StrategyLabStorage(tmp_path / "lab.db")
    from strategy_lab.engine import StrategyLabEngine

    records = [
        {"issue": str(index), "number": index % 28}
        for index in range(1, 45)
    ]
    result = StrategyLabEngine().scan(records, [_condition("RESTORE")])
    storage.save_experiment(result)
    restored = storage.list_experiment_conditions(result.experiment_id)
    assert [item.condition_id for item in restored] == ["RESTORE"]
    assert restored[0].params["prediction"] == "大"
