from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from strategy_lab.models import StrategyCondition
from strategy_lab.phase1_page import StrategyLabPhase1Page


def test_generation_completion_fills_selected_new_condition_count(tmp_path):
    application = QApplication.instance() or QApplication([])
    isolated_root = tmp_path / "generation-refresh"
    isolated_root.mkdir(parents=True, exist_ok=True)
    isolated_database = type("IsolatedDatabase", (), {"path": isolated_root / "history.db"})()
    page = StrategyLabPhase1Page(database=isolated_database)
    try:
        page.show()
        application.processEvents()
        page.generation_count.setCurrentText("10")
        page._start_real_generation()
        deadline = time.monotonic() + 20.0
        while page._generation_task is not None and time.monotonic() < deadline:
            application.processEvents()
            time.sleep(0.01)
        application.processEvents()

        assert page._generation_task is None, page.generator_notice.text()
        assert len(page._generated_conditions) == 10
        assert page.condition_table.rowCount() == 10
        assert sum(not page.condition_table.isRowHidden(row) for row in range(page.condition_table.rowCount())) == 10
        for row in range(page.condition_table.rowCount()):
            participation = page.condition_table.item(row, 3)
            hits = page.condition_table.item(row, 4)
            errors = page.condition_table.item(row, 5)
            if participation and hits and errors and participation.text().isdigit():
                assert int(participation.text()) == int(hits.text()) + int(errors.text())

        generated_ids = {condition.condition_id for condition in page._generated_conditions}
        page._apply_refresh_snapshot(
            {
                "available": True,
                "period_count": 5000,
                "latest_issue": "5000",
                "conditions": [{"id": "OLD-001", "prediction": "大", "status": "旧快照"}],
            }
        )
        visible_ids = {
            page.condition_table.item(row, 1).data(Qt.UserRole)
            for row in range(page.condition_table.rowCount())
            if page.condition_table.item(row, 1) is not None
        }
        assert generated_ids.intersection(visible_ids)
    finally:
        page.close()
        page.deleteLater()
        application.processEvents()


def test_cold_snapshot_starts_batch_statistics_for_selected_period():
    application = QApplication.instance() or QApplication([])
    isolated_root = Path("._strategy_lab_audit_tmp") / "cold-statistics"
    isolated_root.mkdir(parents=True, exist_ok=True)
    isolated_database = type("IsolatedDatabase", (), {"path": isolated_root / "history.db"})()
    page = StrategyLabPhase1Page(database=isolated_database)
    started = []
    page._start_period_statistics = lambda request_id, period: started.append((request_id, period))
    condition = StrategyCondition(
        "C-COLD", "冷启动条件", {"condition_type": "单双大小", "rule_version": 2}
    )
    try:
        page._generated_conditions = [condition]
        page._apply_refresh_snapshot(
            {
                "available": True,
                "period_count": 5000,
                "latest_issue": "5000",
                "conditions": [{"id": "C-COLD", "display_id": "C-COLD"}],
                "generated_conditions": [condition],
                "generated_statistics": {},
                "statistics_period": "最近100期",
            }
        )
        assert started == [(1, "最近100期")]
        assert page._generated_period == ""
        assert page.condition_table.item(0, 3).text() == "—"
    finally:
        page.close()
        page.deleteLater()
        application.processEvents()


def test_stale_statistics_remain_visible_while_current_statistics_are_requested():
    application = QApplication.instance() or QApplication([])
    root = Path('._strategy_lab_audit_tmp') / 'stale-statistics-visible'
    root.mkdir(parents=True, exist_ok=True)
    database = type('IsolatedDatabase', (), {'path': root / 'history.db'})()
    page = StrategyLabPhase1Page(database=database)
    started = []
    page._start_period_statistics = lambda *args: started.append(args)
    condition = StrategyCondition('C-CACHED', 'cached', {'condition_type': 'SINGLE_COMBINATION', 'rule_version': 2})
    try:
        page._apply_refresh_snapshot({
            'available': True, 'period_count': 5000, 'latest_issue': '5000',
            'conditions': [{'id': condition.condition_id, 'prediction_issue': '5001'}],
            'generated_conditions': [condition], 'statistics_period': '最近100期',
            'statistics_current': False,
            'generated_statistics': {condition.condition_id: {
                'participation_count': 20, 'hit_count': 12, 'miss_count': 8,
                'accuracy': 60.0, 'stale': True}},
        })
        assert page.condition_table.item(0, 3).text() == '20'
        assert page.condition_table.item(0, 4).text() == '12'
        assert page.condition_table.toolTip() == ''
        assert page.condition_table.item(0, 4).toolTip() == ''
        assert started == [(1, '最近100期')]
        assert '更新中' in page.period_hint.text()
    finally:
        page.close()
        page.deleteLater()
        application.processEvents()


def test_stale_generation_result_cannot_replace_latest_rows():
    application = QApplication.instance() or QApplication([])
    isolated_root = Path("._strategy_lab_audit_tmp") / "stale-generation"
    isolated_root.mkdir(parents=True, exist_ok=True)
    isolated_database = type("IsolatedDatabase", (), {"path": isolated_root / "history.db"})()
    page = StrategyLabPhase1Page(database=isolated_database)
    try:
        page._generation_id = 2
        current_ids = {
            page.condition_table.item(row, 1).text()
            for row in range(page.condition_table.rowCount())
            if page.condition_table.item(row, 1) is not None
        }
        page._on_generation_completed(
            {
                "generation_id": 1,
                "period": "最近20期",
                "conditions": [],
                "predictions": {},
                "statistics": {},
            }
        )
        visible_ids = {
            page.condition_table.item(row, 1).text()
            for row in range(page.condition_table.rowCount())
            if page.condition_table.item(row, 1) is not None
        }
        assert visible_ids == current_ids
    finally:
        page.close()
        page.deleteLater()
        application.processEvents()


def test_saved_condition_rows_advance_to_new_prediction_issue_on_refresh():
    application = QApplication.instance() or QApplication([])
    isolated_root = Path("._strategy_lab_audit_tmp") / "saved-condition-refresh"
    isolated_root.mkdir(parents=True, exist_ok=True)
    isolated_database = type("IsolatedDatabase", (), {"path": isolated_root / "history.db"})()
    page = StrategyLabPhase1Page(database=isolated_database)
    condition = StrategyCondition(
        "C1", "C1", {"condition_type": "单双大小", "rule_version": 2}
    )
    page._start_period_statistics = lambda *_args: None
    try:
        # Model the page after a previously completed generation. A later
        # draw must replace the persisted row with the newer target issue.
        page._generated_conditions = [condition]
        page._condition_rows = [
            {"id": "C1", "display_id": "C1", "prediction_issue": "3497907", "prediction": "大"}
        ]
        page._generated_statistics = {}
        page._generation_task = None
        page._refresh_condition_rows()
        page._apply_refresh_snapshot(
            {
                "available": True,
                "period_count": 5000,
                "latest_issue": "3497914",
                "conditions": [
                    {
                        "id": "C1",
                        "display_id": "C1",
                        "prediction_issue": "3497915",
                        "prediction": "小",
                        "status": "待开奖",
                    }
                ],
                "generated_conditions": [condition],
                "generated_statistics": {},
                "statistics_period": "最近100期",
            }
        )
        assert page.condition_table.item(0, 0).text() == "3497915"
    finally:
        page.close()
        page.deleteLater()
        application.processEvents()
