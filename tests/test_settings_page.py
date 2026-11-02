from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
)

from app.database import Database
from app.ui.settings_page import SettingsPage, ToggleSwitch


def _page(tmp_path: Path) -> tuple[SettingsPage, Database]:
    database = Database(tmp_path / "data" / "settings.db")
    page = SettingsPage(database, SimpleNamespace())
    return page, database


def test_settings_matches_three_section_reference_without_scroll(tmp_path):
    app = QApplication.instance() or QApplication([])
    page, _database = _page(tmp_path)
    page.resize(1220, 820)
    page.show()
    app.processEvents()

    assert not page.findChildren(QTabWidget)
    assert not page.findChildren(QScrollArea)
    cards = [
        frame
        for frame in page.findChildren(QFrame)
        if frame.objectName() == "SettingsSection"
    ]
    assert len(cards) == 3
    assert set(page._settings_sections) == {"常规设置", "数据设置", "其他设置"}
    assert all(card.isVisible() for card in cards)
    assert max(card.geometry().bottom() for card in cards) < page.height()
    assert len(page.findChildren(ToggleSwitch)) == 3
    assert "打开界面设置 / 编辑界面" not in {
        button.text() for button in page.findChildren(QPushButton)
    }
    page.close()


def test_settings_defaults_use_real_database_directory(tmp_path):
    app = QApplication.instance() or QApplication([])
    page, database = _page(tmp_path)

    assert page.data_directory.text() == str(Path(database.path).resolve().parent)
    assert any(label.text() == "简体中文" for label in page.findChildren(QLabel))
    assert page.theme_buttons["system"].isChecked()
    assert page.auto_start.isChecked() is False
    assert page.auto_update_data.isChecked() is True
    assert page.scratch_enabled.isChecked() is True
    assert page.retention_days.value() == 180
    assert page.log_level.currentData() == "INFO"
    assert page.export_format.currentData() == "xlsx"
    page.close()
    app.processEvents()


def test_settings_preferences_survive_page_recreation(tmp_path):
    app = QApplication.instance() or QApplication([])
    page, database = _page(tmp_path)
    page.theme_buttons["dark"].setChecked(True)
    page.auto_start.setChecked(True)
    page.auto_update_data.setChecked(False)
    page.retention_days.setValue(360)
    page.log_level.setCurrentIndex(page.log_level.findData("DEBUG"))
    page.export_format.setCurrentIndex(page.export_format.findData("csv"))
    page.close()

    reopened = SettingsPage(database, SimpleNamespace())
    assert reopened.theme_buttons["dark"].isChecked()
    assert reopened.auto_start.isChecked() is True
    assert reopened.auto_update_data.isChecked() is False
    assert reopened.retention_days.value() == 360
    assert reopened.log_level.currentData() == "DEBUG"
    assert reopened.export_format.currentData() == "csv"
    reopened.close()
    app.processEvents()


def test_chosen_data_directory_is_persisted(tmp_path):
    app = QApplication.instance() or QApplication([])
    page, database = _page(tmp_path)
    target = tmp_path / "cache"
    target.mkdir()
    # A migration destination must be a sibling, never inside the active
    # data directory (which would recursively copy itself).
    with patch("app.constants.CONFIG_DIR", tmp_path / "config"), patch(
        "app.ui.settings_page.QFileDialog.getExistingDirectory",
        return_value=str(target),
    ):
        page._choose_data_directory()

    assert page.data_directory.text() == str(target.resolve())
    assert database.get_setting("data_storage_dir") == str(target.resolve())
    page.close()
    app.processEvents()
