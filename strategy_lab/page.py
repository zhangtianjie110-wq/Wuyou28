from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from PySide6.QtCore import QPoint, QEvent, QObject, QSize, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import (
    QComboBox,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStyle,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.database import Database
from app.ui.widgets import PageHeader, polish_table, secondary_button

from . import __version__
from .conditions import StrategyConditionGenerator
from .engine import StrategyLabEngine
from .filter import FilterDecision, StrategyFilterEngine
from .freeze import FrozenStrategy, StrategyFreezeService
from .models import CandidateResult, ExperimentResult
from .ranking import RankingEntry, StrategyRanking
from .search import SearchConfig, SearchResult, StrategySearchEngine
from .storage import StrategyLabStorage
from .tracker import StrategyTracker, TrackingResult
from .compare import ComparisonResult, StrategyComparator
from .v2 import ExperimentReportService, V2ExperimentRunner, ValidationConfig
from .v2.snapshot import SnapshotBuilder
from .v2.experiment_audit import ExperimentAuditStore
from .vip100_history import Vip100HistoryDataSource
from .table_cells import table_action_button


ACCENT_BLUE = "#1F5EFF"
ACCENT_RED = "#F23B3B"
ACCENT_GREEN = "#16B447"


class _DownwardComboBox(QComboBox):
    """Keep the compact lab selectors opening below their field."""

    def showPopup(self) -> None:
        super().showPopup()
        popup = self.view().window()
        QTimer.singleShot(
            0,
            lambda: popup.move(self.mapToGlobal(QPoint(0, self.height()))),
        )


def _tinted_standard_icon(widget: QWidget, icon: QStyle.StandardPixmap, color: str, size: int = 16) -> QIcon:
    pixmap = widget.style().standardIcon(icon).pixmap(QSize(size, size))
    painter = QPainter(pixmap)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(pixmap.rect(), QColor(color))
    painter.end()
    return QIcon(pixmap)


class _RateCell(QWidget):
    """Compact number + progress treatment for real percentage values."""

    def __init__(self, value: float | None, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 3, 8, 3)
        layout.setSpacing(7)
        text = QLabel("—" if value is None else f"{value:.2f}%")
        text.setMinimumWidth(54)
        text.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(text)
        progress = QProgressBar()
        progress.setObjectName("LabRateProgress")
        progress.setRange(0, 100)
        progress.setValue(0 if value is None else max(0, min(100, round(value))))
        progress.setTextVisible(False)
        progress.setFixedHeight(4)
        progress.setEnabled(value is not None)
        layout.addWidget(progress, 1)


class _StatusCell(QLabel):
    def __init__(self, value: str, parent=None):
        status = str(value or "—")
        super().__init__(f"● {status}", parent)
        self.setAlignment(Qt.AlignCenter)
        self.setObjectName("LabStatusText")
        normalized = status.upper()
        if normalized in {"COMPLETED", "PASS", "已完成", "已冻结"}:
            foreground = ACCENT_GREEN
        elif normalized in {"FAILED", "FAIL", "错误", "失败"}:
            foreground = ACCENT_RED
        else:
            foreground = ACCENT_BLUE
        self.setStyleSheet(f"background:transparent;color:{foreground};padding:3px 4px;")


class _CandidateDetailDialog(QDialog):
    """Read-only presentation of metrics already produced by the lab engine."""

    def __init__(self, title: str, detail_text: str, parent=None):
        super().__init__(parent)
        self.setObjectName("LabCandidateDetailDialog")
        self.setWindowTitle(title)
        self.resize(760, 660)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        heading = QLabel(title)
        heading.setObjectName("LabDetailTitle")
        layout.addWidget(heading)
        self.content = QPlainTextEdit()
        self.content.setObjectName("LabDetailContent")
        self.content.setReadOnly(True)
        self.content.setPlainText(detail_text)
        layout.addWidget(self.content, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class _LabMetricCard(QFrame):
    """Reference-style summary card with a restrained native line icon."""

    def __init__(self, title: str, subtitle: str, icon: QStyle.StandardPixmap, *, accent: str = "blue", parent=None):
        super().__init__(parent)
        self.setObjectName("LabMetricCard")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(12)

        icon_host = QFrame()
        icon_host.setObjectName("LabMetricIcon")
        icon_host.setProperty("accent", accent)
        icon_host.setFixedSize(38, 38)
        icon_layout = QVBoxLayout(icon_host)
        icon_layout.setContentsMargins(8, 8, 8, 8)
        icon_label = QLabel()
        icon_color = ACCENT_GREEN if accent == "green" else ACCENT_BLUE
        icon_label.setPixmap(_tinted_standard_icon(self, icon, icon_color, 20).pixmap(QSize(20, 20)))
        icon_label.setAlignment(Qt.AlignCenter)
        icon_layout.addWidget(icon_label)
        layout.addWidget(icon_host)

        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(1)
        title_label = QLabel(title)
        title_label.setObjectName("LabMetricTitle")
        self.value_label = QLabel("—")
        self.value_label.setObjectName("LabMetricValue")
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("LabMetricSubtitle")
        text_layout.addWidget(title_label)
        text_layout.addWidget(self.value_label)
        text_layout.addWidget(subtitle_label)
        layout.addLayout(text_layout, 1)

    def set_value(self, value: object) -> None:
        self.value_label.setText(str(value))


class _ScanWorker(QObject):
    completed = Signal(object)
    cancelled = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)

    def __init__(self, records: list[dict[str, Any]], source: str, limit: int = 100):
        super().__init__()
        self.records = records
        self.source = source
        self.limit = min(100, max(1, int(limit)))
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    @Slot()
    def run(self) -> None:
        try:
            conditions = StrategyConditionGenerator().generate(self.limit)
            result = StrategyLabEngine().scan(
                self.records,
                conditions,
                data_source=self.source,
                progress=self.progress.emit,
                should_cancel=self._cancel_event.is_set,
            )
            if self._cancel_event.is_set() and len(result.candidates) < len(conditions):
                self.cancelled.emit(result)
            else:
                self.completed.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class _SearchWorker(QObject):
    completed = Signal(object)
    cancelled = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)

    def __init__(
        self,
        records: list[dict[str, Any]],
        storage: StrategyLabStorage,
        config: SearchConfig,
    ):
        super().__init__()
        self.records = records
        self.storage = storage
        self.config = config
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    @Slot()
    def run(self) -> None:
        try:
            result = StrategySearchEngine(self.storage).search(
                self.records,
                config=self.config,
                progress=self.progress.emit,
                should_cancel=self._cancel_event.is_set,
            )
            if bool(result.result_summary.get("cancelled")):
                self.cancelled.emit(result)
            else:
                self.completed.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class _V2Worker(QObject):
    completed = Signal(object)
    cancelled = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)

    def __init__(
        self,
        records: list[dict[str, Any]],
        storage: StrategyLabStorage,
        config: SearchConfig,
        mode: str,
        metadata: dict[str, Any],
    ):
        super().__init__()
        self.records = records
        self.storage = storage
        self.config = config
        self.mode = mode
        self.metadata = metadata
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    @Slot()
    def run(self) -> None:
        runner = V2ExperimentRunner(
            storage=self.storage,
            audit_store=ExperimentAuditStore(self.storage.path),
            snapshot_builder=SnapshotBuilder(),
        )
        try:
            options = {
                "config": self.config,
                "snapshot_metadata": self.metadata,
                "progress": self.progress.emit,
                "should_cancel": self._cancel_event.is_set,
            }
            result = (
                runner.run_v21(
                    self.records,
                    validation_config=ValidationConfig(),
                    **options,
                )
                if self.mode == "v21"
                else runner.run(self.records, **options)
            )
            run_record = runner.audit.get_run(result.run_id) or {}
            if str(run_record.get("status") or "").upper() == "CANCELLED":
                self.cancelled.emit(result)
            else:
                self.completed.emit(result)
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class StrategyExperimentPage(QWidget):
    """Strategy Lab v2.1 page backed by the isolated lab package."""

    data_changed = Signal()

    def __init__(
        self,
        database: Database,
        parent=None,
        *,
        storage: StrategyLabStorage | None = None,
        history_source: Vip100HistoryDataSource | None = None,
    ):
        super().__init__(parent)
        self.database = database
        self.history_source = history_source or Vip100HistoryDataSource()
        self.storage = storage or StrategyLabStorage()
        self.audit_store = ExperimentAuditStore(self.storage.path)
        self.report_service = ExperimentReportService(audit_store=self.audit_store)
        self.experiment: ExperimentResult | None = None
        self.filter_engine = StrategyFilterEngine()
        self.ranking_engine = StrategyRanking(filter_config=self.filter_engine.config)
        self.filter_decisions: tuple[FilterDecision, ...] = ()
        self.ranking_entries: tuple[RankingEntry, ...] = ()
        self.search_result: SearchResult | None = None
        self.freeze_service = StrategyFreezeService(self.storage)
        self.tracker = StrategyTracker(self.storage)
        self.comparator = StrategyComparator(self.storage)
        self.frozen_strategies: tuple[FrozenStrategy, ...] = ()
        self.tracking_results: tuple[TrackingResult, ...] = ()
        self.comparison_result: ComparisonResult | None = None
        self.v21_result = None
        self._thread: QThread | None = None
        self._worker: QObject | None = None
        self._detail_dialog: _CandidateDetailDialog | None = None
        self._run_started_at: float | None = None
        self._run_total = 0
        self._run_current = 0
        self._active_task_id = ""
        self._active_mode = ""
        self._active_gui_run_id = ""
        self._active_gui_started_at = ""
        self._active_data_range = "全部"
        self._active_sample_count = 0
        self._result_run_id = ""
        self._result_data_range = "全部"
        self._result_sample_count = 0
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 20, 28, 22)
        root.setSpacing(18)
        self.page_header = PageHeader("策略实验室", "自动化测试策略，快速筛选优质策略")
        root.addWidget(self.page_header)

        controls = QFrame()
        controls.setObjectName("LabWorkflowPanel")
        controls.setMinimumHeight(108)
        controls_layout = QHBoxLayout(controls)
        controls_layout.setContentsMargins(18, 18, 18, 18)
        controls_layout.setSpacing(8)
        source_label = QLabel("数据源")
        source_label.setObjectName("LabFieldLabel")
        controls_layout.addWidget(source_label)
        self.source = QComboBox()
        self.source.setObjectName("LabFixedSource")
        self.source.addItem("无忧计划", "VIP")
        self.source.setFixedWidth(110)
        self.source.setFixedHeight(46)
        self.source.setEnabled(False)
        self.source.setFocusPolicy(Qt.NoFocus)
        controls_layout.addWidget(self.source)
        sample_title = QLabel("样本数量")
        sample_title.setObjectName("LabFieldLabel")
        controls_layout.addWidget(sample_title)
        self.sample_value = QLabel("0")
        self.sample_value.setObjectName("LabReadOnlyValue")
        self.sample_value.setFixedWidth(86)
        self.sample_value.setFixedHeight(46)
        self.sample_value.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        controls_layout.addWidget(self.sample_value)
        self.sample_label = QLabel("可用样本 0")
        self.sample_label.setVisible(False)
        search_label = QLabel("策略数量")
        search_label.setObjectName("LabFieldLabel")
        controls_layout.addWidget(search_label)
        self.search_limit = _DownwardComboBox()
        for value in (50, 100, 200):
            self.search_limit.addItem(str(value), value)
        self.search_limit.setCurrentText("100")
        self.search_limit.setFixedWidth(80)
        self.search_limit.setFixedHeight(46)
        controls_layout.addWidget(self.search_limit)
        mode_label = QLabel("实验类型")
        mode_label.setObjectName("LabFieldLabel")
        controls_layout.addWidget(mode_label)
        self.experiment_mode = _DownwardComboBox()
        self.experiment_mode.addItem("基础回测 v1", "v1")
        self.experiment_mode.addItem("可复现实验 v2", "v2")
        self.experiment_mode.addItem("稳健型实验 v2.1", "v21")
        self.experiment_mode.setCurrentIndex(2)
        self.experiment_mode.setMinimumWidth(150)
        self.experiment_mode.setFixedHeight(46)
        self.experiment_mode.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        controls_layout.addWidget(self.experiment_mode, 1)
        range_label = QLabel("数据范围")
        range_label.setObjectName("LabFieldLabel")
        controls_layout.addWidget(range_label)
        self.data_range = _DownwardComboBox()
        self.data_range.setObjectName("LabDataRange")
        self.data_range.addItem("全部", None)
        self.data_range.addItem("最近500", 500)
        self.data_range.addItem("最近1000", 1000)
        self.data_range.addItem("最近5000", 5000)
        self.data_range.setFixedWidth(116)
        self.data_range.setFixedHeight(46)
        controls_layout.addWidget(self.data_range)
        self.start_button = QPushButton("开始扫描")
        self.start_button.setObjectName("LabPrimaryAction")
        self.start_button.setIcon(_tinted_standard_icon(self, QStyle.SP_MediaPlay, "#FFFFFF", 18))
        self.start_button.setIconSize(QSize(18, 18))
        self.start_button.setFixedWidth(128)
        self.start_button.setProperty("running", False)
        self.start_button.clicked.connect(self._toggle_scan)
        controls_layout.addWidget(self.start_button)
        root.addWidget(controls)

        run_panel = QFrame()
        run_panel.setObjectName("LabRunPanel")
        run_panel.setMinimumHeight(158)
        run_layout = QHBoxLayout(run_panel)
        run_layout.setContentsMargins(20, 22, 20, 22)
        run_layout.setSpacing(16)
        run_icon_host = QFrame()
        run_icon_host.setObjectName("LabRunIconHost")
        run_icon_host.setFixedSize(84, 84)
        run_icon_layout = QVBoxLayout(run_icon_host)
        run_icon_layout.setContentsMargins(20, 20, 20, 20)
        run_icon = QLabel()
        run_icon.setAlignment(Qt.AlignCenter)
        run_icon.setPixmap(
            _tinted_standard_icon(self, QStyle.SP_FileDialogContentsView, ACCENT_BLUE, 38).pixmap(38, 38)
        )
        run_icon_layout.addWidget(run_icon)
        run_layout.addWidget(run_icon_host)

        run_detail = QVBoxLayout()
        run_detail.setSpacing(5)
        self.run_status_title = QLabel("实验准备就绪")
        self.run_status_title.setObjectName("LabRunTitle")
        run_detail.addWidget(self.run_status_title)
        self.notice = QLabel("实验任务：—")
        self.notice.setObjectName("LabRunTask")
        run_detail.addWidget(self.notice)
        progress_row = QHBoxLayout()
        progress_row.setSpacing(14)
        self.run_progress = QProgressBar()
        self.run_progress.setObjectName("LabRunProgress")
        self.run_progress.setRange(0, 100)
        self.run_progress.setValue(0)
        self.run_progress.setTextVisible(False)
        self.run_progress.setFixedHeight(14)
        progress_row.addWidget(self.run_progress, 1)
        self.run_progress_value = QLabel("0%")
        self.run_progress_value.setObjectName("LabRunPercent")
        self.run_progress_value.setFixedWidth(48)
        progress_row.addWidget(self.run_progress_value)
        run_detail.addLayout(progress_row)
        run_layout.addLayout(run_detail, 1)

        self.run_tested_value = self._add_run_metric(run_layout, "已测试策略")
        self.run_elapsed_value = self._add_run_metric(run_layout, "当前用时")
        self.run_remaining_value = self._add_run_metric(run_layout, "预计剩余")
        self.run_tested_value.setText("0 / 100")
        self.run_elapsed_value.setText("00:00:00")
        self.run_remaining_value.setText("—")
        root.addWidget(run_panel)

        # Keep the complete legacy experiment toolset alive for its existing API and
        # tests, while the main surface follows the confirmed compact reference.
        advanced_host = QWidget(self)
        advanced_host.setVisible(False)
        advanced_layout = QVBoxLayout(advanced_host)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        advanced_layout.addWidget(self.sample_label)

        self.custom_start = QLineEdit()
        self.custom_start.setPlaceholderText("起始期号")
        self.custom_start.setMaximumWidth(110)
        self.custom_end = QLineEdit()
        self.custom_end.setPlaceholderText("结束期号")
        self.custom_end.setMaximumWidth(110)
        self.custom_start.setVisible(False)
        self.custom_end.setVisible(False)
        advanced_layout.addWidget(self.custom_start)
        advanced_layout.addWidget(self.custom_end)
        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        self.search_button = QPushButton("开始搜索")
        self.search_button.setObjectName("LabAccentAction")
        self.search_button.setIcon(_tinted_standard_icon(self, QStyle.SP_FileDialogContentsView, ACCENT_BLUE))
        self.search_button.clicked.connect(self.start_search)
        action_row.addWidget(self.search_button)
        self.v21_button = QPushButton("开始实验")
        self.v21_button.setObjectName("LabAccentAction")
        self.v21_button.setIcon(_tinted_standard_icon(self, QStyle.SP_ArrowForward, ACCENT_BLUE))
        self.v21_button.clicked.connect(self.run_v21)
        action_row.addWidget(self.v21_button)
        self.filter_button = QPushButton("自动筛选")
        secondary_button(self.filter_button)
        self.filter_button.setObjectName("LabSecondaryAction")
        self.filter_button.setIcon(_tinted_standard_icon(self, QStyle.SP_FileDialogListView, "#607089"))
        self.filter_button.clicked.connect(self.apply_filter)
        action_row.addWidget(self.filter_button)
        self.detail_button = QPushButton("查看详情")
        secondary_button(self.detail_button)
        self.detail_button.setObjectName("LabSecondaryAction")
        self.detail_button.setIcon(_tinted_standard_icon(self, QStyle.SP_FileDialogInfoView, "#607089"))
        self.detail_button.clicked.connect(self.show_details)
        action_row.addWidget(self.detail_button)
        self.save_button = QPushButton("保存策略")
        secondary_button(self.save_button)
        self.save_button.setObjectName("LabSecondaryAction")
        self.save_button.setIcon(_tinted_standard_icon(self, QStyle.SP_DialogSaveButton, "#607089"))
        self.save_button.clicked.connect(self.save_strategy)
        action_row.addWidget(self.save_button)
        self.freeze_button = QPushButton("冻结策略")
        secondary_button(self.freeze_button)
        self.freeze_button.setObjectName("LabSecondaryAction")
        self.freeze_button.setIcon(_tinted_standard_icon(self, QStyle.SP_DriveHDIcon, "#607089"))
        self.freeze_button.clicked.connect(self.freeze_strategy)
        action_row.addWidget(self.freeze_button)
        self.track_button = QPushButton("查看变化")
        secondary_button(self.track_button)
        self.track_button.setObjectName("LabSecondaryAction")
        self.track_button.setIcon(_tinted_standard_icon(self, QStyle.SP_ArrowUp, "#607089"))
        self.track_button.clicked.connect(self.track_strategies)
        action_row.addWidget(self.track_button)
        self.compare_button = QPushButton("比较策略")
        secondary_button(self.compare_button)
        self.compare_button.setObjectName("LabSecondaryAction")
        self.compare_button.setIcon(_tinted_standard_icon(self, QStyle.SP_FileDialogDetailedView, "#607089"))
        self.compare_button.clicked.connect(self.compare_strategies)
        action_row.addWidget(self.compare_button)
        self.export_button = QPushButton("导出报告")
        secondary_button(self.export_button)
        self.export_button.setObjectName("LabSecondaryAction")
        self.export_button.setIcon(_tinted_standard_icon(self, QStyle.SP_DialogOpenButton, "#607089"))
        self.export_button.clicked.connect(self.export_report)
        action_row.addWidget(self.export_button)
        action_row.addStretch()
        advanced_layout.addLayout(action_row)
        self.validation_plan = QLabel("v2.1 固定验证：训练 70% / 验证 20% / 最终测试 10%")
        self.validation_plan.setObjectName("Muted")
        self.validation_plan.setVisible(False)
        self.experiment_mode.setToolTip(self.validation_plan.text())
        advanced_layout.addWidget(self.validation_plan)
        self.v21_snapshot_label = QLabel("实验快照：— | 数据 SHA256：— | 算法版本：— | 引擎版本：—")
        self.v21_snapshot_label.setObjectName("Muted")
        self.v21_snapshot_label.setWordWrap(True)
        self.v21_snapshot_label.setVisible(False)
        advanced_layout.addWidget(self.v21_snapshot_label)

        history_panel = QFrame()
        history_panel.setObjectName("LabHistoryPanel")
        history_row = QHBoxLayout(history_panel)
        history_row.setContentsMargins(14, 9, 14, 9)
        history_row.setSpacing(10)
        history_title = QLabel("实验历史")
        history_title.setObjectName("LabHistoryTitle")
        history_row.addWidget(history_title)
        self.experiment_history = QComboBox()
        self.experiment_history.setMinimumWidth(360)
        history_row.addWidget(self.experiment_history, 1)
        self.experiment_history_empty = QLabel("暂无实验记录")
        self.experiment_history_empty.setObjectName("Muted")
        self.experiment_history_empty.setVisible(False)
        history_row.addWidget(self.experiment_history_empty)
        self.reproduce_button = QPushButton("重新运行/验证复现")
        secondary_button(self.reproduce_button)
        self.reproduce_button.setObjectName("LabSecondaryAction")
        self.reproduce_button.setIcon(_tinted_standard_icon(self, QStyle.SP_BrowserReload, "#607089"))
        self.reproduce_button.clicked.connect(self.reproduce_selected)
        history_row.addWidget(self.reproduce_button)
        self.experiment_detail_button = QPushButton("实验详情")
        secondary_button(self.experiment_detail_button)
        self.experiment_detail_button.setObjectName("LabSecondaryAction")
        self.experiment_detail_button.setIcon(_tinted_standard_icon(self, QStyle.SP_FileDialogInfoView, "#607089"))
        self.experiment_detail_button.clicked.connect(self.show_experiment_details)
        history_row.addWidget(self.experiment_detail_button)
        self.csv_export_button = QPushButton("导出 CSV")
        secondary_button(self.csv_export_button)
        self.csv_export_button.setObjectName("LabSecondaryAction")
        self.csv_export_button.setIcon(_tinted_standard_icon(self, QStyle.SP_FileIcon, "#607089"))
        self.csv_export_button.clicked.connect(self.export_experiment_csv)
        history_row.addWidget(self.csv_export_button)
        self.xlsx_export_button = QPushButton("导出 Excel")
        secondary_button(self.xlsx_export_button)
        self.xlsx_export_button.setObjectName("LabSecondaryAction")
        self.xlsx_export_button.setIcon(_tinted_standard_icon(self, QStyle.SP_FileDialogDetailedView, "#607089"))
        self.xlsx_export_button.clicked.connect(self.export_experiment_xlsx)
        history_row.addWidget(self.xlsx_export_button)
        self.compare_experiments_button = QPushButton("对比实验")
        secondary_button(self.compare_experiments_button)
        self.compare_experiments_button.setObjectName("LabSecondaryAction")
        self.compare_experiments_button.setIcon(_tinted_standard_icon(self, QStyle.SP_BrowserReload, "#607089"))
        self.compare_experiments_button.clicked.connect(self.compare_experiments)
        history_row.addWidget(self.compare_experiments_button)
        advanced_layout.addWidget(history_panel)

        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(10)
        self.metric_cards = {
            "count": _LabMetricCard("策略总数", "本次实验生成的候选策略", QStyle.SP_FileDialogContentsView),
            "train": _LabMetricCard("平均训练命中率", "训练集客观统计", QStyle.SP_DialogApplyButton, accent="green"),
            "validation": _LabMetricCard("平均验证命中率", "验证集独立检验", QStyle.SP_FileDialogDetailedView),
            "best": _LabMetricCard("最优策略验证命中率", "当前实验最高验证值", QStyle.SP_ArrowUp),
        }
        for card in self.metric_cards.values():
            card.setFixedHeight(96)
            metrics_row.addWidget(card, 1)
        advanced_layout.addLayout(metrics_row)

        self.result_tabs = QTabWidget()
        self.result_tabs.setObjectName("StrategyLabTabs")
        self.result_search = QLineEdit()
        self.result_search.setObjectName("LabResultSearch")
        self.result_search.setPlaceholderText("搜索策略名称或关键词…")
        self.result_search.setClearButtonEnabled(True)
        self.result_search.setFixedWidth(210)
        advanced_layout.addWidget(self.result_search)
        self.results = QTableWidget(0, 7)
        self.results.setObjectName("StrategyLabResults")
        self.results.setHorizontalHeaderLabels(
            ("策略名称", "触发次数", "训练命中率", "验证命中率", "最近表现", "状态", "详情")
        )
        self.results.setEditTriggers(QTableWidget.NoEditTriggers)
        self.results.setSelectionBehavior(QTableWidget.SelectRows)
        self.results.setSelectionMode(QTableWidget.SingleSelection)
        self.results.verticalHeader().setVisible(False)
        self.results.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.results.horizontalHeader().setStretchLastSection(False)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        polish_table(self.results, 360)
        self.results.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.results.setMinimumHeight(250)
        self.results.setMaximumHeight(16777215)
        self.results.verticalHeader().setDefaultSectionSize(58)
        self.results.viewport().installEventFilter(self)

        self.filter_table = QTableWidget(0, 4)
        self.filter_table.setHorizontalHeaderLabels(
            ("策略", "筛选结果", "淘汰原因", "滚动验证通过率")
        )
        self._prepare_table(self.filter_table)

        self.ranking_table = QTableWidget(0, 8)
        self.ranking_table.setHorizontalHeaderLabels(
            (
                "策略",
                "条件参数",
                "触发次数",
                "训练/验证",
                "最近30/50/100",
                "最大连中/连错",
                "平均间隔",
                "状态",
            )
        )
        self._prepare_table(self.ranking_table)

        self.search_table = QTableWidget(0, 5)
        self.search_table.setHorizontalHeaderLabels(
            ("搜索编号", "参数组合", "缓存命中", "实际计算", "运行时间")
        )
        self._prepare_table(self.search_table)

        self.freeze_table = QTableWidget(0, 4)
        self.freeze_table.setHorizontalHeaderLabels(
            ("策略名称", "版本", "状态", "创建时间")
        )
        self._prepare_table(self.freeze_table)
        self.freeze_table.setSelectionMode(QTableWidget.ExtendedSelection)

        self.tracking_table = QTableWidget(0, 5)
        self.tracking_table.setHorizontalHeaderLabels(
            ("策略", "新增样本", "最近表现", "当前状态", "异常")
        )
        self._prepare_table(self.tracking_table)

        self.compare_table = QTableWidget(0, 7)
        self.compare_table.setHorizontalHeaderLabels(
            (
                "策略/版本",
                "条件参数",
                "样本数",
                "训练/验证",
                "最近30/50/100",
                "最大连中/连错",
                "平均间隔",
            )
        )
        self._prepare_table(self.compare_table)

        self.v21_table = QTableWidget(0, 4)
        self.v21_table.setHorizontalHeaderLabels(
            ("策略名称", "验证命中率", "最终测试命中率", "状态")
        )
        self._prepare_table(self.v21_table)
        self.v21_table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.v21_table.horizontalHeader().setStretchLastSection(False)
        self.v21_table.viewport().installEventFilter(self)

        self.result_tabs.addTab(self.results, "扫描结果")
        self.result_tabs.addTab(self.filter_table, "筛选结果")
        self.result_tabs.addTab(self.ranking_table, "排行榜")
        self.result_tabs.addTab(self.search_table, "自动搜索")
        self.result_tabs.addTab(self.freeze_table, "冻结策略")
        self.result_tabs.addTab(self.tracking_table, "策略跟踪")
        self.result_tabs.addTab(self.compare_table, "策略对比")
        self.result_tabs.addTab(self.v21_table, "稳定性 v2.1")
        self.result_tabs.tabBar().hide()
        root.addWidget(self.result_tabs, 1)
        self.results.itemSelectionChanged.connect(self._update_actions)
        self.filter_table.itemSelectionChanged.connect(self._update_actions)
        self.ranking_table.itemSelectionChanged.connect(self._update_actions)
        self.freeze_table.itemSelectionChanged.connect(self._update_actions)
        self.result_tabs.currentChanged.connect(self._update_actions)
        self.result_tabs.currentChanged.connect(self._filter_visible_results)
        self.result_search.textChanged.connect(self._filter_visible_results)
        self.data_range.currentIndexChanged.connect(self._data_range_changed)
        self._update_range_inputs()
        self._update_actions()
        self._show_results_empty_state()
        self._run_timer = QTimer(self)
        self._run_timer.setInterval(1000)
        self._run_timer.timeout.connect(self._refresh_run_clock)
        QTimer.singleShot(0, self._sync_primary_table_columns)
        self.setStyleSheet(
            "QFrame#LabWorkflowPanel,QFrame#LabRunPanel,QFrame#LabHistoryPanel,QFrame#LabMetricCard{"
            "background:#FFFFFF;border:1px solid #DEE6F0;border-radius:8px;}"
            "QLabel#PageHeaderTitle{background:#FFFFFF;font-size:26px;font-weight:700;color:#0B1933;}"
            "QLabel#PageHeaderSubtitle{background:#FFFFFF;font-size:13px;color:#71829B;}"
            "QLabel#LabFieldLabel{background:transparent;color:#526176;font-size:13px;font-weight:500;}"
            "QFrame#LabWorkflowPanel QComboBox{border:1px solid #D5DEEA;border-radius:5px;"
            "padding:8px 12px;min-height:28px;background:#FFFFFF;color:#172033;}"
            "QFrame#LabWorkflowPanel QComboBox:disabled{background:#F8FAFC;color:#263B59;"
            "border-color:#D5DEEA;opacity:1;}"
            "QComboBox#LabFixedSource{background:#FFFFFF;color:#263B59;border:1px solid #D5DEEA;"
            "border-radius:5px;padding:8px 12px;min-height:28px;}"
            "QComboBox#LabFixedSource::drop-down{width:0;border:0;}"
            "QComboBox#LabFixedSource::down-arrow{image:none;width:0;height:0;}"
            "QFrame#LabWorkflowPanel QComboBox#LabFixedSource:disabled{background:#FFFFFF;color:#263B59;"
            "border-color:#D5DEEA;}"
            "QLabel#LabReadOnlyValue{background:#FFFFFF;color:#172033;border:1px solid #D9E1EC;"
            "border-radius:5px;padding:8px 12px;min-height:28px;}"
            "QLabel#LabHistoryTitle{color:#263B59;font-size:13px;font-weight:600;}"
            "QPushButton#LabPrimaryAction{background:#1F5EFF;color:#FFFFFF;border:1px solid #1F5EFF;"
            "border-radius:6px;padding:10px 18px;min-height:30px;font-size:14px;font-weight:500;}"
            "QPushButton#LabPrimaryAction:hover{background:#174ED8;border-color:#174ED8;}"
            "QPushButton#LabPrimaryAction[running='true']{background:#E34850;border-color:#E34850;}"
            "QPushButton#LabPrimaryAction[running='true']:hover{background:#CE3039;border-color:#CE3039;}"
            "QFrame#LabRunIconHost{background:#EAF1FF;border:0;border-radius:9px;}"
            "QLabel#LabRunTitle{background:transparent;color:#172033;font-size:16px;font-weight:650;}"
            "QLabel#LabRunTask{background:transparent;color:#71829B;font-size:12px;}"
            "QLabel#LabRunPercent{background:transparent;color:#1F5EFF;font-size:14px;font-weight:600;}"
            "QProgressBar#LabRunProgress{background:#EDF1F6;border:0;border-radius:7px;}"
            "QProgressBar#LabRunProgress::chunk{background:#2F72F5;border:0;border-radius:7px;}"
            "QFrame#LabRunMetric{background:transparent;border:0;border-left:1px solid #E2E8F0;}"
            "QLabel#LabRunMetricTitle{background:transparent;color:#71829B;font-size:12px;}"
            "QLabel#LabRunMetricValue{background:transparent;color:#172033;font-size:18px;font-weight:500;}"
            "QPushButton#LabAccentAction{background:#FFFFFF;color:#1F5EFF;border:1px solid #AFC7FF;"
            "border-radius:6px;padding:7px 13px;min-height:28px;font-weight:500;}"
            "QPushButton#LabAccentAction:hover{background:#EEF4FF;border-color:#1F5EFF;}"
            "QPushButton#LabSecondaryAction{background:#F8FAFC;color:#526176;border:1px solid #E2E8F0;"
            "border-radius:6px;padding:7px 11px;min-height:28px;font-weight:500;}"
            "QPushButton#LabSecondaryAction:hover{background:#F1F5F9;color:#263B59;border-color:#CBD5E1;}"
            "QPushButton#LabSecondaryAction:disabled{background:#F8FAFC;color:#A8B1BF;border-color:#EDF1F5;}"
            "QFrame#LabMetricIcon{background:#EAF3FF;border:0;border-radius:19px;}"
            "QFrame#LabMetricIcon[accent='green']{background:#EAF8F1;}"
            "QLabel#LabMetricTitle{color:#667085;font-size:12px;font-weight:500;}"
            "QLabel#LabMetricValue{color:#172033;font-size:20px;font-weight:700;}"
            "QLabel#LabMetricSubtitle{color:#8B95A7;font-size:11px;font-weight:400;}"
            "QLineEdit#LabResultSearch{border-radius:6px;min-height:22px;padding:5px 9px;}"
            "QTabWidget#StrategyLabTabs::pane{border:1px solid #DEE6F0;background:#FFFFFF;border-radius:8px;}"
            "QTabWidget#StrategyLabTabs QTabBar::tab{background:#FFFFFF;color:#526176;"
            "border:0;border-bottom:2px solid transparent;border-radius:0;padding:9px 12px;}"
            f"QTabWidget#StrategyLabTabs QTabBar::tab:selected{{color:{ACCENT_BLUE};"
            f"border-bottom:2px solid {ACCENT_BLUE};font-weight:600;}}"
            "QTabWidget#StrategyLabTabs QTableWidget{border:0;background:#FFFFFF;gridline-color:#E8EDF3;}"
            "QTabWidget#StrategyLabTabs QHeaderView::section{background:#F4F7FA;color:#526176;"
            "border:0;border-bottom:1px solid #DDE5EE;padding:10px 14px;font-size:13px;font-weight:600;}"
            "QTabWidget#StrategyLabTabs QTableWidget::item{color:#172033;border-bottom:1px solid #E7EDF4;"
            "padding:9px 14px;font-size:13px;}"
            "QTabWidget#StrategyLabTabs QTableWidget::item:selected{background:#EEF4FF;color:#263B59;}"
            "QProgressBar#LabRateProgress{background:#E8EDF4;border:0;border-radius:2px;}"
            f"QProgressBar#LabRateProgress::chunk{{background:{ACCENT_BLUE};border-radius:2px;}}"
            "QPushButton#LabRowAction{background:transparent;color:#1F5EFF;border:0;"
            "padding:2px 5px;min-height:24px;font-weight:400;}"
            "QLabel#LabDetailTitle{background:#FFFFFF;color:#172033;font-size:17px;font-weight:650;}"
            "QPlainTextEdit#LabDetailContent{background:#FFFFFF;color:#263B59;border:1px solid #DDE5EE;"
            "border-radius:6px;padding:10px;font-size:13px;}"
        )

    @staticmethod
    def _add_run_metric(layout: QHBoxLayout, title: str) -> QLabel:
        frame = QFrame()
        frame.setObjectName("LabRunMetric")
        frame.setMinimumWidth(112)
        frame_layout = QVBoxLayout(frame)
        frame_layout.setContentsMargins(18, 4, 8, 4)
        frame_layout.setSpacing(8)
        caption = QLabel(title)
        caption.setObjectName("LabRunMetricTitle")
        value = QLabel("—")
        value.setObjectName("LabRunMetricValue")
        frame_layout.addWidget(caption)
        frame_layout.addWidget(value)
        layout.addWidget(frame)
        return value

    @staticmethod
    def _duration_text(seconds: float) -> str:
        total = max(0, int(seconds))
        hours, remainder = divmod(total, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

    def _toggle_scan(self) -> None:
        if self._thread is not None and self._thread.isRunning():
            self.stop_scan()
        else:
            self.start_scan()

    def _set_scan_controls(self, running: bool, *, stopping: bool = False) -> None:
        self.start_button.setProperty("running", running)
        self.start_button.setText("正在停止" if stopping else "停止扫描" if running else "开始扫描")
        icon = QStyle.SP_MediaStop if running else QStyle.SP_MediaPlay
        self.start_button.setIcon(_tinted_standard_icon(self, icon, "#FFFFFF", 18))
        self.start_button.setEnabled(not stopping)
        for control in (
            self.source,
            self.search_limit,
            self.experiment_mode,
            self.data_range,
        ):
            control.setEnabled(not running)
        self.search_button.setEnabled(not running)
        self.start_button.style().unpolish(self.start_button)
        self.start_button.style().polish(self.start_button)

    def stop_scan(self) -> None:
        if self._thread is None or not self._thread.isRunning() or self._worker is None:
            return
        cancel = getattr(self._worker, "cancel", None)
        if not callable(cancel):
            return
        cancel()
        self.run_status_title.setText("正在安全停止")
        self.notice.setText(f"实验任务：{self._active_task_id or '—'}（等待当前计算安全结束）")
        self._set_scan_controls(True, stopping=True)

    def _begin_run(self, task_id: str, total: int) -> None:
        self._active_task_id = str(task_id)
        self._run_started_at = time.monotonic()
        self._run_current = 0
        self._run_total = max(0, int(total))
        self.run_status_title.setText("实验扫描中")
        self.notice.setText(f"实验任务：{task_id}")
        self.run_progress.setRange(0, 100)
        self.run_progress.setValue(0)
        self.run_progress_value.setText("0%")
        self.run_tested_value.setText(f"0 / {self._run_total or '—'}")
        self.run_elapsed_value.setText("00:00:00")
        self.run_remaining_value.setText("计算中")
        self._run_timer.start()
        QApplication.processEvents()

    def _set_run_progress(self, current: int, total: int) -> None:
        self._run_current = max(0, int(current))
        self._run_total = max(0, int(total))
        percent = 0 if not self._run_total else min(100, round(self._run_current * 100 / self._run_total))
        self.run_progress.setValue(percent)
        self.run_progress_value.setText(f"{percent}%")
        self.run_tested_value.setText(f"{self._run_current} / {self._run_total or '—'}")
        self._refresh_run_clock()

    def _refresh_run_clock(self) -> None:
        if self._run_started_at is None:
            return
        elapsed = max(0.0, time.monotonic() - self._run_started_at)
        self.run_elapsed_value.setText(self._duration_text(elapsed))
        if self._run_current > 0 and self._run_total > self._run_current:
            remaining = elapsed * (self._run_total - self._run_current) / self._run_current
            self.run_remaining_value.setText(self._duration_text(remaining))
        elif self._run_total and self._run_current >= self._run_total:
            self.run_remaining_value.setText("00:00:00")

    def _finish_run(
        self,
        *,
        success: bool,
        cancelled: bool = False,
        current: int | None = None,
        total: int | None = None,
    ) -> None:
        if current is not None:
            self._run_current = max(0, int(current))
        if total is not None:
            self._run_total = max(0, int(total))
        self._refresh_run_clock()
        self._run_timer.stop()
        if cancelled:
            self.run_status_title.setText("实验已停止")
            self.run_progress.setRange(0, 100)
            percent = 0 if not self._run_total else min(100, round(self._run_current * 100 / self._run_total))
            self.run_progress.setValue(percent)
            self.run_progress_value.setText(f"{percent}%")
            self.run_tested_value.setText(f"{self._run_current} / {self._run_total or '—'}")
            self.run_remaining_value.setText("—")
        elif success:
            self.run_status_title.setText("实验已完成")
            if self._run_total:
                self._run_current = self._run_total
            self.run_progress.setRange(0, 100)
            self.run_progress.setValue(100)
            self.run_progress_value.setText("100%")
            self.run_tested_value.setText(f"{self._run_current} / {self._run_total or self._run_current or '—'}")
            self.run_remaining_value.setText("—")
        else:
            self.run_status_title.setText("实验运行失败")
            self.run_remaining_value.setText("—")
        self._run_started_at = None

    def _sync_primary_table_columns(self) -> None:
        width = self.results.viewport().width()
        if width > 0:
            fixed = (96, 148, 148, 108, 76)
            flexible = max(260, width - sum(fixed))
            name_width = round(flexible * 0.56)
            recent_width = max(110, flexible - name_width)
            widths = (name_width, fixed[0], fixed[1], fixed[2], recent_width, fixed[3], fixed[4])
            for column, column_width in enumerate(widths):
                self.results.setColumnWidth(column, column_width)
        width = self.v21_table.viewport().width()
        if width > 0:
            widths = (round(width * 0.30), round(width * 0.235), round(width * 0.235))
            for column, column_width in enumerate(widths):
                self.v21_table.setColumnWidth(column, column_width)
            self.v21_table.setColumnWidth(3, max(60, width - sum(widths)))

    def eventFilter(self, watched, event) -> bool:
        viewports = tuple(
            table.viewport()
            for table in (
                getattr(self, "results", None),
                getattr(self, "v21_table", None),
            )
            if table is not None
        )
        if event.type() == QEvent.Resize and watched in viewports:
            QTimer.singleShot(0, self._sync_primary_table_columns)
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        QTimer.singleShot(0, self._sync_primary_table_columns)

    @staticmethod
    def _prepare_table(table: QTableWidget) -> None:
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setSelectionMode(QTableWidget.SingleSelection)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.horizontalHeader().setStretchLastSection(True)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        polish_table(table, 360)

    def _filter_visible_results(self, *_args) -> None:
        table = self.result_tabs.currentWidget()
        if not isinstance(table, QTableWidget):
            return
        query = self.result_search.text().strip().lower()
        for row in range(table.rowCount()):
            values: list[str] = []
            for column in range(table.columnCount()):
                item = table.item(row, column)
                if item is not None:
                    values.append(item.text())
                widget = table.cellWidget(row, column)
                if widget is not None:
                    values.extend(label.text() for label in widget.findChildren(QLabel))
            table.setRowHidden(row, bool(query) and query not in " ".join(values).lower())

    def refresh(self) -> None:
        count = len(self._records())
        self.sample_label.setText(f"可用样本 {count}")
        self.sample_value.setText(f"{count:,}")
        self._refresh_frozen_table()
        self._refresh_experiment_history()

    def _show_results_empty_state(self) -> None:
        self.results.clearSpans()
        self.results.setRowCount(1)
        self.results.setSpan(0, 0, 1, self.results.columnCount())
        item = QTableWidgetItem("暂无实验结果，请先开始扫描")
        item.setTextAlignment(Qt.AlignCenter)
        item.setFlags(Qt.ItemIsEnabled)
        self.results.setItem(0, 0, item)
        self.notice.setText("实验任务：—")

    def _update_metric_cards(self, candidates) -> None:
        rows = tuple(candidates or ())
        if not rows:
            for card in self.metric_cards.values():
                card.set_value("—")
            return
        train = [item.train.hit_rate for item in rows if item.train.hit_rate is not None]
        validation = [
            item.validation.hit_rate for item in rows if item.validation.hit_rate is not None
        ]
        self.metric_cards["count"].set_value(len(rows))
        self.metric_cards["train"].set_value(
            "—" if not train else f"{sum(train) / len(train):.1f}%"
        )
        self.metric_cards["validation"].set_value(
            "—" if not validation else f"{sum(validation) / len(validation):.1f}%"
        )
        self.metric_cards["best"].set_value(
            "—" if not validation else f"{max(validation):.1f}%"
        )

    def _refresh_experiment_history(self) -> None:
        if not hasattr(self, "experiment_history"):
            return
        current = self.experiment_history.currentData()
        self.experiment_history.blockSignals(True)
        self.experiment_history.clear()
        for row in self.audit_store.list_runs(limit=50):
            label = (
                f"{row.get('experiment_id') or row['run_id']} | "
                f"{row.get('status', '')} | "
                f"{'DUPLICATE' if row.get('duplicate_experiment') else 'NEW'}"
            )
            self.experiment_history.addItem(label, row["run_id"])
        if current:
            index = self.experiment_history.findData(current)
            if index >= 0:
                self.experiment_history.setCurrentIndex(index)
        self.experiment_history.blockSignals(False)
        has_history = self.experiment_history.count() > 0
        self.experiment_history.setVisible(has_history)
        self.experiment_history_empty.setVisible(not has_history)
        self.reproduce_button.setEnabled(has_history)
        for button in (
            self.experiment_detail_button,
            self.csv_export_button,
            self.xlsx_export_button,
            self.compare_experiments_button,
        ):
            button.setEnabled(has_history)

    def reproduce_selected(self) -> dict[str, Any] | None:
        run_id = self.experiment_history.currentData()
        if not run_id:
            self.notice.setText("暂无可复现实验")
            return None
        try:
            result = V2ExperimentRunner(
                storage=self.storage,
                audit_store=self.audit_store,
                snapshot_builder=SnapshotBuilder(),
                data_source=self.history_source,
            ).reproduce(run_id, self._records())
        except Exception as exc:
            self.notice.setText(f"复现失败：{exc}")
            return None
        status = "通过" if result["reproducible"] else "失败"
        self.notice.setText(f"复现验证 {status}：{result['experiment_id']}")
        self._refresh_experiment_history()
        return result

    def _selected_experiment_id(self) -> str | None:
        return self.experiment_history.currentData() if self.experiment_history.count() else None

    def show_experiment_details(self) -> dict[str, Any] | None:
        experiment_id = self._selected_experiment_id()
        if not experiment_id:
            self.notice.setText("暂无实验详情")
            return None
        try:
            report = self.report_service.load(experiment_id)
        except Exception as exc:
            self.notice.setText(f"实验详情读取失败：{exc}")
            return None
        QMessageBox.information(
            self,
            "实验详情",
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
        )
        return report

    def export_experiment_csv(self) -> tuple[Path, Path, Path] | None:
        experiment_id = self._selected_experiment_id()
        if not experiment_id:
            return None
        path, _ = QFileDialog.getSaveFileName(
            self, "导出实验 CSV", f"strategy_lab_experiment_{experiment_id}_summary.csv", "CSV (*.csv)"
        )
        if not path:
            return None
        target = Path(path)
        summary = self.report_service.export_csv(experiment_id, "summary", target)
        period = self.report_service.export_csv(experiment_id, "period", target.with_name(f"{target.stem.replace('_summary', '')}_period.csv"))
        walk_forward = self.report_service.export_csv(experiment_id, "walk_forward", target.with_name(f"{target.stem.replace('_summary', '')}_walk_forward.csv"))
        self.notice.setText(f"CSV 已导出：{summary.name}、{period.name}、{walk_forward.name}")
        return summary, period, walk_forward

    def export_experiment_xlsx(self) -> Path | None:
        experiment_id = self._selected_experiment_id()
        if not experiment_id:
            return None
        path, _ = QFileDialog.getSaveFileName(
            self, "导出实验 Excel", f"strategy_lab_experiment_{experiment_id}.xlsx", "Excel (*.xlsx)"
        )
        if not path:
            return None
        target = self.report_service.export_xlsx(experiment_id, path)
        self.notice.setText(f"Excel 已导出：{target}")
        return target

    def compare_experiments(self) -> list[dict[str, Any]] | None:
        current = self._selected_experiment_id()
        if not current:
            return None
        value, accepted = QInputDialog.getText(
            self,
            "对比实验",
            "输入 2-5 个实验编号（逗号分隔）",
            text=str(current),
        )
        if not accepted:
            return None
        experiment_ids = [item.strip() for item in value.replace("，", ",").split(",") if item.strip()]
        if current not in experiment_ids:
            experiment_ids.insert(0, current)
        try:
            rows = self.report_service.compare(experiment_ids[:5])
        except (KeyError, ValueError) as exc:
            self.notice.setText(f"实验对比失败：{exc}")
            return None
        self.notice.setText(f"已对比 {len(rows)} 个实验（仅客观指标）")
        return rows

    def _records(self) -> list[dict[str, Any]]:
        records = list(self.history_source.backtest_records())
        selected = self.data_range.currentData()
        if isinstance(selected, int):
            return records[-selected:]
        if selected == "custom":
            start, end = self.custom_start.text().strip(), self.custom_end.text().strip()
            if start or end:
                return [
                    row for row in records
                    if (not start or str(row.get("issue_no") or "") >= start)
                    and (not end or str(row.get("issue_no") or "") <= end)
                ]
        return records

    def _update_range_inputs(self) -> None:
        visible = self.data_range.currentData() == "custom"
        self.custom_start.setVisible(visible)
        self.custom_end.setVisible(visible)

    def _data_range_changed(self, *_args) -> None:
        self._update_range_inputs()
        count = len(self._records())
        self.sample_label.setText(f"可用样本 {count}")
        self.sample_value.setText(f"{count:,}")

    def start_scan(self) -> None:
        if self._thread and self._thread.isRunning():
            return
        records = self._records()
        if not records:
            self.notice.setText("没有可用于回测的历史样本")
            return
        mode = str(self.experiment_mode.currentData() or "v1")
        if mode == "v21" and len(records) < 3:
            self.notice.setText("v2.1 至少需要 3 条完整历史样本")
            return
        self._active_mode = mode
        self._active_data_range = self.data_range.currentText()
        self._active_sample_count = len(records)
        self.v21_result = None
        if mode in {"v2", "v21"}:
            self._start_v2_worker(records, mode)
            return
        total = min(100, int(self.search_limit.currentData()))
        task_id = f"SCAN-{datetime.now():%Y%m%d%H%M%S}"
        self._begin_run(task_id, total)
        self._set_scan_controls(True)
        self._thread = QThread(self)
        self._worker = _ScanWorker(records, str(self.source.currentData()), total)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._scan_progress)
        self._worker.completed.connect(self._scan_completed)
        self._worker.cancelled.connect(self._scan_cancelled)
        self._worker.failed.connect(self._scan_failed)
        self._worker.completed.connect(self._thread.quit)
        self._worker.cancelled.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._thread.finished.connect(self._scan_finished)
        self._thread.start()

    def _start_v2_worker(self, records: list[dict[str, Any]], mode: str) -> None:
        limit = int(self.search_limit.currentData())
        prefix = "V21" if mode == "v21" else "V2"
        task_id = f"GUI-{prefix}-{datetime.now():%Y%m%d%H%M%S}-{uuid4().hex[:8]}"
        self._active_gui_run_id = task_id if mode == "v21" else ""
        self._active_gui_started_at = datetime.now().astimezone().isoformat(timespec="seconds")
        metadata = {
            "data_range": self._active_data_range,
            "custom_start": self.custom_start.text().strip(),
            "custom_end": self.custom_end.text().strip(),
        }
        if self._active_gui_run_id:
            self.storage.save_gui_run({
                "gui_run_id": self._active_gui_run_id,
                "started_at": self._active_gui_started_at,
                "experiment_type": "v2.1",
                "parameters": {"range": self._active_data_range, "validation": ValidationConfig().to_dict()},
                "status": "RUNNING",
            })
        self._begin_run(task_id, limit)
        self._set_scan_controls(True)
        self._thread = QThread(self)
        self._worker = _V2Worker(
            records,
            self.storage,
            SearchConfig(max_candidates=limit, data_source="VIP", min_sample_size=1),
            mode,
            metadata,
        )
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._scan_progress)
        self._worker.completed.connect(self._v2_completed)
        self._worker.cancelled.connect(self._v2_cancelled)
        self._worker.failed.connect(self._scan_failed)
        self._worker.completed.connect(self._thread.quit)
        self._worker.cancelled.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._thread.finished.connect(self._scan_finished)
        self._thread.start()

    def start_search(self) -> None:
        if self._thread and self._thread.isRunning():
            return
        records = self._records()
        if not records:
            self.notice.setText("没有可用于搜索的历史样本")
            return
        config = SearchConfig(
            max_candidates=int(self.search_limit.currentData()),
            data_source=str(self.source.currentData()),
        )
        self._begin_run(f"SEARCH-{datetime.now():%Y%m%d%H%M%S}", config.max_candidates)
        self._active_mode = "search"
        self._active_data_range = self.data_range.currentText()
        self._active_sample_count = len(records)
        self._set_scan_controls(True)
        self._thread = QThread(self)
        self._worker = _SearchWorker(records, self.storage, config)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._scan_progress)
        self._worker.completed.connect(self._search_completed)
        self._worker.cancelled.connect(self._search_cancelled)
        self._worker.failed.connect(self._scan_failed)
        self._worker.completed.connect(self._thread.quit)
        self._worker.cancelled.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._thread.finished.connect(self._scan_finished)
        self._thread.start()

    def run_v21(self) -> None:
        if self._thread and self._thread.isRunning():
            return
        records = self._records()
        if len(records) < 3:
            self.notice.setText("v2.1 至少需要 3 条完整历史样本")
            return
        self._active_mode = "v21"
        self._active_data_range = self.data_range.currentText()
        self._active_sample_count = len(records)
        self._start_v2_worker(records, "v21")

    def run_v2_sync(self):
        records = self._records()
        if not records:
            raise ValueError("没有可用于实验的历史样本")
        runner = V2ExperimentRunner(
            storage=self.storage,
            audit_store=ExperimentAuditStore(self.storage.path),
            snapshot_builder=SnapshotBuilder(),
        )
        result = runner.run(
            records,
            config=SearchConfig(
                max_candidates=int(self.search_limit.currentData()),
                data_source="VIP",
                min_sample_size=1,
            ),
            snapshot_metadata={
                "data_range": self.data_range.currentText(),
                "custom_start": self.custom_start.text().strip(),
                "custom_end": self.custom_end.text().strip(),
            },
        )
        self._accept_search_result(result.search)
        self._refresh_experiment_history()
        return result

    def run_v21_sync(self):
        """Run the fixed-standard v2.1 experiment and render its report."""
        records = self._records()
        if len(records) < 3:
            raise ValueError("v2.1 至少需要 3 条完整历史样本")
        limit = int(self.search_limit.currentData())
        gui_run_id = f"GUI-V21-{datetime.now():%Y%m%d%H%M%S}-{uuid4().hex[:8]}"
        self.storage.save_gui_run({
            "gui_run_id": gui_run_id,
            "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "experiment_type": "v2.1",
            "parameters": {"range": self.data_range.currentText(), "validation": ValidationConfig().to_dict()},
            "status": "RUNNING",
        })
        runner = V2ExperimentRunner(
            storage=self.storage,
            audit_store=ExperimentAuditStore(self.storage.path),
            snapshot_builder=SnapshotBuilder(),
        )
        try:
            result = runner.run_v21(
                records,
                config=SearchConfig(max_candidates=limit, data_source="VIP", min_sample_size=1),
                validation_config=ValidationConfig(),
                snapshot_metadata={
                    "data_range": self.data_range.currentText(),
                    "custom_start": self.custom_start.text().strip(),
                    "custom_end": self.custom_end.text().strip(),
                },
            )
        except Exception as exc:
            self.storage.save_gui_run({
                "gui_run_id": gui_run_id,
                "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "experiment_type": "v2.1",
                "parameters": {"range": self.data_range.currentText(), "validation": ValidationConfig().to_dict()},
                "status": "FAIL",
                "error_message": f"{type(exc).__name__}: {exc}",
            })
            raise
        self.storage.save_gui_run({
            "gui_run_id": gui_run_id,
            "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "experiment_type": "v2.1",
            "parameters": {"range": self.data_range.currentText(), "validation": ValidationConfig().to_dict()},
            "snapshot_id": result.snapshot.snapshot_id,
            "status": "PASS",
            "result_summary": {"candidate_count": len(result.validation)},
        })
        self.v21_result = result
        self._render_v21_result(result)
        self._refresh_experiment_history()
        self.result_tabs.setCurrentWidget(self.v21_table)
        self.data_changed.emit()
        return result

    def _render_v21_result(self, result) -> None:
        self.v21_table.setRowCount(len(result.validation))
        for row, item in enumerate(result.validation):
            robustness = result.robustness[row] if row < len(result.robustness) else None
            if not item.train.valid_samples or not item.validation.valid_samples or not item.test.valid_samples:
                state = "INSUFFICIENT_DATA"
            elif item.test.hit_rate is None:
                state = "FAIL"
            elif robustness is not None and robustness.worst_hit_rate is not None and item.train.hit_rate is not None and robustness.worst_hit_rate < item.train.hit_rate - 20:
                state = "WATCH"
            else:
                state = "PASS"
            state = {"PASS": "通过", "FAIL": "失败", "WATCH": "关注", "INSUFFICIENT_DATA": "数据不足"}.get(state, state)
            values = (
                item.condition_id,
                self._rate(item.validation.hit_rate),
                self._rate(item.test.hit_rate),
                state,
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setTextAlignment(Qt.AlignCenter)
                self.v21_table.setItem(row, column, cell)
        self.v21_table.setToolTip(
            f"快照编号：{result.snapshot.snapshot_id}\n"
            f"数据 SHA256: {result.snapshot.source_sha256}\n"
            f"算法版本: {result.snapshot.algorithm_version}\n"
            f"引擎版本: {result.snapshot.engine_version}"
        )
        self.v21_snapshot_label.setText(
            f"实验ID：{result.run_id} | 快照：{result.snapshot.snapshot_id} | "
            f"数据 SHA256: {result.snapshot.source_sha256} | "
            f"算法版本: {result.snapshot.algorithm_version} | 引擎版本: {result.snapshot.engine_version}"
        )
        self.v21_snapshot_label.setVisible(True)
        self._update_metric_cards(result.validation)

    def run_scan_sync(self, *, limit: int = 100) -> ExperimentResult:
        """Synchronous entry point used by smoke tests and non-GUI callers."""

        conditions = StrategyConditionGenerator().generate(limit)
        result = StrategyLabEngine().scan(
            self._records(), conditions, data_source=str(self.source.currentData())
        )
        self._accept_result(result)
        return result

    def run_search_sync(self, *, limit: int = 100) -> SearchResult:
        result = StrategySearchEngine(self.storage).search(
            self._records(),
            config=SearchConfig(
                max_candidates=limit,
                data_source=str(self.source.currentData()),
            ),
        )
        self._accept_search_result(result)
        return result

    @Slot(int, int)
    def _scan_progress(self, current: int, total: int) -> None:
        self._set_run_progress(current, total)

    def _capture_result_context(self, result: ExperimentResult, run_id: str = "") -> None:
        self._result_run_id = str(run_id or result.experiment_id)
        self._result_data_range = self._active_data_range or self.data_range.currentText()
        self._result_sample_count = self._active_sample_count or len(self._records())

    def _record_gui_run(self, status: str, result=None, error_message: str = "") -> None:
        if not self._active_gui_run_id:
            return
        snapshot_id = ""
        candidate_count = 0
        if result is not None:
            snapshot_id = str(getattr(getattr(result, "snapshot", None), "snapshot_id", ""))
            search = getattr(result, "search", None)
            candidate_count = len(getattr(getattr(search, "experiment", None), "candidates", ()) or ())
        self.storage.save_gui_run({
            "gui_run_id": self._active_gui_run_id,
            "started_at": self._active_gui_started_at,
            "experiment_type": "v2.1",
            "parameters": {"range": self._active_data_range, "validation": ValidationConfig().to_dict()},
            "snapshot_id": snapshot_id,
            "status": status,
            "result_summary": {"candidate_count": candidate_count},
            "error_message": error_message,
        })

    @Slot(object)
    def _scan_completed(self, result: ExperimentResult) -> None:
        self._capture_result_context(result)
        self._accept_result(result)
        self._finish_run(success=True, current=len(result.candidates), total=len(result.candidates))

    @Slot(object)
    def _scan_cancelled(self, result: ExperimentResult) -> None:
        self._capture_result_context(result)
        if result.candidates:
            self._accept_result(result, persist=False)
        self.notice.setText(f"实验任务：{self._active_task_id}（已安全停止）")
        self._finish_run(success=False, cancelled=True, current=len(result.candidates))

    @Slot(object)
    def _search_completed(self, result: SearchResult) -> None:
        self._capture_result_context(result.experiment, result.search_id)
        self._accept_search_result(result)
        self._finish_run(
            success=True,
            current=len(result.experiment.candidates),
            total=result.parameter_count,
        )

    @Slot(object)
    def _search_cancelled(self, result: SearchResult) -> None:
        self._capture_result_context(result.experiment, result.search_id)
        self.search_result = result
        if result.experiment.candidates:
            self._accept_result(result.experiment, persist=False)
        self.notice.setText(f"实验任务：{self._active_task_id}（已安全停止）")
        self._finish_run(
            success=False,
            cancelled=True,
            current=len(result.experiment.candidates),
            total=result.parameter_count,
        )

    @Slot(object)
    def _v2_completed(self, result) -> None:
        self.v21_result = result if self._active_mode == "v21" else None
        self.search_result = result.search
        self._capture_result_context(result.search.experiment, result.run_id)
        self._accept_result(result.search.experiment)
        if self._active_mode == "v21":
            self._render_v21_result(result)
        self._record_gui_run("PASS", result)
        self.notice.setText(f"实验任务：{result.run_id}（已完成）")
        self._finish_run(
            success=True,
            current=result.search.parameter_count,
            total=result.search.parameter_count,
        )
        self._refresh_experiment_history()

    @Slot(object)
    def _v2_cancelled(self, result) -> None:
        self.v21_result = result if self._active_mode == "v21" else None
        self.search_result = result.search
        self._capture_result_context(result.search.experiment, result.run_id)
        if result.search.experiment.candidates:
            self._accept_result(result.search.experiment, persist=False)
        if self._active_mode == "v21" and result.validation:
            self._render_v21_result(result)
        self._record_gui_run("CANCELLED", result)
        self.notice.setText(f"实验任务：{result.run_id}（已安全停止）")
        self._finish_run(
            success=False,
            cancelled=True,
            current=len(result.search.experiment.candidates),
            total=result.search.parameter_count,
        )
        self._refresh_experiment_history()

    @Slot(str)
    def _scan_failed(self, message: str) -> None:
        self.notice.setText(f"扫描失败：{message}")
        self._record_gui_run("FAIL", error_message=message)
        self._finish_run(success=False)

    @Slot()
    def _scan_finished(self) -> None:
        self._set_scan_controls(False)
        if self._worker:
            self._worker.deleteLater()
        if self._thread:
            self._thread.deleteLater()
        self._worker = None
        self._thread = None
        self._active_gui_run_id = ""
        self._active_gui_started_at = ""

    def _accept_search_result(self, result: SearchResult) -> None:
        self.search_result = result
        self._accept_result(result.experiment)
        self.search_table.setRowCount(1)
        values = (
            result.search_id,
            result.parameter_count,
            result.cache_hits,
            result.evaluated_count,
            f"{result.runtime_seconds:.3f}s",
        )
        self._set_result_row(
            self.search_table,
            0,
            values,
            "",
            json.dumps(dict(result.result_summary), ensure_ascii=False),
        )
        self.result_tabs.setCurrentWidget(self.search_table)
        self.notice.setText(
            f"搜索完成：参数 {result.parameter_count}，缓存 {result.cache_hits}，"
            f"实际计算 {result.evaluated_count}"
        )

    def _accept_result(self, result: ExperimentResult, *, persist: bool = True) -> None:
        self.experiment = result
        self.filter_decisions = ()
        self.ranking_entries = ()
        if persist:
            self.storage.save_experiment(result)
        self.filter_table.setRowCount(0)
        self.ranking_table.setRowCount(0)
        self.results.clearSpans()
        self.results.setRowCount(len(result.candidates))
        for row, candidate in enumerate(result.candidates):
            recent = candidate.overall.recent_30
            values = (
                candidate.condition.name,
                self._candidate_trigger_count(candidate),
                self._rate(candidate.train.hit_rate),
                self._rate(candidate.validation.hit_rate),
                self._rate(recent),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignCenter)
                item.setData(Qt.UserRole, candidate.condition.condition_id)
                item.setToolTip(candidate.condition.name)
                self.results.setItem(row, column, item)
            status = _StatusCell(self._candidate_status(candidate))
            status.setToolTip(f"引擎结果状态：{candidate.status}")
            self.results.setCellWidget(row, 5, status)
            detail = table_action_button(
                "详情", object_name="LabRowAction", color="#1F5EFF"
            )
            detail.setCursor(Qt.PointingHandCursor)
            condition_id = candidate.condition.condition_id
            detail.clicked.connect(
                lambda _checked=False, value=condition_id: self._show_candidate_details(value)
            )
            self.results.setCellWidget(row, 6, detail)
        self._update_metric_cards(result.candidates)
        if result.candidates:
            self.results.selectRow(0)
        self.result_tabs.setCurrentIndex(0)
        self.notice.setText(
            f"扫描完成：{len(result.candidates)} 个候选；排序依据仅使用训练集"
        )
        self.data_changed.emit()
        self._update_actions()

    def _v21_validation_for(self, condition_id: str):
        if self.v21_result is None:
            return None
        return next(
            (
                item
                for item in self.v21_result.validation
                if item.condition_id == condition_id
            ),
            None,
        )

    def _candidate_trigger_count(self, candidate: CandidateResult) -> int:
        validation = self._v21_validation_for(candidate.condition.condition_id)
        if validation is None:
            return int(candidate.overall.trigger_count)
        return sum(
            int(metrics.trigger_count)
            for metrics in (validation.train, validation.validation, validation.test)
        )

    @staticmethod
    def _candidate_status(candidate: CandidateResult) -> str:
        raw = str(candidate.status or "")
        normalized = raw.upper()
        if normalized in {"FAILED", "FAIL", "错误", "失败"}:
            return "失败"
        if normalized in {"FROZEN", "已冻结"}:
            return "已冻结"
        if (
            candidate.validation.valid_samples <= 0
            or candidate.validation.hit_rate is None
            or raw in {"待验证", "数据不完整"}
        ):
            return "待验证"
        return "已完成"

    def apply_filter(self) -> tuple[FilterDecision, ...]:
        if not self.experiment:
            self.notice.setText("请先完成扫描")
            return ()
        self.filter_decisions = self.filter_engine.filter(self.experiment.candidates)
        self.ranking_entries = self.ranking_engine.rank(
            self.experiment.candidates, self.filter_decisions
        )
        self.storage.save_filter_results(
            self.experiment.experiment_id,
            self.filter_decisions,
            self.filter_engine.config,
        )
        self.storage.save_rankings(
            self.experiment.experiment_id,
            self.ranking_entries,
            self.ranking_engine.weights,
        )
        self._show_filter_results()
        self._show_rankings()
        passed = sum(1 for item in self.filter_decisions if item.passed)
        self.notice.setText(
            f"自动筛选完成：{passed} 个进入候选池，"
            f"{len(self.filter_decisions) - passed} 个未通过"
        )
        self.result_tabs.setCurrentIndex(1)
        self._update_actions()
        return self.filter_decisions

    def _show_filter_results(self) -> None:
        self.filter_table.setRowCount(len(self.filter_decisions))
        for row, decision in enumerate(self.filter_decisions):
            reasons = "；".join(decision.reasons) if decision.reasons else "进入候选池"
            values = (
                decision.candidate.condition.name,
                decision.result,
                reasons,
                f"{decision.walk_forward_pass_ratio * 100:.2f}%",
            )
            self._set_result_row(
                self.filter_table,
                row,
                values,
                decision.candidate.condition.condition_id,
                reasons,
            )

    def _show_rankings(self) -> None:
        self.ranking_table.setRowCount(len(self.ranking_entries))
        for row, entry in enumerate(self.ranking_entries):
            candidate = entry.candidate
            overall = candidate.overall
            values = (
                f"{entry.rank}. {candidate.condition.name}",
                json.dumps(dict(candidate.condition.params), ensure_ascii=False, separators=(",", ":")),
                overall.trigger_count,
                f"{self._rate(candidate.train.hit_rate)} / {self._rate(candidate.validation.hit_rate)}",
                f"{self._rate(overall.recent_30)} / {self._rate(overall.recent_50)} / {self._rate(overall.recent_100)}",
                f"{overall.max_consecutive_hits} / {overall.max_consecutive_misses}",
                "—" if overall.average_trigger_interval is None else f"{overall.average_trigger_interval:.2f}",
                entry.status,
            )
            self._set_result_row(
                self.ranking_table,
                row,
                values,
                candidate.condition.condition_id,
                "仅展示历史统计，不代表未来结果",
            )

    @staticmethod
    def _set_result_row(
        table: QTableWidget,
        row: int,
        values: tuple[Any, ...],
        condition_id: str,
        tooltip: str,
    ) -> None:
        for column, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            item.setTextAlignment(Qt.AlignCenter)
            item.setData(Qt.UserRole, condition_id)
            item.setToolTip(tooltip)
            table.setItem(row, column, item)

    def _selected_candidate(self) -> CandidateResult | None:
        if not self.experiment:
            return None
        if self.result_tabs.currentIndex() not in (0, 1, 2):
            return None
        table = (self.results, self.filter_table, self.ranking_table)[
            self.result_tabs.currentIndex()
        ]
        row = table.currentRow()
        item = table.item(row, 0) if row >= 0 else None
        if item is None:
            return None
        condition_id = item.data(Qt.UserRole)
        return next(
            (
                candidate
                for candidate in self.experiment.candidates
                if candidate.condition.condition_id == condition_id
            ),
            None,
        )

    def _update_actions(self) -> None:
        enabled = self._selected_candidate() is not None
        self.filter_button.setEnabled(self.experiment is not None)
        self.detail_button.setEnabled(enabled)
        self.save_button.setEnabled(enabled)
        self.freeze_button.setEnabled(enabled)
        selected_frozen = self._selected_frozen_strategies()
        self.track_button.setEnabled(bool(selected_frozen or self.frozen_strategies))
        self.compare_button.setEnabled(len(selected_frozen) >= 2)
        self.export_button.setEnabled(self.experiment is not None)

    def show_details(self) -> None:
        candidate = self._selected_candidate()
        if not candidate:
            return
        self._show_candidate_details(candidate.condition.condition_id)

    @staticmethod
    def _metrics_detail_lines(title: str, metrics) -> list[str]:
        misses = max(0, int(metrics.valid_samples) - int(metrics.hit_count))
        rate = "—" if metrics.hit_rate is None else f"{metrics.hit_rate:.2f}%"
        return [
            f"{title}：",
            f"  样本数：{metrics.total_samples}",
            f"  触发数：{metrics.trigger_count}",
            f"  命中数：{metrics.hit_count}",
            f"  未命中数：{misses}",
            f"  命中率：{rate}",
        ]

    def _show_candidate_details(self, condition_id: str) -> None:
        if self.experiment is None:
            return
        candidate = next(
            (
                item
                for item in self.experiment.candidates
                if item.condition.condition_id == condition_id
            ),
            None,
        )
        if candidate is None:
            return
        three_way = self._v21_validation_for(condition_id)
        train = three_way.train if three_way is not None else candidate.train
        validation = three_way.validation if three_way is not None else candidate.validation
        lines = [
            f"策略名称：{candidate.condition.name}",
            f"策略编号：{candidate.condition.condition_id}",
            f"实验 RUN ID：{self._result_run_id or self.experiment.experiment_id}",
            f"数据范围：{self._result_data_range}",
            f"有效样本：{self._result_sample_count or candidate.overall.total_samples}",
            f"触发次数：{self._candidate_trigger_count(candidate)}",
            f"状态：{self._candidate_status(candidate)}",
            "",
            "完整策略条件：",
            json.dumps(dict(candidate.condition.params), ensure_ascii=False, indent=2, sort_keys=True),
            "",
        ]
        lines.extend(self._metrics_detail_lines("训练", train))
        lines.append("")
        lines.extend(self._metrics_detail_lines("验证", validation))
        if three_way is not None:
            lines.append("")
            lines.extend(self._metrics_detail_lines("测试", three_way.test))
        lines.extend(
            [
                "",
                "补充统计：",
                f"  最大连中：{candidate.overall.max_consecutive_hits}",
                f"  最大连错：{candidate.overall.max_consecutive_misses}",
                "  当前连续：—",
                "  平均触发间隔："
                + (
                    "—"
                    if candidate.overall.average_trigger_interval is None
                    else f"{candidate.overall.average_trigger_interval:.2f}期"
                ),
                f"  最近30：{self._rate(candidate.overall.recent_30)}",
                f"  最近50：{self._rate(candidate.overall.recent_50)}",
                f"  最近100：{self._rate(candidate.overall.recent_100)}",
                "  最近200：—",
                f"  Walk-Forward窗口：{len(candidate.walk_forward)}",
            ]
        )
        if candidate.walk_forward:
            lines.append("  Walk-Forward结果：")
            for window in candidate.walk_forward:
                lines.append(
                    f"    窗口{window.index}：训练 {self._rate(window.train.hit_rate)} / "
                    f"验证 {self._rate(window.validation.hit_rate)}"
                )
        details = tuple(candidate.overall.details or ())
        lines.extend(["", f"逐期明细（最近{min(100, len(details))}条）："])
        if details:
            lines.append(
                json.dumps(details[-100:], ensure_ascii=False, indent=2, default=str)
            )
        else:
            lines.append("—")
        if self._detail_dialog is not None:
            self._detail_dialog.close()
        self._detail_dialog = _CandidateDetailDialog(
            f"策略详情 · {candidate.condition.name}",
            "\n".join(lines),
            self,
        )
        self._detail_dialog.show()
        self._detail_dialog.raise_()
        self._detail_dialog.activateWindow()

    def save_strategy(self) -> None:
        candidate = self._selected_candidate()
        if not candidate or not self.experiment:
            return
        strategy_id = self.storage.save_strategy(self.experiment.experiment_id, candidate)
        self.notice.setText(f"策略已保存到独立实验库，编号 {strategy_id}")

    def freeze_strategy(self) -> FrozenStrategy | None:
        candidate = self._selected_candidate()
        if candidate is None:
            self.notice.setText("请先在扫描、筛选或排行榜中选择策略")
            return None
        decision = next(
            (
                item
                for item in self.filter_decisions
                if item.candidate.condition.condition_id == candidate.condition.condition_id
            ),
            None,
        )
        if decision is None:
            self.apply_filter()
            decision = next(
                (
                    item
                    for item in self.filter_decisions
                    if item.candidate.condition.condition_id == candidate.condition.condition_id
                ),
                None,
            )
        if decision is None or not decision.passed:
            self.notice.setText("该策略未通过自动筛选，不能冻结")
            return None
        existing = [
            item
            for item in self.freeze_service.list()
            if item.strategy_name == candidate.condition.name
        ]
        version = f"1.0.{len(existing)}"
        try:
            frozen = self.freeze_service.freeze(
                candidate,
                decision,
                strategy_version=version,
            )
        except Exception as exc:
            self.notice.setText(f"冻结失败：{exc}")
            return None
        self._refresh_frozen_table()
        self.result_tabs.setCurrentWidget(self.freeze_table)
        self.notice.setText(
            f"策略已冻结：{frozen.strategy_name} v{frozen.strategy_version}"
        )
        return frozen

    def _refresh_frozen_table(self) -> None:
        self.frozen_strategies = self.freeze_service.list()
        self.freeze_table.setRowCount(len(self.frozen_strategies))
        for row, frozen in enumerate(self.frozen_strategies):
            values = (
                frozen.strategy_name,
                frozen.strategy_version,
                frozen.status,
                frozen.created_at,
            )
            self._set_result_row(
                self.freeze_table,
                row,
                values,
                frozen.freeze_id,
                json.dumps(frozen.to_dict()["condition_params"], ensure_ascii=False),
            )

    def _selected_frozen_strategies(self) -> tuple[FrozenStrategy, ...]:
        if not hasattr(self, "freeze_table"):
            return ()
        rows = sorted({index.row() for index in self.freeze_table.selectedIndexes()})
        freeze_ids = {
            self.freeze_table.item(row, 0).data(Qt.UserRole)
            for row in rows
            if self.freeze_table.item(row, 0) is not None
        }
        return tuple(
            item for item in self.frozen_strategies if item.freeze_id in freeze_ids
        )

    def track_strategies(self) -> tuple[TrackingResult, ...]:
        selected = self._selected_frozen_strategies()
        if not selected and len(self.frozen_strategies) == 1:
            selected = self.frozen_strategies
        if not selected:
            self.notice.setText("请先选择至少一个冻结策略")
            return ()
        self.tracking_results = tuple(
            self.tracker.track(frozen, self._records()) for frozen in selected
        )
        self.tracking_table.setRowCount(len(self.tracking_results))
        frozen_by_id = {item.freeze_id: item for item in self.frozen_strategies}
        for row, result in enumerate(self.tracking_results):
            frozen = frozen_by_id[result.freeze_id]
            values = (
                frozen.strategy_name,
                result.new_samples,
                self._rate(result.recent_performance.recent_30),
                result.current_status,
                "是" if result.anomaly else "否",
            )
            self._set_result_row(
                self.tracking_table,
                row,
                values,
                result.freeze_id,
                "；".join(result.reasons) or "未发现异常变化",
            )
        self._refresh_frozen_table()
        self.result_tabs.setCurrentWidget(self.tracking_table)
        self.notice.setText(f"跟踪完成：{len(self.tracking_results)} 个冻结策略")
        return self.tracking_results

    def compare_strategies(self) -> ComparisonResult | None:
        selected = self._selected_frozen_strategies()
        if len(selected) < 2:
            self.notice.setText("请在冻结策略中选择两个或多个策略")
            return None
        self.comparison_result = self.comparator.compare(selected)
        self.compare_table.setRowCount(len(self.comparison_result.rows))
        for row, item in enumerate(self.comparison_result.rows):
            values = (
                f"{item.strategy_name} / {item.strategy_version}",
                json.dumps(dict(item.condition_params), ensure_ascii=False, separators=(",", ":")),
                item.sample_count,
                f"{self._rate(item.train_hit_rate)} / {self._rate(item.validation_hit_rate)}",
                f"{self._rate(item.recent_30)} / {self._rate(item.recent_50)} / {self._rate(item.recent_100)}",
                f"{item.max_consecutive_hits} / {item.max_consecutive_misses}",
                "—" if item.average_trigger_interval is None else f"{item.average_trigger_interval:.2f}",
            )
            self._set_result_row(
                self.compare_table,
                row,
                values,
                item.freeze_id,
                "冻结版本历史指标对比",
            )
        self.result_tabs.setCurrentWidget(self.compare_table)
        self.notice.setText(f"已比较 {len(self.comparison_result.rows)} 个冻结策略")
        return self.comparison_result

    def export_report(self) -> None:
        if not self.experiment:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出实验报告", "strategy_lab_report.json", "JSON (*.json)"
        )
        if not path:
            return
        self.write_report(path)
        self.notice.setText(f"报告已导出：{path}")

    def write_report(self, path: str | Path) -> Path:
        if not self.experiment:
            raise ValueError("尚无可导出的实验结果")
        target = Path(path)
        payload = self.experiment.to_dict()
        payload["strategy_lab_version"] = __version__
        payload["filter_config"] = self.filter_engine.config.to_dict()
        payload["filter_results"] = [item.to_dict() for item in self.filter_decisions]
        payload["ranking_weights"] = self.ranking_engine.weights.to_dict()
        payload["rankings"] = [item.to_dict() for item in self.ranking_entries]
        payload["search"] = self.search_result.to_dict() if self.search_result else None
        payload["frozen_strategies"] = [item.to_dict() for item in self.frozen_strategies]
        payload["tracking_results"] = [item.to_dict() for item in self.tracking_results]
        payload["comparison"] = (
            self.comparison_result.to_dict() if self.comparison_result else None
        )
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return target

    def closeEvent(self, event) -> None:
        if self._thread and self._thread.isRunning():
            cancel = getattr(self._worker, "cancel", None)
            if callable(cancel):
                cancel()
            self._thread.quit()
            self._thread.wait()
        super().closeEvent(event)

    @staticmethod
    def _rate(value: float | None) -> str:
        return "—" if value is None else f"{value:.2f}%"


__all__ = ["StrategyExperimentPage"]
