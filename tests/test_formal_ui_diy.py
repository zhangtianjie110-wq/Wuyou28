"""Acceptance contract for the retired standalone interface editor.

The final desktop design uses one settings entry and fixed, aligned pages. The
old drag/resize editor was intentionally removed; these tests prevent its
buttons or top-level page from being reintroduced by compatibility code.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QPushButton

from app.database import Database
from app.ui.main_window import MainWindow
from app.ui.ui_diy import UIConfigManager


class UnifiedInterfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.environment = patch.dict(
            os.environ, {"WUYOU28_DEV_HOME": str(root / "dev-home")}
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.yu28 = patch("app.yu28_controller.YU28Controller.start")
        self.yu28.start()
        self.addCleanup(self.yu28.stop)
        self.window = MainWindow(
            Database(root / "isolated.db"),
            ui_only=True,
            ui_config=UIConfigManager(root / "ui"),
            app_mode="DEV",
        )
        self.addCleanup(self._close_window)
        self.window.show()
        self.app.processEvents()

    def _close_window(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_standalone_interface_editor_is_not_mounted(self):
        self.assertFalse(hasattr(self.window, "interface_settings_page"))
        self.assertNotIn("界面设置", self.window.page_indices)

    def test_settings_has_no_retired_editor_entry(self):
        labels = {
            button.text().strip()
            for button in self.window.settings_page.findChildren(QPushButton)
        }
        self.assertNotIn("打开界面设置 / 编辑界面", labels)
        self.assertNotIn("编辑界面", labels)

    def test_settings_remains_the_single_configuration_entry(self):
        self.window.show_page_by_name("设置")
        self.app.processEvents()
        self.assertIs(self.window.stack.currentWidget(), self.window.settings_page)

    def test_home_and_strategy_lab_remain_reachable(self):
        self.window.show_page_by_name("首页")
        self.assertIs(self.window.stack.currentWidget(), self.window.home_page)
        self.window.show_page_by_name("策略实验室")
        self.app.processEvents()
        self.assertIs(
            self.window.stack.currentWidget(), self.window.strategy_experiment_page
        )


if __name__ == "__main__":
    unittest.main()
