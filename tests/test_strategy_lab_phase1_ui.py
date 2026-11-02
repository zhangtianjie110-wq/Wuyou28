from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton

from strategy_lab.phase1_page import StrategyLabPhase1Page


class StrategyLabPhase1UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        isolated_root = Path("._strategy_lab_audit_tmp") / "phase1-ui"
        isolated_root.mkdir(parents=True, exist_ok=True)
        isolated_database = type("IsolatedDatabase", (), {"path": isolated_root / "history.db"})()
        self.page = StrategyLabPhase1Page(database=isolated_database)
        self.page.database = None
        self.page.show()
        self.application.processEvents()

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.application.processEvents()

    def test_phase1_modules_and_empty_condition_columns_render(self):
        self.assertEqual("自动生成条件", self.page.findChildren(QLabel, "StrategyLabSectionTitle")[0].text())
        self.assertEqual(0, self.page.condition_table.rowCount())
        self.assertEqual(8, self.page.condition_table.columnCount())
        self.assertEqual("预测期号", self.page.condition_table.horizontalHeaderItem(0).text())
        self.assertEqual("条件编号", self.page.condition_table.horizontalHeaderItem(1).text())
        self.assertEqual("状态", self.page.condition_table.horizontalHeaderItem(2).text())
        self.assertEqual("预测内容", self.page.condition_table.horizontalHeaderItem(7).text())
        headers = [
            self.page.condition_table.horizontalHeaderItem(index).text()
            for index in range(self.page.condition_table.columnCount())
        ]
        self.assertNotIn("生成时间", headers)
        self.assertNotIn("预测状态", headers)
        self.assertNotIn("条件状态", headers)
        self.assertEqual(
            ["最近20期", "最近50期", "最近100期", "最近1000期", "全部历史"],
            [self.page.period_selector.itemText(index) for index in range(self.page.period_selector.count())],
        )
        self.assertIsNone(self.page.findChild(QFrame, "StrategyLabFlowPanel"))
        self.assertFalse(hasattr(self.page, "save_button"))
        self.assertFalse(hasattr(self.page, "library_button"))
        self.assertEqual("查看详情", self.page.detail_button.text())
        self.assertFalse(self.page.detail_button.isEnabled())
        self.assertEqual(
            [],
            [
                button.text()
                for button in self.page.findChildren(QPushButton)
                if button.text() in {"保存条件", "条件库"}
            ],
        )
        self.assertEqual("重置", self.page.reset_button.text())

    def test_home_uses_one_selected_row_detail_entry(self):
        self.page.status_value.setText("已完成")
        self.page.reset_button.click()
        self.assertEqual("未开始", self.page.status_value.text())

        selected = []
        self.page._show_detail = selected.append
        self.page._condition_rows = [{
            "id": "LAB-DETAIL",
            "display_id": "C001",
            "name": "详情测试",
            "params": {},
            "prediction": "大",
            "prediction_state": "TRIGGERED",
            "status": "已完成",
        }]
        self.page._refresh_condition_rows()
        self.application.processEvents()

        self.assertEqual(0, self.page.condition_table.currentRow())
        self.assertTrue(self.page.detail_button.isEnabled())
        self.page.detail_button.click()
        self.assertEqual(["LAB-DETAIL"], selected)

    def test_period_selector_switches_current_period_without_backend_access(self):
        self.page.period_selector.setCurrentText("最近1000期")
        self.application.processEvents()
        self.assertEqual("当前周期：最近1000期", self.page.period_hint.text())
        self.assertEqual(0, self.page.condition_table.rowCount())

    def test_empty_database_does_not_start_an_implicit_run(self):
        self.page.generate_button.click()
        self.assertEqual(0, self.page.condition_table.rowCount())
        self.assertFalse(self.page.stop_button.isEnabled())
        self.assertIn("暂无条件", self.page.table_notice.text())

    def test_generation_failure_restores_idle_controls(self):
        self.page._generation_id = 7
        self.page._generation_task_id = 7
        self.page._generation_task = object()
        self.page.generate_button.setEnabled(False)
        self.page.stop_button.setEnabled(True)
        self.page.eta_value.setText("后台计算中")

        self.page._on_generation_failed(7, "FileNotFoundError: isolated history missing")

        self.assertIsNone(self.page._generation_task)
        self.assertIsNone(self.page._generation_task_id)
        self.assertTrue(self.page.generate_button.isEnabled())
        self.assertFalse(self.page.stop_button.isEnabled())
        self.assertEqual("已失败", self.page.eta_value.text())
        self.assertEqual("失败", self.page.status_value.text())
        self.assertIn("isolated history missing", self.page.generator_notice.text())


if __name__ == "__main__":
    unittest.main()
