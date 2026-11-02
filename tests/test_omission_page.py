from __future__ import annotations

import os
from pathlib import Path
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.history_analytics.engine import HistoryAnalyticsEngine
from app.ui.history_analytics_widgets import HistoryObjectDetailDialog
from app.ui.hot_cold_page import HotColdPage
from app.ui.omission_page_v1 import OmissionPage


def draw(issue: int, number: int) -> dict:
    return {
        "issue": str(issue),
        "number": f"0+0+{number}={number}",
        "draw_time": f"2026-09-27 00:{issue % 60:02d}:00",
    }


class Source:
    def __init__(self, rows):
        self.rows = list(rows)

    def history(self, limit=500000):
        return self.rows[-limit:]

    def since(self, issue, limit=500000):
        return [row for row in self.rows if int(row["issue"]) > int(issue)][:limit]

    def latest(self):
        return self.rows[-1] if self.rows else None


class FakeGateway:
    def __init__(self, rows=None):
        rows = rows or [draw(100 + index, index % 28) for index in range(40)]
        self.draws = Source(rows)
        self.engine = HistoryAnalyticsEngine(self.draws)
        self.detail_calls = 0

    def history_omission(self, dimension, window=None):
        return self.engine.omission(dimension, window)

    def history_hot_cold(self, dimension, window=30):
        return self.engine.hot_cold(dimension, window)

    def history_object_detail(self, dimension, object_name):
        self.detail_calls += 1
        return self.engine.detail(dimension, object_name)


class HistoryAnalyticsPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_omission_page_renders_fixed_summary_and_history_matrices(self):
        gateway = FakeGateway()
        page = OmissionPage(gateway)
        try:
            self.assertEqual(6, page.matrix.rowCount())
            self.assertEqual(50, page.matrix.columnCount())
            self.assertEqual(40, page.history_table.rowCount())
            self.assertEqual(53, page.history_table.columnCount())
            self.assertEqual(40, page.sample_count)
            self.assertIsNone(
                page.matrix.item(0, 0).data(Qt.ItemDataRole.BackgroundRole)
            )
            page.period_buttons[500].click()
            self.assertEqual(500, page.selected_period)
            self.assertEqual(40, page.sample_count)
        finally:
            page.close()

    def test_missing_issue_is_not_fabricated_as_an_observation(self):
        page = OmissionPage(FakeGateway([draw(1, 0), draw(3, 1), draw(4, 2)]))
        try:
            self.assertEqual(3, page.sample_count)
            self.assertEqual(2, page.metrics["0"].current_omission)
            self.assertEqual(3, page.history_table.rowCount())
        finally:
            page.close()

    def test_large_history_uses_pages_without_reducing_full_sample(self):
        rows = [draw(1000 + index, index % 28) for index in range(1200)]
        page = OmissionPage(FakeGateway(rows))
        try:
            page.period_buttons[5000].click()
            self.assertEqual(1200, page.sample_count)
            self.assertEqual(500, page.history_table.rowCount())
            self.assertEqual("第 1 / 3 页 · 共 1200 期", page.history_page_label.text())
            self.assertFalse(page.history_previous.isEnabled())
            self.assertTrue(page.history_next.isEnabled())

            page.history_next.click()
            self.assertEqual(2, page.history_page)
            self.assertEqual(500, page.history_table.rowCount())
            page.history_next.click()
            self.assertEqual(3, page.history_page)
            self.assertEqual(200, page.history_table.rowCount())
            self.assertTrue(page.history_previous.isEnabled())
            self.assertFalse(page.history_next.isEnabled())
        finally:
            page.close()

    def test_hot_cold_page_filters_status_and_uses_actual_sample(self):
        values = [0, 15] * 35 + [15] * 30
        page = HotColdPage(FakeGateway([draw(1000 + index, value) for index, value in enumerate(values)]))
        try:
            page.dimension_box.setCurrentText("大小")
            self.assertEqual(2, page.table.rowCount())
            self.assertEqual("实际样本 30", page.sample_label.text())
            statuses = {
                page.table.item(row, 7).text() for row in range(page.table.rowCount())
            }
            self.assertEqual({"极冷", "极热"}, statuses)
            page.status_box.setCurrentText("极热")
            self.assertEqual(1, page.table.rowCount())
            self.assertEqual("大", page.table.item(0, 0).text())
            page.range_box.setCurrentText("1000")
            self.assertEqual(100, page.snapshot["actual_samples"])
        finally:
            page.close()

    def test_detail_dialog_loads_on_demand_and_refreshes_gateway(self):
        gateway = FakeGateway()
        before = gateway.detail_calls
        dialog = HistoryObjectDetailDialog(gateway, "NUMBER", "0")
        try:
            self.assertEqual(before + 1, gateway.detail_calls)
            self.assertEqual(10, dialog.hot_table.rowCount())
            self.assertEqual("0", dialog.object_label.text())
            dialog.refresh_button.click()
            self.assertEqual(before + 2, gateway.detail_calls)
            self.assertEqual("全部", dialog.hot_table.item(9, 0).text())
        finally:
            dialog.close()

    def test_ui_has_no_database_write_statements(self):
        root = Path(__file__).resolve().parents[1] / "app" / "ui"
        for name in ("omission_page.py", "hot_cold_page.py"):
            source = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("sqlite3", source)
            self.assertNotIn("INSERT ", source)
            self.assertNotIn("UPDATE ", source)
            self.assertIn("IntegrationGateway", source)
            self.assertNotIn("投注", source)
            self.assertNotIn("必出", source)
            self.assertNotIn("推荐", source)


if __name__ == "__main__":
    unittest.main()
