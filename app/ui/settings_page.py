from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, QRunnable, QThreadPool, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..constants import APP_MODE, APP_VERSION, DEV_MODE
from ..database import Database
from ..integration import IntegrationGateway
from ..update_manager import UpdateManager


class ToggleSwitch(QCheckBox):
    """Compact accessible switch matching the reference Windows UI."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SettingsSwitch")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(62, 34)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        track = QRectF(1, 5, self.width() - 2, 24)
        painter.setBrush(QColor("#1478F2" if self.isChecked() else "#CBD5E3"))
        painter.drawRoundedRect(track, 12, 12)
        knob_x = self.width() - 27 if self.isChecked() else 5
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawEllipse(QRectF(knob_x, 7, 20, 20))
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#8BBDF8"), 1))
            painter.drawRoundedRect(QRectF(0.5, 4.5, self.width() - 1, 25), 13, 13)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.click()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _UpdateSignals(QObject):
    finished = Signal(object)


class _UpdateCheckTask(QRunnable):
    def __init__(self, manager: UpdateManager):
        super().__init__()
        self.setAutoDelete(False)
        self.manager = manager
        self.signals = _UpdateSignals()

    def run(self) -> None:
        result = self.manager.check()
        try:
            self.signals.finished.emit(result)
        except RuntimeError:
            return


class _UpdateDownloadSignals(QObject):
    progress = Signal(int, int)
    finished = Signal(object)
    failed = Signal(object)


class _UpdateDownloadTask(QRunnable):
    def __init__(self, manager: UpdateManager, info):
        super().__init__()
        self.setAutoDelete(False)
        self.manager = manager
        self.info = info
        self.signals = _UpdateDownloadSignals()

    def run(self) -> None:
        try:
            staged = self.manager.download(
                self.info,
                progress=lambda downloaded, total: self.signals.progress.emit(
                    downloaded, total
                ),
            )
            self.signals.finished.emit(staged)
        except Exception as exc:
            self.signals.failed.emit(exc)


class SettingsPage(QWidget):
    settings_changed = Signal()
    interface_settings_requested = Signal()

    def __init__(
        self,
        database: Database,
        yu28_controller,
        parent=None,
        *,
        gateway: IntegrationGateway | None = None,
        backup_dir: str | Path | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("SettingsPage")
        self.database = database
        self.yu28_controller = yu28_controller
        self.gateway = gateway
        self.backup_dir = Path(backup_dir) if backup_dir is not None else None
        self._update_tasks: set[_UpdateCheckTask] = set()
        self._settings_sections: dict[str, QWidget] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(30, 22, 30, 24)
        root.setSpacing(20)

        title = QLabel("设置")
        title.setObjectName("SettingsPageTitle")
        title.setFixedHeight(46)
        root.addWidget(title)

        general_card, general = self._section("常规设置", 204)
        self._build_general_settings(general)
        root.addWidget(general_card)

        data_card, data = self._section("数据设置", 238)
        self._build_data_settings(data)
        root.addWidget(data_card)

        other_card, other = self._section("其他设置", 220)
        self._build_other_settings(other)
        root.addWidget(other_card)
        root.addStretch(1)

        self._load_preferences()
        self._connect_persistence()
        self.setStyleSheet(self._stylesheet())

    def _section(self, title: str, height: int) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("SettingsSection")
        card.setFixedHeight(height)
        outer = QVBoxLayout(card)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QFrame()
        header.setObjectName("SettingsSectionHeader")
        header.setFixedHeight(56)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(24, 0, 24, 0)
        caption = QLabel(title)
        caption.setObjectName("SettingsSectionTitle")
        header_layout.addWidget(caption)
        header_layout.addStretch(1)
        outer.addWidget(header)

        body = QWidget()
        body.setObjectName("SettingsSectionBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(26, 18, 26, 18)
        body_layout.setSpacing(14)
        outer.addWidget(body, 1)
        self._settings_sections[title] = card
        return card, body_layout

    @staticmethod
    def _divider() -> QFrame:
        divider = QFrame()
        divider.setObjectName("SettingsVerticalDivider")
        divider.setFixedWidth(1)
        return divider

    @staticmethod
    def _field_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("SettingsFieldLabel")
        return label

    @staticmethod
    def _hint(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("SettingsHint")
        label.setWordWrap(False)
        return label

    def _build_general_settings(self, body: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(22)

        language_column = QVBoxLayout()
        language_column.setSpacing(10)
        language_column.addWidget(self._field_label("语言"))
        language_value = QLabel("简体中文")
        language_value.setObjectName("SettingsFixedValue")
        language_value.setToolTip("当前版本固定使用简体中文")
        language_column.addWidget(language_value)
        language_column.addStretch(1)
        row.addLayout(language_column, 3)
        row.addWidget(self._divider())

        theme_column = QVBoxLayout()
        theme_column.setSpacing(12)
        theme_column.addWidget(self._field_label("主题"))
        themes = QHBoxLayout()
        themes.setSpacing(28)
        self.theme_group = QButtonGroup(self)
        self.theme_buttons: dict[str, QRadioButton] = {}
        for value, text in (
            ("system", "跟随系统"),
            ("light", "浅色"),
            ("dark", "深色"),
        ):
            button = QRadioButton(text)
            button.setObjectName("SettingsThemeRadio")
            self.theme_group.addButton(button)
            self.theme_buttons[value] = button
            themes.addWidget(button)
        themes.addStretch(1)
        theme_column.addLayout(themes)
        theme_column.addStretch(1)
        row.addLayout(theme_column, 4)
        row.addWidget(self._divider())

        startup_column = QVBoxLayout()
        startup_column.setSpacing(8)
        startup_column.addWidget(self._field_label("开机自启动"))
        startup_row = QHBoxLayout()
        startup_row.setSpacing(16)
        self.auto_start = ToggleSwitch()
        startup_row.addWidget(self.auto_start)
        startup_row.addWidget(self._hint("启动系统时自动运行无忧28"))
        startup_row.addStretch(1)
        startup_column.addLayout(startup_row)
        scratch_row = QHBoxLayout()
        scratch_row.setSpacing(16)
        self.scratch_enabled = ToggleSwitch()
        scratch_row.addWidget(self.scratch_enabled)
        scratch_row.addWidget(self._hint("开启后开奖区域使用刮刮乐查看"))
        scratch_row.addStretch(1)
        startup_column.addWidget(self._field_label("开奖刮刮乐"))
        startup_column.addLayout(scratch_row)
        startup_column.addStretch(1)
        row.addLayout(startup_column, 4)
        body.addLayout(row)

    def _build_data_settings(self, body: QVBoxLayout) -> None:
        path_row = QHBoxLayout()
        path_row.setSpacing(18)
        path_label = self._field_label("数据缓存目录")
        path_label.setFixedWidth(170)
        path_row.addWidget(path_label)
        self.data_directory = QLineEdit()
        self.data_directory.setObjectName("SettingsPath")
        self.data_directory.setReadOnly(True)
        path_row.addWidget(self.data_directory, 1)
        self.change_directory_button = QPushButton("更改目录")
        self.change_directory_button.setObjectName("SettingsOutlineButton")
        self.change_directory_button.setFixedWidth(138)
        path_row.addWidget(self.change_directory_button)
        body.addLayout(path_row)

        lower = QHBoxLayout()
        lower.setContentsMargins(0, 2, 0, 0)
        lower.setSpacing(24)

        auto_column = QVBoxLayout()
        auto_column.setSpacing(8)
        auto_column.addWidget(self._field_label("自动更新数据"))
        auto_row = QHBoxLayout()
        auto_row.setSpacing(16)
        self.auto_update_data = ToggleSwitch()
        auto_row.addWidget(self.auto_update_data)
        auto_row.addWidget(self._hint("启动时自动检查并更新最新数据"))
        auto_row.addStretch(1)
        auto_column.addLayout(auto_row)
        auto_column.addStretch(1)
        lower.addLayout(auto_column, 1)
        lower.addWidget(self._divider())

        retention_column = QVBoxLayout()
        retention_column.setSpacing(8)
        retention_column.addWidget(self._field_label("保留历史数据"))
        retention_row = QHBoxLayout()
        retention_row.setSpacing(12)
        self.retention_days = QSpinBox()
        self.retention_days.setObjectName("SettingsDays")
        self.retention_days.setRange(30, 3650)
        self.retention_days.setSingleStep(30)
        self.retention_days.setFixedWidth(112)
        retention_row.addWidget(self.retention_days)
        day = QLabel("天")
        day.setObjectName("SettingsUnit")
        retention_row.addWidget(day)
        retention_row.addWidget(self._hint("超过设定天数的历史数据将自动清理"))
        retention_row.addStretch(1)
        retention_column.addLayout(retention_row)
        retention_column.addStretch(1)
        lower.addLayout(retention_column, 1)
        body.addLayout(lower, 1)

    def _build_other_settings(self, body: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(22)

        log_column = QVBoxLayout()
        log_column.setSpacing(9)
        log_column.addWidget(self._field_label("日志级别"))
        self.log_level = QComboBox()
        self.log_level.setObjectName("SettingsWideCombo")
        self.log_level.addItem("普通", "INFO")
        self.log_level.addItem("详细", "DEBUG")
        self.log_level.addItem("仅警告", "WARNING")
        log_column.addWidget(self.log_level)
        log_column.addWidget(self._hint("控制系统日志的详细程度"))
        log_column.addStretch(1)
        row.addLayout(log_column, 1)
        row.addWidget(self._divider())

        export_column = QVBoxLayout()
        export_column.setSpacing(9)
        export_column.addWidget(self._field_label("导出文件格式"))
        self.export_format = QComboBox()
        self.export_format.setObjectName("SettingsWideCombo")
        self.export_format.addItem("Excel（.xlsx）", "xlsx")
        self.export_format.addItem("CSV（.csv）", "csv")
        export_column.addWidget(self.export_format)
        export_column.addWidget(self._hint("导出实验结果时的默认文件格式"))
        export_column.addStretch(1)
        row.addLayout(export_column, 1)
        row.addWidget(self._divider())

        update_column = QVBoxLayout()
        update_column.setSpacing(9)
        update_column.addWidget(self._field_label("检测新版本"))
        update_row = QHBoxLayout()
        update_row.setSpacing(16)
        self.update_button = QPushButton("立即检查")
        self.update_button.setObjectName("SettingsPrimaryButton")
        self.update_button.setFixedWidth(138)
        update_row.addWidget(self.update_button)
        self.current_version_label = self._hint(
            f"当前版本 v{APP_VERSION}" + (" · DEV 模式已禁用正式更新" if DEV_MODE else "")
        )
        update_row.addWidget(self.current_version_label)
        update_row.addWidget(self._hint("检查并下载安装最新版本"))
        update_row.addStretch(1)
        update_column.addLayout(update_row)
        update_column.addStretch(1)
        row.addLayout(update_column, 1)
        body.addLayout(row)

    def _load_preferences(self) -> None:
        theme = self.database.get_setting("theme", "system")
        self.theme_buttons.get(theme, self.theme_buttons["system"]).setChecked(True)
        self.auto_start.setChecked(self.database.get_setting("auto_start", "0") == "1")
        self.auto_update_data.setChecked(
            self.database.get_setting("auto_update_data", "1") == "1"
        )
        self.scratch_enabled.setChecked(
            self.database.get_setting("scratch_enabled", "1") == "1"
        )
        self.retention_days.setValue(
            self._setting_int("history_retention_days", 180, minimum=30, maximum=3650)
        )

        default_directory = str(Path(self.database.path).resolve().parent)
        directory = self.database.get_setting("data_storage_dir", default_directory)
        self.data_directory.setText(directory)
        self.data_directory.setToolTip(directory)

        log_level = self.database.get_setting("log_level", "INFO")
        index = self.log_level.findData(log_level)
        self.log_level.setCurrentIndex(index if index >= 0 else 0)
        export_format = self.database.get_setting("export_format", "xlsx")
        index = self.export_format.findData(export_format)
        self.export_format.setCurrentIndex(index if index >= 0 else 0)

    def _connect_persistence(self) -> None:
        self.theme_group.buttonToggled.connect(self._save_preferences)
        self.auto_start.toggled.connect(self._save_preferences)
        self.auto_update_data.toggled.connect(self._save_preferences)
        self.scratch_enabled.toggled.connect(self._save_preferences)
        self.retention_days.valueChanged.connect(self._save_preferences)
        self.log_level.currentIndexChanged.connect(self._save_preferences)
        self.export_format.currentIndexChanged.connect(self._save_preferences)
        self.change_directory_button.clicked.connect(self._choose_data_directory)
        self.update_button.clicked.connect(self._check_for_updates)

    def _save_preferences(self, *_args) -> None:
        selected_theme = next(
            (name for name, button in self.theme_buttons.items() if button.isChecked()),
            "system",
        )
        settings = {
            "theme": selected_theme,
            "auto_start": "1" if self.auto_start.isChecked() else "0",
            "auto_update_data": "1" if self.auto_update_data.isChecked() else "0",
            "scratch_enabled": "1" if self.scratch_enabled.isChecked() else "0",
            "history_retention_days": str(self.retention_days.value()),
            "data_storage_dir": self.data_directory.text().strip(),
            "log_level": self.log_level.currentData() or "INFO",
            "export_format": self.export_format.currentData() or "xlsx",
        }
        for key, value in settings.items():
            self.database.set_setting(key, value)
        self.settings_changed.emit()

    def _choose_data_directory(self) -> None:
        current = self.data_directory.text().strip() or str(Path(self.database.path).parent)
        selected = QFileDialog.getExistingDirectory(self, "选择数据缓存目录", current)
        if not selected:
            return
        normalized = str(Path(selected).resolve())
        from ..constants import CONFIG_DIR
        from ..data_location import request_migration
        try:
            request_migration(Path(self.database.path).parent, normalized, CONFIG_DIR)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "数据目录", str(exc))
            return
        self.data_directory.setText(normalized)
        self.data_directory.setToolTip(normalized)
        self._save_preferences()

    def _check_for_updates(self) -> None:
        if DEV_MODE or APP_MODE == "DEV":
            QMessageBox.information(
                self,
                "版本检查",
                f"当前版本：v{APP_VERSION}\n开发预览模式不会检查或安装正式更新。",
            )
            return
        if os.environ.get("WUYOU28_LAUNCHER_MANAGED") == "1":
            QMessageBox.information(
                self,
                "版本检查",
                "当前版本由无忧28启动器管理，请退出后重新打开软件以检查更新。",
            )
            return
        manager = UpdateManager(current_version=APP_VERSION)
        if not manager.manifest_url:
            QMessageBox.information(
                self,
                "版本检查",
                f"当前版本：v{APP_VERSION}\n当前环境未配置在线更新地址。",
            )
            return
        self.update_button.setEnabled(False)
        self.update_button.setText("检查中…")
        task = _UpdateCheckTask(manager)
        self._update_tasks.add(task)

        def finish(info) -> None:
            self._update_tasks.discard(task)
            self.update_button.setEnabled(True)
            self.update_button.setText("立即检查")
            if info is None:
                QMessageBox.information(
                    self, "版本检查", f"当前已是最新版本：v{APP_VERSION}"
                )
                return
            message = (
                f"当前版本：v{info.current_version}\n"
                f"最新版本：v{info.latest_version}\n"
                f"文件大小：{info.file_size or '未知'} bytes"
            )
            if info.build_date:
                message += f"\n发布日期：{info.build_date}"
            if info.release_notes:
                message += f"\n\n更新说明：\n{info.release_notes}"
            prompt = QMessageBox(self)
            prompt.setWindowTitle("发现新版本")
            prompt.setText(message + "\n\n是否立即更新？")
            update_button = prompt.addButton("是", QMessageBox.ButtonRole.AcceptRole)
            prompt.addButton("否", QMessageBox.ButtonRole.RejectRole)
            prompt.exec()
            if prompt.clickedButton() is not update_button:
                return

            progress = QProgressDialog("正在下载更新…", "", 0, 100, self)
            progress.setWindowTitle("正在更新")
            progress.setMinimumDuration(0)
            progress.setAutoClose(False)
            progress.setAutoReset(False)
            progress.setCancelButton(None)
            progress.setModal(True)
            progress.show()
            download_task = _UpdateDownloadTask(manager, info)
            self._update_tasks.add(download_task)

            def update_progress(downloaded: int, total: int) -> None:
                if total > 0:
                    percent = min(100, int(downloaded * 100 / total))
                    progress.setRange(0, 100)
                    progress.setValue(percent)
                    progress.setLabelText(
                        f"正在下载更新… {downloaded / 1024 / 1024:.1f} / "
                        f"{total / 1024 / 1024:.1f} MB"
                    )
                else:
                    progress.setRange(0, 0)
                    progress.setLabelText("正在下载更新…")

            def download_failed(exc: Exception) -> None:
                self._update_tasks.discard(download_task)
                progress.close()
                QMessageBox.critical(
                    self, "更新失败", f"更新未完成，当前版本保持不变。\n{exc}"
                )

            def download_finished(staged) -> None:
                self._update_tasks.discard(download_task)
                try:
                    manager.schedule_update(info, staged=staged)
                except Exception as exc:
                    progress.close()
                    QMessageBox.critical(
                        self, "更新失败", f"更新未完成，当前版本保持不变。\n{exc}"
                    )
                    return
                progress.setRange(0, 100)
                progress.setValue(100)
                progress.setLabelText("更新完成，正在重新启动…")
                def handoff_to_updater() -> None:
                    progress.close()
                    top_level = self.window()
                    if top_level is not None:
                        top_level.close()
                    QApplication.instance().quit()

                QTimer.singleShot(200, handoff_to_updater)

            download_task.signals.progress.connect(update_progress)
            download_task.signals.failed.connect(download_failed)
            download_task.signals.finished.connect(download_finished)
            QThreadPool.globalInstance().start(download_task)

        task.signals.finished.connect(finish)
        QThreadPool.globalInstance().start(task)

    def refresh(self) -> None:
        return None

    def _setting_int(self, key: str, default: int, *, minimum: int, maximum: int) -> int:
        try:
            value = int(self.database.get_setting(key, str(default)))
        except (TypeError, ValueError):
            value = default
        return max(minimum, min(maximum, value))

    @staticmethod
    def _stylesheet() -> str:
        return """
        QWidget#SettingsPage { background: #FFFFFF; }
        QLabel#SettingsPageTitle {
            background: #FFFFFF; color: #0D1F4B; font-size: 30px; font-weight: 700;
        }
        QFrame#SettingsSection {
            background: #FFFFFF; border: 1px solid #D8E4F1; border-radius: 9px;
        }
        QFrame#SettingsSectionHeader {
            background: #FFFFFF; border: 0;
            border-top-left-radius: 8px; border-top-right-radius: 8px;
        }
        QWidget#SettingsSectionBody { background: #FFFFFF; border: 0; }
        QLabel#SettingsSectionTitle {
            background: #FFFFFF; color: #10275A; font-size: 18px; font-weight: 700;
        }
        QLabel#SettingsFieldLabel {
            background: #FFFFFF; color: #132B61; font-size: 14px; font-weight: 600;
        }
        QLabel#SettingsFixedValue {
            background: #F7FAFE; color: #10275A; border: 1px solid #CFDCEB;
            border-radius: 6px; padding: 7px 12px; min-height: 31px; font-size: 14px;
        }
        QLabel#SettingsHint { background: #FFFFFF; color: #7183A4; font-size: 13px; }
        QLabel#SettingsUnit { background: #FFFFFF; color: #132B61; font-size: 14px; font-weight: 600; }
        QFrame#SettingsVerticalDivider { background: #DDE6F0; border: 0; }
        QComboBox#SettingsWideCombo, QLineEdit#SettingsPath, QSpinBox#SettingsDays {
            background: #FFFFFF; color: #10275A; border: 1px solid #CFDCEB;
            border-radius: 6px; padding: 7px 12px; min-height: 31px; font-size: 14px;
        }
        QComboBox#SettingsWideCombo { min-width: 245px; }
        QComboBox#SettingsWideCombo:hover, QLineEdit#SettingsPath:hover,
        QSpinBox#SettingsDays:hover { border-color: #9EBDE2; }
        QComboBox#SettingsWideCombo:focus, QLineEdit#SettingsPath:focus,
        QSpinBox#SettingsDays:focus { border-color: #1478F2; }
        QRadioButton#SettingsThemeRadio {
            background: transparent; color: #132B61;
            font-size: 14px; spacing: 9px; min-height: 34px;
        }
        QRadioButton#SettingsThemeRadio:checked {
            color: #1478F2; font-weight: 700;
        }
        QRadioButton#SettingsThemeRadio::indicator {
            width: 19px; height: 19px; border-radius: 10px;
            border: 2px solid #B8C8DE; background: #FFFFFF;
        }
        QRadioButton#SettingsThemeRadio::indicator:checked {
            border: 2px solid #1478F2; background: #1478F2;
        }
        QPushButton#SettingsOutlineButton, QPushButton#SettingsPrimaryButton {
            min-height: 34px; border-radius: 6px; padding: 5px 16px;
            font-size: 14px; font-weight: 500;
        }
        QPushButton#SettingsOutlineButton {
            background: #FFFFFF; color: #1478F2; border: 1px solid #1478F2;
        }
        QPushButton#SettingsOutlineButton:hover { background: #F1F7FF; }
        QPushButton#SettingsPrimaryButton {
            background: #1478F2; color: #FFFFFF; border: 1px solid #1478F2;
        }
        QPushButton#SettingsPrimaryButton:hover { background: #0769DB; }
        QPushButton#SettingsPrimaryButton:disabled {
            background: #AFCBEC; color: #F7FAFF; border-color: #AFCBEC;
        }
        """


# Public import retained for callers of the original settings module.
from .formal_ui_diy import InterfaceSettingsPage
