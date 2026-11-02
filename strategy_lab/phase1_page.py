from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.constants import DEFAULT_DB_PATH
from app.ui.widgets import PageHeader, secondary_button
from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage
from strategy_lab.condition_generator_page import StrategyLabConditionGeneratorPage
from strategy_lab.backtest_center_page import StrategyLabBacktestCenterPage
from strategy_lab.statistics_result_page import StrategyLabStatisticsResultPage
from strategy_lab.data_adapter import StrategyLabReadOnlyAdapter
from strategy_lab.phase2_page import StrategyLabDetailDialog
from strategy_lab.storage import DEFAULT_PATH as STRATEGY_LAB_DEFAULT_PATH, StrategyLabStorage
from strategy_lab.backtest_adapter import StrategyLabBacktestAdapter
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.conditions import MAX_CANDIDATES
from strategy_lab.services import StatisticsService
from strategy_lab.sortable import configure_sortable_table, set_sort_value
from strategy_lab.lifecycle import display_status
from strategy_lab.recommendation import recommend_condition
from strategy_lab.ui_tokens import (
    PAGE_MARGIN, PAGE_TOP, PAGE_BOTTOM, CARD_SPACING, TABLE_ROW_HEIGHT,
    format_participation, format_hit, format_miss, format_accuracy,
    format_win_streak, format_loss_streak,
)


class _Phase1RefreshSignals(QObject):
    completed = Signal(int, object)
    failed = Signal(int, str)


class _Phase1RefreshTask(QRunnable):
    """Read the verified history source without blocking the Qt event loop."""

    def __init__(self, adapter, workflow, period: str, request_id: int, *, recover: bool = True):
        super().__init__()
        self.setAutoDelete(True)
        self.adapter = adapter
        self.workflow = workflow
        self.period = str(period)
        self.request_id = int(request_id)
        self.recover = recover
        self.signals = _Phase1RefreshSignals()

    def run(self) -> None:
        try:
            recovery = self.workflow.recover_closed_loop() if self.recover else {}
            snapshot = self.adapter.load(force=True)
            conditions = self.workflow.load_generated_conditions(limit=MAX_CANDIDATES)
            records = list(snapshot.get("periods") or ())
            prediction_error = ""
            try:
                target_issue = self.workflow.predictions.target_issue(records) if records else ""
            except ValueError as exc:
                target_issue = ""
                prediction_error = str(exc)
            source_version_value = getattr(self.workflow.source, "source_version", "")
            source_version = str(
                source_version_value()
                if callable(source_version_value)
                else source_version_value or ""
            )
            attempted_at = time.strftime("%Y-%m-%d %H:%M:%S")
            prediction_records = self.workflow.storage.latest_prediction_records(
                [condition.condition_id for condition in conditions], issue=target_issue,
                include_flagged=True,
            )
            enriched_rows = []
            for raw_row in snapshot.get("conditions") or ():
                row = dict(raw_row)
                record = dict(prediction_records.get(str(row.get("id") or "")) or {})
                has_current_prediction = bool(record)
                if prediction_error:
                    row["prediction"] = ""
                    row["prediction_state"] = "INVALID"
                row.update(
                    prediction_issue=target_issue,
                    prediction_generated_at=str(record.get("created_at") or attempted_at),
                    prediction_source_version=str(record.get("source_version") or source_version),
                    prediction_status=str(
                        record.get("prediction_status")
                        or (
                            "INVALID"
                            if prediction_error
                            else ("PENDING" if has_current_prediction else "NOT_TRIGGERED")
                        )
                    ),
                    prediction_reason=(
                        prediction_error
                        or record.get('prediction_reason')
                        or ("" if has_current_prediction else "当前条件未触发")
                    ),
                )
                enriched_rows.append(row)
            # Do not calculate every saved condition before the first paint.
            # When the history source version changes, the exact statistics
            # cache may miss for all conditions; calculating hundreds of
            # backtests here makes the page appear to switch from one view to
            # another and can block the first useful result for many seconds.
            # The page applies this snapshot immediately and schedules the
            # same canonical calculation through _Phase1StatisticsTask below.
            statistics = self.workflow.cached_statistics_for_conditions(
                conditions, period=self.period
            )
            statistics_current = bool(conditions) and all(
                condition.condition_id in statistics
                and not statistics[condition.condition_id].get("stale")
                for condition in conditions
            )
            snapshot = {
                **snapshot,
                "conditions": enriched_rows,
                "closed_loop_recovery": recovery,
                "generated_conditions": conditions,
                "generated_statistics": statistics,
                "statistics_period": self.period,
                "statistics_current": statistics_current,
                "saved_conditions_snapshot": True,
            }
            try:
                self.signals.completed.emit(self.request_id, snapshot)
            except RuntimeError:
                return
        except Exception as exc:
            try:
                self.signals.failed.emit(
                    self.request_id, f"{type(exc).__name__}: {exc}"
                )
            except RuntimeError:
                return


class _Phase1GenerationSignals(QObject):
    conditions_ready = Signal(object)
    completed = Signal(object)
    failed = Signal(int, str)


class _Phase1StatisticsSignals(QObject):
    completed = Signal(object)
    failed = Signal(object)


class _Phase1StatisticsTask(QRunnable):
    """Recalculate one period as a batch without entering the GUI thread."""

    def __init__(self, workflow, conditions, period: str, request_id: int):
        super().__init__()
        self.setAutoDelete(True)
        self.workflow = workflow
        self.conditions = list(conditions)
        self.period = str(period)
        self.request_id = int(request_id)
        self.signals = _Phase1StatisticsSignals()

    def run(self) -> None:
        try:
            statistics = self.workflow.statistics_for_conditions(
                self.conditions, period=self.period
            )
            retired = self.workflow.storage.retired_condition_ids()
            self.signals.completed.emit(
                {
                    "request_id": self.request_id,
                    "period": self.period,
                    "statistics": statistics,
                    "retired_condition_ids": retired,
                }
            )
        except Exception as exc:
            self.signals.failed.emit(
                {
                    "request_id": self.request_id,
                    "period": self.period,
                    "message": f"{type(exc).__name__}: {exc}",
                }
            )


class _Phase1GenerationTask(QRunnable):
    """Run the complete generation/backtest transaction off the GUI thread."""

    def __init__(self, workflow, count: int, period: str, condition_type: str, generation_id: int):
        super().__init__()
        self.setAutoDelete(True)
        self.workflow = workflow
        self.count = int(count)
        self.period = str(period)
        self.condition_type = str(condition_type)
        self.generation_id = int(generation_id)
        self.signals = _Phase1GenerationSignals()

    def run(self) -> None:
        started = time.perf_counter()
        try:
            payload = self.workflow.run_generation_batch(
                limit=self.count,
                period=self.period,
                condition_type=self.condition_type,
                progress_callback=lambda progress: self.signals.conditions_ready.emit(
                    {
                        **dict(progress),
                        "generation_id": self.generation_id,
                        "period": progress.get("period", self.period),
                    }
                ),
            )
            result = {
                **payload,
                "generation_id": self.generation_id,
                "period": self.period,
                "duration_ms": (time.perf_counter() - started) * 1000.0,
            }
            try:
                self.signals.completed.emit(result)
            except RuntimeError:
                return
        except Exception as exc:
            try:
                self.signals.failed.emit(
                    self.generation_id, f"{type(exc).__name__}: {exc}"
                )
            except RuntimeError:
                return


class StrategyLabPhase1Page(QWidget):
    """First-stage Strategy Lab workspace backed by the isolated lab store."""

    data_changed = Signal()
    route_changed = Signal(str)

    PERIODS = (
        ("最近20期", 20),
        ("最近50期", 50),
        ("最近100期", 100),
        ("最近1000期", 1000),
        ("全部历史", None),
    )
    CONDITIONS = ()

    def __init__(self, database=None, parent=None, data_adapter=None):
        super().__init__(parent)
        self.setObjectName("StrategyLabPhase1Page")
        self._defer_initial_refresh = True
        self.database = database
        self.data_adapter = data_adapter or StrategyLabReadOnlyAdapter()
        storage_path = None
        database_path = getattr(database, "path", None)
        if database_path is not None:
            try:
                if Path(database_path).resolve() != DEFAULT_DB_PATH.resolve():
                    storage_path = Path(database_path).with_name("strategy_lab.db")
            except (OSError, TypeError, ValueError):
                storage_path = None
        self.lab_storage = StrategyLabStorage(storage_path or STRATEGY_LAB_DEFAULT_PATH)
        # Keep all lab projections on the same isolated storage path during
        # tests and in packaged runtime; the history source remains read-only.
        self.data_adapter.lab_storage_path = self.lab_storage.path
        invalidate_adapter = getattr(self.data_adapter, "invalidate_cache", None)
        if callable(invalidate_adapter):
            invalidate_adapter()
        self.backtest_adapter = StrategyLabBacktestAdapter(
            source=self.data_adapter.history_source,
            storage=self.lab_storage,
        )
        self.live_workflow = StrategyLabLiveWorkflow(
            source=self.data_adapter.history_source,
            storage=self.lab_storage,
        )
        self.statistics = StatisticsService(self.data_adapter)
        self._condition_rows: list[dict] = []
        self._generated_conditions = []
        self._generated_period = ""
        self._generated_statistics = {}
        self._generated_predictions = {}
        self._progress = 0
        self._refresh_task: _Phase1RefreshTask | None = None
        self._refresh_pending = False
        self._refresh_pending_recover = False
        self._refresh_request_id = 0
        self._generation_task: _Phase1GenerationTask | None = None
        self._generation_task_id: int | None = None
        self._generation_id = 0
        self._background_shutdown = False
        self._generation_profile: list[dict] = []
        self._statistics_task: _Phase1StatisticsTask | None = None
        self._statistics_request_id = 0
        self._statistics_pending: tuple[int, str] | None = None
        self._run_timer = QTimer(self)
        self._run_timer.setInterval(90)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(PAGE_MARGIN, PAGE_TOP, PAGE_MARGIN, PAGE_BOTTOM)
        root.setSpacing(CARD_SPACING)

        self.page_stack = QStackedWidget()
        self.page_stack.setObjectName("StrategyLabPageStack")
        # Register the home page first so QObject child traversal follows the
        # visible workflow order used by the UI smoke checks.
        home_page = QWidget(self.page_stack)
        home_root = QVBoxLayout(home_page)
        home_root.setContentsMargins(0, 0, 0, 0)
        home_root.setSpacing(14)

        self.page_header = PageHeader(
            "策略实验室",
            "统一生成条件、执行回测并查看实验结果。",
        )
        home_root.addWidget(self.page_header)

        content = QFrame()
        content.setObjectName("StrategyLabPhase1Content")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(12)

        workspace = QGridLayout()
        workspace.setContentsMargins(0, 0, 0, 0)
        workspace.setHorizontalSpacing(12)
        workspace.setVerticalSpacing(12)
        workspace.addWidget(self._build_generator_panel(), 0, 0)
        workspace.addWidget(self._build_status_panel(), 0, 1)
        workspace.setColumnStretch(0, 3)
        workspace.setColumnStretch(1, 2)
        content_layout.addLayout(workspace)
        content_layout.addWidget(self._build_conditions_panel(), 1)
        home_root.addWidget(content, 1)
        self.page_stack.addWidget(home_page)
        # Non-home workspaces are created on first entry. Their widgets are
        # independent of the home shell, and constructing all of them here
        # used to add a measurable main-thread spike during the first route.
        self.detail_page = None
        self.detail_dialog = None
        self.library_page = None
        self.generator_page = None
        self.backtest_page = None
        self.statistics_page = None
        root.addWidget(self.page_stack, 1)
        # Apply the existing stylesheet before the first route is shown.  A
        # delayed style pass made the page visibly resize/repaint a moment
        # after navigation, which looked like the page had been replaced.
        self._apply_style()
        QTimer.singleShot(120, self._deferred_refresh)

    def _add_lazy_workspace(self, page):
        self.page_stack.addWidget(page)
        return page

    def _ensure_detail_page(self):
        if self.detail_page is None:
            self.detail_dialog = StrategyLabDetailDialog(
                parent=self, data_adapter=self.data_adapter, storage=self.lab_storage,
            )
            self.detail_page = self.detail_dialog.page
        return self.detail_page

    def _ensure_library_page(self):
        if self.library_page is None:
            self.library_page = self._add_lazy_workspace(
                StrategyLabConditionLibraryPage(
                    parent=self.page_stack,
                    storage=self.lab_storage,
                    data_adapter=self.data_adapter,
                    defer_initial_refresh=True,
                )
            )
            self.library_page.back_requested.connect(self._show_home)
            self.library_page.detail_requested.connect(self._show_detail)
        return self.library_page

    def _ensure_backtest_page(self):
        if self.backtest_page is None:
            self.backtest_page = self._add_lazy_workspace(
                StrategyLabBacktestCenterPage(
                    parent=self.page_stack, adapter=self.backtest_adapter
                )
            )
            self.backtest_page.back_requested.connect(self._show_generator)
            self.backtest_page.result_requested.connect(self._show_statistics)
            self.backtest_page.workflow_requested.connect(self._route_workflow)
        return self.backtest_page

    def _ensure_statistics_page(self):
        if self.statistics_page is None:
            self.statistics_page = self._add_lazy_workspace(
                StrategyLabStatisticsResultPage(
                    parent=self.page_stack,
                    data_adapter=self.data_adapter,
                    defer_initial_refresh=True,
                )
            )
            self.statistics_page.back_requested.connect(self._show_home)
            self.statistics_page.detail_requested.connect(self._show_detail)
            self.statistics_page.workflow_requested.connect(self._route_workflow)
        return self.statistics_page

    def _build_generator_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("StrategyLabPhase1Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(10)

        heading = QHBoxLayout()
        title = QLabel("自动生成条件")
        title.setObjectName("StrategyLabSectionTitle")
        heading.addWidget(title)
        helper = QLabel("生成后自动执行真实回测，并刷新下方唯一条件列表")
        helper.setObjectName("StrategyLabHelper")
        heading.addWidget(helper)
        heading.addStretch()
        layout.addLayout(heading)

        fields = QGridLayout()
        fields.setHorizontalSpacing(10)
        fields.setVerticalSpacing(8)
        fields.addWidget(self._field_label("条件类型"), 0, 0)
        self.condition_type = QComboBox()
        self.condition_type.setObjectName("StrategyLabControl")
        self.condition_type.addItems(("双组合", "大小单双"))
        self.condition_type.setFixedWidth(132)
        fields.addWidget(self.condition_type, 0, 1)

        fields.addWidget(self._field_label("生成数量"), 0, 2)
        self.generation_count = QComboBox()
        self.generation_count.setObjectName("StrategyLabControl")
        for value in (10, 50, 100, 500, 1000, 5000, MAX_CANDIDATES):
            self.generation_count.addItem(str(value), value)
        self.generation_count.setCurrentText("100")
        self.generation_count.setFixedWidth(92)
        fields.addWidget(self.generation_count, 0, 3)

        fields.addWidget(self._field_label("测试周期"), 1, 0)
        self.generation_period = QComboBox()
        self.generation_period.setObjectName("StrategyLabControl")
        for label, value in self.PERIODS:
            self.generation_period.addItem(label, value)
        self.generation_period.setCurrentText("最近100期")
        self.generation_period.setMinimumWidth(138)
        fields.addWidget(self.generation_period, 1, 1)
        fields.setColumnStretch(4, 1)

        self.generate_button = QPushButton("开始生成")
        self.generate_button.setObjectName("StrategyLabPrimary")
        self.generate_button.setMinimumWidth(108)
        self.generate_button.clicked.connect(self._start_generation)
        fields.addWidget(self.generate_button, 0, 5)
        self.reset_button = QPushButton("重置")
        secondary_button(self.reset_button)
        self.reset_button.setObjectName("StrategyLabSecondary")
        self.reset_button.setMinimumWidth(76)
        self.reset_button.clicked.connect(self._reset_generation)
        fields.addWidget(self.reset_button, 1, 5)
        layout.addLayout(fields)

        self.generator_notice = QLabel("准备就绪")
        self.generator_notice.setObjectName("StrategyLabHelper")
        layout.addWidget(self.generator_notice)
        return panel

    def _build_flow_panel(self) -> QFrame:
        """Present the lab workflow and tools as a dedicated navigation strip."""
        panel = QFrame()
        panel.setObjectName("StrategyLabFlowPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 11, 16, 11)
        layout.setSpacing(8)

        heading = QHBoxLayout()
        title = QLabel("实验流程")
        title.setObjectName("StrategyLabFlowTitle")
        heading.addWidget(title)
        helper = QLabel("从条件生成开始，逐步进入回测、统计和结果管理")
        helper.setObjectName("StrategyLabHelper")
        heading.addWidget(helper)
        heading.addStretch()
        layout.addLayout(heading)

        entries = QHBoxLayout()
        entries.setSpacing(6)
        self.home_entry_button = self._entry_button(
            "01  条件生成", self._show_home, width=112
        )
        self.library_entry_button = self._entry_button(
            "条件预测", self._show_library, width=104
        )
        for button in (
            self.home_entry_button,
            self.library_entry_button,
        ):
            entries.addWidget(button)
        entries.insertStretch(0, 1)
        entries.addStretch(1)
        layout.addLayout(entries)
        return panel

    @staticmethod
    def _entry_button(
        text: str, callback, *, primary: bool = False, width: int = 112
    ) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName("StrategyLabEntryPrimary" if primary else "StrategyLabSecondary")
        if not primary:
            secondary_button(button)
        button.setMinimumWidth(width)
        button.setMinimumHeight(36)
        button.clicked.connect(callback)
        return button

    def _build_status_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("StrategyLabPhase1Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 12, 16, 13)
        layout.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("回测运行状态")
        title.setObjectName("StrategyLabSectionTitle")
        header.addWidget(title)
        header.addStretch()
        self.status_value = QLabel("未开始")
        self.status_value.setObjectName("StrategyLabStatusBadge")
        header.addWidget(self.status_value)
        layout.addLayout(header)

        detail_row = QHBoxLayout()
        detail_row.setSpacing(22)
        self.task_value = self._status_metric(detail_row, "当前任务", "等待开始")
        self.completed_value = self._status_metric(detail_row, "完成数量", "0 / 100")
        self.current_value = self._status_metric(detail_row, "当前测试条件", "—")
        self.eta_value = self._status_metric(detail_row, "预计时间", "—")
        detail_row.addStretch(1)
        self.stop_button = QPushButton("停止")
        secondary_button(self.stop_button)
        self.stop_button.setObjectName("StrategyLabSecondary")
        self.stop_button.setEnabled(False)
        self.stop_button.setMinimumWidth(76)
        self.stop_button.clicked.connect(self._stop_generation)
        detail_row.addWidget(self.stop_button, 0, Qt.AlignBottom)
        layout.addLayout(detail_row)

        progress_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("StrategyLabProgress")
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(8)
        progress_row.addWidget(self.progress_bar, 1)
        self.progress_value = QLabel("0%")
        self.progress_value.setObjectName("StrategyLabProgressValue")
        self.progress_value.setFixedWidth(42)
        self.progress_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        progress_row.addWidget(self.progress_value)
        layout.addLayout(progress_row)
        return panel

    def _build_conditions_panel(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("StrategyLabPhase1Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(9)

        toolbar = QHBoxLayout()
        title = QLabel("条件列表")
        title.setObjectName("StrategyLabSectionTitle")
        toolbar.addWidget(title)
        toolbar.addSpacing(10)
        period_label = QLabel("回测周期")
        period_label.setObjectName("StrategyLabFieldLabel")
        toolbar.addWidget(period_label)
        self.period_selector = QComboBox()
        self.period_selector.setObjectName("StrategyLabControl")
        for label, value in self.PERIODS:
            self.period_selector.addItem(label, value)
        self.period_selector.setCurrentText("最近100期")
        self.period_selector.setFixedWidth(132)
        self.period_selector.currentIndexChanged.connect(self._request_period_statistics)
        toolbar.addWidget(self.period_selector)
        self.period_hint = QLabel("当前周期：最近100期")
        self.period_hint.setObjectName("StrategyLabHelper")
        toolbar.addWidget(self.period_hint)
        toolbar.addStretch()
        self.detail_button = QPushButton("查看详情")
        secondary_button(self.detail_button)
        self.detail_button.setObjectName("StrategyLabSecondary")
        self.detail_button.setMinimumWidth(92)
        self.detail_button.setEnabled(False)
        self.detail_button.clicked.connect(self._show_selected_detail)
        toolbar.addWidget(self.detail_button)
        layout.addLayout(toolbar)

        self.condition_table = QTableWidget(0, 8)
        self.condition_table.setObjectName("StrategyLabConditionTable")
        self.condition_table.setHorizontalHeaderLabels(
            (
                "预测期号",
                "条件编号",
                "状态",
                "参与次数",
                "命中次数",
                "错误次数",
                "准确率",
                "预测内容",
            )
        )
        # Keep internal column identities stable for details and sorting while
        # removing condition recommendations from the user-facing table.
        self.condition_table.setColumnHidden(2, True)
        self.condition_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.condition_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.condition_table.setSelectionMode(QTableWidget.SingleSelection)
        self.condition_table.verticalHeader().setVisible(False)
        self.condition_table.setAlternatingRowColors(True)
        self.condition_table.setWordWrap(False)
        self.condition_table.setMinimumHeight(250)
        self.condition_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.condition_table.itemSelectionChanged.connect(
            self._update_detail_button_state
        )
        header = self.condition_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignCenter)
        header.setMinimumSectionSize(88)
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 112)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.resizeSection(1, 88)
        header.setSectionResizeMode(7, QHeaderView.Fixed)
        header.resizeSection(7, 140)
        self.condition_sort = configure_sortable_table(
            self.condition_table,
            (*range(1, 8),),
            identity_column=1,
        )
        self.condition_sort.sort_column = 5
        self.condition_sort.sort_order = Qt.SortOrder.DescendingOrder
        layout.addWidget(self.condition_table, 1)

        # Keep task diagnostics available to the controller without rendering
        # an extra source/version sentence below the data table.
        self.table_notice = QLabel(panel)
        self.table_notice.hide()
        return panel

    @staticmethod
    def _field_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("StrategyLabFieldLabel")
        return label

    @staticmethod
    def _status_metric(layout: QHBoxLayout, title: str, value: str) -> QLabel:
        wrapper = QFrame()
        wrapper.setObjectName("StrategyLabMetric")
        body = QVBoxLayout(wrapper)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(2)
        caption = QLabel(title)
        caption.setObjectName("StrategyLabMetricLabel")
        result = QLabel(value)
        result.setObjectName("StrategyLabMetricValue")
        body.addWidget(caption)
        body.addWidget(result)
        layout.addWidget(wrapper)
        return result

    def _apply_style(self) -> None:
        self.setStyleSheet(
            "QWidget#StrategyLabPhase1Page{background:#FFFFFF;color:#172033;}"
            "QFrame#PageHeader,QFrame#PageHeader QLabel{background:transparent;border:0;}"
            "QFrame#StrategyLabPhase1Panel{background:#FFFFFF;border:1px solid #E3E8EF;border-radius:8px;}"
            "QFrame#StrategyLabFlowPanel{background:#FFFFFF;border:1px solid #DCE8F5;border-radius:8px;}"
            "QLabel#StrategyLabFlowTitle{background:transparent;color:#172033;font-size:16px;font-weight:700;}"
            "QLabel#StrategyLabSectionTitle{background:transparent;color:#172033;font-size:16px;font-weight:700;}"
            "QLabel#StrategyLabFieldLabel{background:transparent;color:#526176;font-size:13px;font-weight:600;}"
            "QLabel#StrategyLabHelper{background:transparent;color:#7D8799;font-size:12px;}"
            "QComboBox#StrategyLabControl{background:#FFFFFF;color:#172033;border:1px solid #CBD5E1;border-radius:6px;padding:0 10px;min-height:38px;}"
            "QComboBox#StrategyLabControl:hover{border-color:#1769C2;}"
            "QComboBox#StrategyLabControl:focus{border:2px solid #1769C2;padding:0 9px;}"
            "QPushButton#StrategyLabPrimary{background:#1769C2;color:#FFFFFF;border:1px solid #1769C2;border-radius:6px;padding:0 15px;min-height:38px;font-weight:600;}"
            "QPushButton#StrategyLabPrimary:hover{background:#12569E;border-color:#12569E;}"
            "QPushButton#StrategyLabEntryPrimary{background:#1769C2;color:#FFFFFF;border:1px solid #1769C2;border-radius:6px;padding:0 14px;min-height:36px;font-weight:600;}"
            "QPushButton#StrategyLabEntryPrimary:hover{background:#12569E;border-color:#12569E;}"
            "QPushButton#StrategyLabSecondary{background:#FFFFFF;color:#526176;border:1px solid #CBD5E1;border-radius:6px;padding:0 12px;min-height:36px;}"
            "QPushButton#StrategyLabSecondary:hover{background:#F5F9FD;border-color:#1769C2;color:#1769C2;}"
            "QFrame#StrategyLabFlowPanel QPushButton#StrategyLabSecondary:hover{background:#EEF2F6;border-color:#94A3B8;color:#334155;}"
            "QPushButton#StrategyLabSecondary:disabled{background:#F8FAFC;color:#A0AAB8;border-color:#E3E8EF;}"
            "QLabel#StrategyLabStatusBadge{background:#F1F5F9;color:#526176;border:1px solid #CBD5E1;border-radius:5px;padding:5px 12px;font-weight:600;}"
            "QLabel#StrategyLabStatusBadge[state='running']{background:#E8F3FF;color:#1769C2;border-color:#B8D8F7;}"
            "QLabel#StrategyLabStatusBadge[state='complete']{background:#EAF8F1;color:#16834B;border-color:#B9E6CC;}"
            "QProgressBar#StrategyLabProgress{background:#EEF2F6;border:0;border-radius:4px;}"
            "QProgressBar#StrategyLabProgress::chunk{background:#1769C2;border-radius:4px;}"
            "QLabel#StrategyLabProgressValue{background:transparent;color:#1769C2;font-size:13px;font-weight:600;}"
            "QFrame#StrategyLabMetric{background:transparent;border-left:1px solid #E3E8EF;padding-left:12px;}"
            "QLabel#StrategyLabMetricLabel{background:transparent;color:#7D8799;font-size:12px;}"
            "QLabel#StrategyLabMetricValue{background:transparent;color:#172033;font-size:14px;font-weight:600;}"
            "QTableWidget#StrategyLabConditionTable{background:#FFFFFF;color:#172033;border:1px solid #E3E8EF;border-radius:6px;gridline-color:#EEF2F6;}"
            "QTableWidget#StrategyLabConditionTable QHeaderView::section{background:#F8FAFC;color:#526176;border:0;border-bottom:1px solid #CBD5E1;padding:8px 6px;font-size:12px;font-weight:600;}"
            "QTableWidget#StrategyLabConditionTable::item{padding:7px 6px;border-bottom:1px solid #EEF2F6;}"
            "QTableWidget#StrategyLabConditionTable::item:selected{background:#EEF6FF;color:#172033;}"
            "QLabel#StrategyLabPredictionTag{background:#E8F3FF;color:#1769C2;border:1px solid #C6E0FA;border-radius:4px;padding:3px 6px;font-size:12px;font-weight:600;}"
            "QLabel#StrategyLabRowStatus{background:#F8FAFC;color:#526176;border:1px solid #E3E8EF;border-radius:4px;padding:4px 7px;font-size:12px;}"
            "QPushButton#StrategyLabDetailButton{background:transparent;color:#1769C2;border:0;padding:4px 7px;font-weight:600;}"
            "QPushButton#StrategyLabDetailButton:hover{background:#EEF6FF;border-radius:4px;}"
        )

    def refresh_after_recovery(self) -> None:
        self.refresh(recover=False)

    def refresh(self, *, recover: bool = True) -> None:
        """Reload the verified history source without blocking the UI."""
        # A draw refresh can arrive while the condition-prediction route is
        # visible.  Refresh that projection from the same parent lifecycle so
        # rows for the previous target issue disappear immediately while saved
        # conditions and historical records remain untouched.
        if self.library_page is not None and self.page_stack.currentWidget() is self.library_page:
            self.library_page.refresh()
        if self._refresh_task is not None:
            self._refresh_pending = True
            self._refresh_pending_recover |= recover
            return
        self._refresh_request_id += 1
        request_id = self._refresh_request_id
        task = _Phase1RefreshTask(
            self.data_adapter,
            self.live_workflow,
            self.period_selector.currentText(),
            request_id,
            recover=recover,
        )
        self._refresh_task = task
        task.signals.completed.connect(self._apply_refresh_snapshot)
        task.signals.failed.connect(self._apply_refresh_error)
        QThreadPool.globalInstance().start(task)

    def _apply_refresh_snapshot(
        self, request_id: int | dict, snapshot: dict | None = None
    ) -> None:
        if snapshot is None and isinstance(request_id, dict):
            snapshot = request_id
            request_id = None
        if request_id is not None and request_id != self._refresh_request_id:
            return
        snapshot = dict(snapshot or {})
        self._refresh_task = None
        self._defer_initial_refresh = False
        generated_ids = {condition.condition_id for condition in self._generated_conditions}
        snapshot_rows = list(snapshot.get("conditions") or [])
        snapshot_ids = {
            str(row.get("id") or "")
            for row in snapshot_rows
            if isinstance(row, dict) and str(row.get("id") or "")
        }
        self._last_recovery = dict(snapshot.get("closed_loop_recovery") or {})
        # A background snapshot may have started before generation committed.
        # Never let an unrelated stale result replace rows that are being
        # generated. Once the saved conditions are present in the refreshed
        # snapshot, however, adopt the snapshot so a new draw can advance the
        # displayed target issue and prediction instead of leaving old rows in
        # the page cache.
        snapshot_matches_current = bool(generated_ids.intersection(snapshot_ids))
        generation_in_progress = self._generation_task is not None
        if not generated_ids or ((snapshot_matches_current or snapshot.get("saved_conditions_snapshot")) and not generation_in_progress):
            self._condition_rows = snapshot_rows
            self._generated_conditions = list(snapshot.get("generated_conditions") or ())
            self._generated_statistics = dict(snapshot.get("generated_statistics") or {})
            self._generated_period = str(snapshot.get("statistics_period") or "")
            # The refresh snapshot intentionally omits the expensive batch
            # statistics on a cold cache. Keep the period unset until that
            # batch completes so the table cannot present an empty cache as
            # a real zero-valued result.
            if self._generated_conditions and (
                not self._generated_statistics
                or not snapshot.get("statistics_current", bool(self._generated_statistics))
            ):
                self._generated_period = ""
        if snapshot.get("available"):
            self.table_notice.setText(
                f"真实历史：{snapshot['period_count']} 期 · 最新期号 {snapshot['latest_issue']} · 只读"
            )
        else:
            self.table_notice.setText(f"{snapshot.get('reason') or '数据不完整'} · 未写入任何数据")
        self._refresh_condition_rows()
        if (
            self._generated_conditions
            and self._generated_period != self.period_selector.currentText()
        ):
            self._request_period_statistics()
        if self._refresh_pending:
            self._refresh_pending = False
            recover = self._refresh_pending_recover
            self._refresh_pending_recover = False
            QTimer.singleShot(0, lambda: self.refresh(recover=recover))

    def _apply_refresh_error(self, request_id: int, message: str) -> None:
        if request_id != self._refresh_request_id:
            return
        self._refresh_task = None
        self._defer_initial_refresh = False
        self.table_notice.setText(f"历史数据读取失败：{message}")
        if not self._generated_conditions:
            self._refresh_condition_rows()
        if self._refresh_pending:
            self._refresh_pending = False
            recover = self._refresh_pending_recover
            self._refresh_pending_recover = False
            QTimer.singleShot(0, lambda: self.refresh(recover=recover))

    def _deferred_refresh(self) -> None:
        if self.isVisible() or self.page_stack.currentIndex() == 0:
            self.refresh()
        self._defer_initial_refresh = False

    def _request_period_statistics(self, *_args) -> None:
        label = self.period_selector.currentText()
        self.period_hint.setText(f"当前周期：{label}")
        # An empty statistics snapshot means the source/cache has not been
        # calculated for this period yet. The refresh worker intentionally
        # skips that expensive batch before first paint, so the first view
        # must still schedule the canonical batch calculation even when the
        # snapshot carries the same period label.
        if (
            not self._generated_conditions
            or (
                label == self._generated_period
                and bool(self._generated_statistics)
            )
        ):
            self._refresh_condition_rows()
            return
        self._statistics_request_id += 1
        request_id = self._statistics_request_id
        cached = any(metric.get("stale") for metric in self._generated_statistics.values())
        suffix = "，当前显示上次统计" if cached else ""
        self.table_notice.setText(f"正在后台计算{label}统计{suffix}")
        self.period_hint.setText(f"当前周期：{label} · 统计更新中{suffix}")
        if self._statistics_task is not None:
            self._statistics_pending = (request_id, label)
            return
        self._start_period_statistics(request_id, label)

    def _start_period_statistics(self, request_id: int, period: str) -> None:
        task = _Phase1StatisticsTask(
            self.live_workflow,
            list(self._generated_conditions),
            period,
            request_id,
        )
        self._statistics_task = task
        task.signals.completed.connect(self._on_period_statistics_completed)
        task.signals.failed.connect(self._on_period_statistics_failed)
        QThreadPool.globalInstance().start(task)

    def _start_pending_statistics(self) -> None:
        pending = self._statistics_pending
        self._statistics_pending = None
        if pending is not None:
            self._start_period_statistics(*pending)

    def _on_period_statistics_completed(self, result: object) -> None:
        self._statistics_task = None
        payload = dict(result) if isinstance(result, dict) else {}
        request_id = int(payload.get("request_id") or -1)
        if request_id == self._statistics_request_id:
            retired = set(payload.get("retired_condition_ids") or ())
            self._condition_rows = [row for row in self._condition_rows if row["id"] not in retired]
            self._generated_conditions = [c for c in self._generated_conditions if c.condition_id not in retired]
            self._generated_statistics = dict(payload.get("statistics") or {})
            self._generated_period = str(payload.get("period") or "")
            self.table_notice.setText(f"{self._generated_period}统计已更新")
            self._refresh_condition_rows()
        self._start_pending_statistics()

    def _on_period_statistics_failed(self, result: object) -> None:
        self._statistics_task = None
        payload = dict(result) if isinstance(result, dict) else {}
        if int(payload.get("request_id") or -1) == self._statistics_request_id:
            self.table_notice.setText(str(payload.get("message") or "周期统计读取失败"))
        self._start_pending_statistics()

    def _refresh_condition_rows(self, *_args) -> None:
        label = self.period_selector.currentText()
        self.period_hint.setText(f"当前周期：{label}")
        conditions = self._condition_rows
        self.condition_sort.begin_refresh()
        self.condition_table.clearContents()
        self.condition_table.setRowCount(len(conditions))
        if not conditions:
            self.table_notice.setText("暂无条件")
            self.condition_sort.complete_refresh()
            self._update_detail_button_state()
            return
        for row_index, condition in enumerate(conditions):
            self.condition_table.setRowHeight(row_index, TABLE_ROW_HEIGHT)
            generated = getattr(self, "_generated_statistics", {}).get(condition["id"])
            if generated is not None:
                metrics = {
                    "runs": format_participation(generated.get("participation_count")),
                    "hits": format_hit(generated.get("hit_count")),
                    "errors": format_miss(generated.get("miss_count")),
                    "accuracy": format_accuracy(generated.get("accuracy"), generated.get("participation_count")),
                    "win": format_win_streak(generated.get("max_hit_streak"), generated.get("participation_count")),
                    "loss": format_loss_streak(generated.get("max_miss_streak"), generated.get("participation_count")),
                }
            elif self._generated_conditions and not self._generated_statistics:
                metrics = {
                    "runs": "—",
                    "hits": "—",
                    "errors": "—",
                    "accuracy": "—",
                    "win": "—",
                    "loss": "—",
                }
            else:
                # Snapshot rows already carry display-ready metrics from the
                # background adapter. Never recalculate one condition at a time
                # on the Qt GUI thread; that was a major source of visible
                # freezes when opening or refreshing the Strategy Lab.
                participation = condition.get("runs")
                metrics = {
                    "runs": format_participation(participation),
                    "hits": format_hit(condition.get("hits")),
                    "errors": format_miss(condition.get("errors")),
                    "accuracy": format_accuracy(condition.get("accuracy"), participation),
                    "win": format_win_streak(condition.get("win"), participation),
                    "loss": format_loss_streak(condition.get("loss"), participation),
                }
            recommendation = recommend_condition(
                dict(condition.get("params") or {}),
                generated.get("participation_count") if generated else condition.get("runs"),
                generated.get("hit_count") if generated else condition.get("hits"),
            )
            values = (
                condition.get("prediction_issue") or "—",
                condition.get("display_id") or condition["id"],
                recommendation.label,
                metrics["runs"],
                metrics["hits"],
                metrics["errors"],
                metrics["accuracy"],
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column == 1:
                    set_sort_value(item, str(value), identity=condition["id"])
                    item.setData(Qt.UserRole, condition["id"])
                if column == 2:
                    item.setForeground(QBrush(QColor({
                        "跟随候选": "#16834B",
                        "反向候选": "#B35A00",
                    }.get(str(value), "#52647A"))))
                item.setTextAlignment(Qt.AlignCenter)
                self.condition_table.setItem(row_index, column, item)
            prediction = str(condition.get("prediction") or "").strip()
            prediction_state = str(condition.get("prediction_state") or "WAITING")
            if not prediction:
                prediction = "未触发" if prediction_state == "NOT_TRIGGERED" else "—"
            item = QTableWidgetItem(prediction.replace("/", " + "))
            item.setTextAlignment(Qt.AlignCenter)
            item.setData(Qt.UserRole, condition["id"])
            triggered = bool(
                prediction not in {"", "—", "未触发", "待预测"}
                and prediction_state not in {"NOT_TRIGGERED", "WAITING", "INVALID", "UNVERIFIED", "FAILED"}
            )
            set_sort_value(item, 1 if triggered else 0, identity=condition["id"])
            self.condition_table.setItem(row_index, 7, item)
        self.condition_sort.complete_refresh()
        if self.condition_table.currentRow() < 0:
            self.condition_table.selectRow(0)
        self._update_detail_button_state()

    def _update_detail_button_state(self) -> None:
        self.detail_button.setEnabled(self.condition_table.currentRow() >= 0)

    def _show_selected_detail(self) -> None:
        row = self.condition_table.currentRow()
        identity = self.condition_table.item(row, 1) if row >= 0 else None
        if identity is None:
            self.table_notice.setText("请先选择一个条件")
            self._update_detail_button_state()
            return
        self._show_detail(str(identity.data(Qt.UserRole) or identity.text()))

    @staticmethod
    def _format_prediction_time(value: object) -> str:
        text = str(value or "").strip().replace("T", " ")
        if not text:
            return "—"
        return text[:19]

    @staticmethod
    def _display_prediction_status(value: object) -> str:
        return {
            "PENDING": "待开奖",
            "SETTLED": "已开奖",
            "TRIGGERED": "待开奖",
            "NOT_TRIGGERED": "未触发",
            "WAITING": "待预测",
            "INVALID": "暂不可用",
            "UNVERIFIED": "待核实",
            "FAILED": "预测失败",
        }.get(str(value or "").upper(), str(value or "—"))

    @staticmethod
    def _prediction_widget(values: tuple[str, ...], issue: str = "") -> QWidget:
        host = QWidget()
        layout = QHBoxLayout(host)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(4)
        layout.setAlignment(Qt.AlignCenter)
        for value in values:
            label = QLabel(value)
            label.setObjectName("StrategyLabPredictionTag")
            label.setAlignment(Qt.AlignCenter)
            layout.addWidget(label)
        return host

    def _start_generation(self) -> None:
        if self.database is None:
            self.table_notice.setText("暂无条件")
            return
        self._start_real_generation()

    def _start_real_generation(self) -> None:
        if self._generation_task is not None:
            return
        self._background_shutdown = False
        self._statistics_request_id += 1
        self._statistics_pending = None
        target = self.generation_count.currentText().strip()
        count = max(1, min(int(target) if target.isdigit() else 10, MAX_CANDIDATES))
        period = self.generation_period.currentText()
        self.generate_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self._set_run_status("生成中", "running")
        self.task_value.setText(f"生成并回测 {count} 个条件")
        self.completed_value.setText(f"0 / {count}")
        self.progress_bar.setValue(0)
        self.progress_value.setText("0%")
        self._generation_id += 1
        # Do not generate preview conditions or rebuild hundreds of table
        # widgets on the GUI thread. Keep the existing list visible while the
        # worker generates, backtests and persists the real result in one batch.
        self.current_value.setText("生成与真实回测")
        self.eta_value.setText("后台计算中")
        self.generator_notice.setText(
            "正在后台生成条件并执行真实回测；完成后刷新列表。"
        )
        task = _Phase1GenerationTask(
            self.live_workflow,
            count,
            period,
            self.condition_type.currentText(),
            self._generation_id,
        )
        self._generation_task = task
        self._generation_task_id = self._generation_id
        task.signals.completed.connect(self._on_generation_completed)
        task.signals.failed.connect(self._on_generation_failed)
        task.signals.conditions_ready.connect(self._on_generation_conditions_ready)
        QThreadPool.globalInstance().start(task)

    def _on_generation_conditions_ready(self, result: object) -> None:
        payload = dict(result) if isinstance(result, dict) else {}
        generation_id = int(payload.get("generation_id") or -1)
        if generation_id != self._generation_id:
            return
        conditions = list(payload.get("conditions") or ())
        self._generated_conditions = conditions
        self._generated_period = str(payload.get("period") or self.generation_period.currentText())
        self._generated_statistics = dict(payload.get("statistics") or {})
        self._generated_predictions = {}
        display_ids = self.lab_storage.condition_display_ids(
            condition.condition_id for condition in conditions
        )
        self._condition_rows = [
            {
                "id": condition.condition_id,
                "display_id": display_ids.get(condition.condition_id, condition.condition_id),
                "source_id": condition.condition_id,
                "name": condition.name,
                "params": dict(condition.params),
                "prediction": "",
                "prediction_issue": "",
                "status": display_status("RUNNING"),
            }
            for condition in conditions
        ]
        requested = int(payload.get("requested_count") or len(conditions))
        self.completed_value.setText(f"{len(conditions)} / {requested}")
        self.task_value.setText(f"回测与统计 {len(conditions)} 个条件")
        self.generator_notice.setText("有效新条件已筛选，正在保存预测与统计")
        self._set_run_status("回测中", "running")
        self._refresh_condition_rows()

    def _on_generation_completed(self, result: object) -> None:
        ui_started = time.perf_counter()
        payload = dict(result) if isinstance(result, dict) else {}
        generation_id = int(payload.get("generation_id") or -1)
        owns_running_task = generation_id == self._generation_task_id
        if owns_running_task:
            self._generation_task = None
            self._generation_task_id = None
        self._generation_profile.append(
            {
                "generation_id": generation_id,
                "duration_ms": payload.get("duration_ms"),
                "model_rows": len(payload.get("conditions") or ()),
            }
        )
        self._generation_profile = self._generation_profile[-16:]
        if generation_id != self._generation_id:
            if owns_running_task and not self._background_shutdown:
                self.generate_button.setEnabled(True)
                self.stop_button.setEnabled(False)
                self.eta_value.setText("已停止")
                self.generator_notice.setText("后台任务已安全结束，结果未应用")
            return
        conditions = list(payload.get("conditions") or ())
        predictions = dict(payload.get("predictions") or {})
        prediction_issue = str(payload.get("prediction_issue") or "")
        prediction_metadata = dict(payload.get("prediction_metadata") or {})
        self._generated_conditions = conditions
        self._generated_statistics = dict(payload.get("statistics") or {})
        self._generated_predictions = predictions
        self._generated_period = str(payload.get("period") or self.generation_period.currentText())
        display_ids = self.lab_storage.condition_display_ids(
            condition.condition_id for condition in conditions
        )
        self._condition_rows = []
        for condition in conditions:
            metadata = dict(prediction_metadata.get(condition.condition_id) or {})
            self._condition_rows.append({
                "id": condition.condition_id,
                "display_id": display_ids.get(condition.condition_id, condition.condition_id),
                "source_id": condition.condition_id,
                "name": condition.name,
                "params": dict(condition.params),
                "prediction": "/".join(predictions.get(condition.condition_id) or ()),
                "prediction_issue": prediction_issue,
                "prediction_generated_at": metadata.get("created_at") or "",
                "prediction_source_version": metadata.get("source_version") or "",
                "prediction_status": metadata.get("status") or (
                    "PENDING" if predictions.get(condition.condition_id) else "NOT_TRIGGERED"
                ),
                "prediction_reason": metadata.get("reason") or "",
                "prediction_state": (
                    "TRIGGERED"
                    if predictions.get(condition.condition_id)
                    else "NOT_TRIGGERED"
                ),
                "status": display_status("PASS", has_observations=bool(self._generated_statistics.get(condition.condition_id, {}).get("participation_count"))),
            })
        requested = int(payload.get("requested_count") or len(conditions))
        progress = int(100 * len(conditions) / requested) if requested else 100
        self.completed_value.setText(f"{len(conditions)} / {requested}")
        self.progress_bar.setValue(progress)
        self.progress_value.setText(f"{progress}%")
        self.current_value.setText("—")
        full = len(conditions) >= requested
        self.eta_value.setText("已完成" if full else "候选已遍历")
        discarded = int(payload.get("discarded_count") or 0)
        self.generator_notice.setText(
            f"已新增 {len(conditions)} / {requested} 条不重复且最近100期有参与的条件，跳过 {discarded} 条候选"
            + ("" if full else "；当前历史下可用的新条件不足，未补满所选数量")
        )
        self.table_notice.setText("真实回测结果已保存到策略实验库")
        invalidate = getattr(self.data_adapter, "invalidate_cache", None)
        if callable(invalidate):
            invalidate()
        self._refresh_condition_rows()
        self.data_changed.emit()
        self._set_run_status("已完成" if full else "数量不足", "complete" if full else "idle")
        self.generate_button.setEnabled(True)
        if self._generation_profile:
            self._generation_profile[-1].update(
                {
                    "ui_commit_duration_ms": (time.perf_counter() - ui_started) * 1000.0,
                    "visible_rows": sum(
                        not self.condition_table.isRowHidden(row)
                        for row in range(self.condition_table.rowCount())
                    ),
                }
            )

    def _on_generation_failed(self, generation_id: int, message: str) -> None:
        owns_running_task = generation_id == self._generation_task_id
        if owns_running_task:
            self._generation_task = None
            self._generation_task_id = None
        if generation_id != self._generation_id:
            if owns_running_task and not self._background_shutdown:
                self.generate_button.setEnabled(True)
                self.stop_button.setEnabled(False)
                self.eta_value.setText("已停止")
                self.generator_notice.setText("后台任务已安全结束，结果未应用")
            return
        self._run_timer.stop()
        self.generate_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.eta_value.setText("已失败")
        self.lab_storage.update_generated_condition_status(
            [condition.condition_id for condition in self._generated_conditions], "FAILED"
        )
        self._set_run_status("失败", "failed")
        self.generator_notice.setText(str(message) or "条件生成失败")
        self.generate_button.setEnabled(True)

    def _set_run_status(self, text: str, state: str) -> None:
        self.status_value.setText(text)
        self.status_value.setProperty("state", state)
        self.status_value.style().unpolish(self.status_value)
        self.status_value.style().polish(self.status_value)

    def _stop_generation(self) -> None:
        self._run_timer.stop()
        if self._generation_task is not None:
            self._generation_id += 1
        self.generate_button.setEnabled(self._generation_task is None)
        self.stop_button.setEnabled(False)
        self.status_value.setText("待验证")
        self.status_value.setProperty("state", "")
        self.status_value.style().unpolish(self.status_value)
        self.status_value.style().polish(self.status_value)
        if self._generation_task is None:
            self.eta_value.setText("已停止")
            self.generator_notice.setText("任务已停止")
        else:
            self.eta_value.setText("正在停止")
            self.generator_notice.setText("停止请求已记录，等待后台任务安全结束")

    def _reset_generation(self) -> None:
        self._run_timer.stop()
        self._generation_id += 1
        self._progress = 0
        self.generate_button.setEnabled(self._generation_task is None)
        self.stop_button.setEnabled(False)
        self.status_value.setText("未开始")
        self.status_value.setProperty("state", "")
        self.status_value.style().unpolish(self.status_value)
        self.status_value.style().polish(self.status_value)
        self.task_value.setText("等待开始")
        self.completed_value.setText("0 / 100")
        self.current_value.setText("—")
        self.eta_value.setText("—")
        self.progress_bar.setValue(0)
        self.progress_value.setText("0%")
        self.generator_notice.setText("等待真实生成")
        self._generated_conditions = []
        self._generated_period = ""
        self._generated_statistics = {}
        self._generated_predictions = {}

    def _show_detail(self, condition_id: str) -> None:
        condition = next((item for item in self._condition_rows if item["id"] == condition_id), None)
        if condition is None:
            stored = next(
                (item for item in self.lab_storage.list_generated_conditions() if item["condition_id"] == condition_id),
                None,
            )
            if stored is None:
                self.table_notice.setText("找不到真实条件记录")
                return
            else:
                condition = {
                    "id": stored["condition_id"],
                    "display_id": stored.get("display_id") or stored["condition_id"],
                    "name": stored["condition_name"],
                    "source_id": stored["condition_id"],
                    "status": display_status(stored.get("status")),
                    "params": stored.get("condition_params") or {},
                    "test_period": stored.get("test_period") or "最近100期",
                    "prediction_issue": stored.get("last_prediction_issue") or "",
                    "prediction": self._stored_prediction(stored),
                }
        raw_params = condition.get("params")
        if isinstance(raw_params, dict):
            from strategy_lab.rules import normalize_condition_type, normalize_prediction

            selected = raw_params.get("selected_groups") or raw_params.get("specified_groups")
            condition_type = normalize_condition_type(raw_params.get("condition_type"))
            if condition_type is None:
                params_text = "LEGACY_RULE\n未验证为 Strategy Rule V2，不参与正式排名或统计。"
            elif condition_type == "SIZE_PARITY":
                output = normalize_prediction(condition_type, raw_params.get("prediction") or selected) or "等待预测"
                type_label = "大小单双"
            else:
                output = normalize_prediction(condition_type, selected) or "等待预测"
                type_label = "双组合"
            if condition_type is not None:
                output = normalize_prediction(condition_type, raw_params.get("prediction") or selected
                                              or condition.get("prediction")) or "等待预测"
                direction_text = ""
                if "prediction_rank" in raw_params:
                    axis = {"size": "大小方向", "parity": "单双方向"}.get(
                        raw_params.get("prediction_axis"), "所属双组合")
                    direction_text = (f"方向计算：每期按四组合计数从低到高排序，"
                                      f"取第{raw_params['prediction_rank']}名的{axis}\n")
                params_text = (
                    f"条件类型：{type_label}\n"
                    f"统计周期：{condition.get('test_period') or self.generation_period.currentText()}\n"
                    f"触发条件：最小值 {raw_params.get('min_value_min', '—')}–{raw_params.get('min_value_max', '—')}\n"
                    f"{direction_text}"
                    f"预测规则：50%覆盖，预测集合包含实际组合即命中\n"
                    f"输出集合：{output}\n"
                    f"完整参数：{json.dumps(raw_params, ensure_ascii=False, sort_keys=True)}"
                )
        else:
            params_text = str(raw_params or "暂无条件参数")
        detail_page = self._ensure_detail_page()
        detail_page.set_condition(
            {
                "id": condition["id"],
                "display_id": condition.get("display_id") or condition["id"],
                "name": condition["name"],
                "params": params_text,
                "status": condition["status"],
                "prediction": condition.get("prediction") or "尚未触发",
                "source_id": condition["id"],
            }
        )
        self.detail_dialog.present()

    @staticmethod
    def _stored_prediction(stored: dict) -> str:
        if stored.get('last_prediction_status') in {'INVALID', 'UNVERIFIED'}:
            return '待核实' if stored['last_prediction_status'] == 'UNVERIFIED' else '暂不可用'
        from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage

        return StrategyLabConditionLibraryPage._prediction_from_params(
            stored.get("condition_params") or {}, stored.get("last_prediction")
        )

    def _show_home(self) -> None:
        self.page_stack.setCurrentIndex(0)
        self.route_changed.emit("home")

    def _show_library(self) -> None:
        page = self._ensure_library_page()
        # Switch immediately; the page's refresh now loads from SQLite on a
        # worker and must not hold the old page on screen during the read.
        self.page_stack.setCurrentWidget(page)
        self.route_changed.emit("library")
        page.refresh()

    def _show_generator(self) -> None:
        # Generation is owned by the unified homepage; keep the old page
        # object only as a compatibility target for persisted links.
        self._show_home()

    def _ensure_generator_page(self):
        if self.generator_page is None:
            self.generator_page = StrategyLabConditionGeneratorPage(
                parent=self.page_stack, workflow=self.live_workflow
            )
            self.generator_page.back_requested.connect(self._show_home)
            self.generator_page.detail_requested.connect(self._show_detail)
            self.generator_page.library_requested.connect(self._show_library)
            self.generator_page.backtest_requested.connect(self._show_backtest)
            self.generator_page.workflow_requested.connect(self._route_workflow)
            self.page_stack.addWidget(self.generator_page)
        return self.generator_page

    def _show_backtest(self) -> None:
        # Keep backtest navigation lightweight. The simulation workspace can
        # create hundreds of condition widgets, so initialize it only when the
        # user actually opens Simulation.
        backtest_page = self._ensure_backtest_page()
        generator = self.generator_page
        conditions = self._generated_conditions or (
            generator.generated_conditions if generator is not None else []
        ) or None
        backtest_page.configure(
            conditions=conditions,
            period=self.generation_period.currentText(),
            display_ids=self.lab_storage.condition_display_ids(
                condition.condition_id for condition in (conditions or ())
            ),
        )
        self.page_stack.setCurrentWidget(backtest_page)
        self.route_changed.emit("backtest")

    def _show_statistics(self) -> None:
        # Statistics are presented in the backtest workspace.  The separate
        # result widget remains available to older callers, but is no longer
        # a second user-facing workflow page.
        self._show_backtest()
        reveal = getattr(self._ensure_backtest_page(), "show_result_summary", None)
        if callable(reveal):
            reveal(self.backtest_page.run_result)

    def _show_library_after_save(self, _condition_id: str) -> None:
        self._show_library()

    def _route_workflow(self, target: str) -> None:
        routes = {
            "home": self._show_home,
            "generator": self._show_generator,
            "backtest": self._show_backtest,
            "statistics": self._show_statistics,
            "detail": lambda: self._show_detail("C-002"),
            "library": self._show_library,
        }
        # Removed/unknown persisted routes safely return to the lab homepage.
        routes.get(str(target), self._show_home)()

    def shutdown_background_tasks(self) -> None:
        """Invalidate page work without waiting on the GUI thread."""

        self._background_shutdown = True
        self._run_timer.stop()
        self._refresh_request_id += 1
        self._refresh_pending = False
        self._refresh_task = None
        self._generation_id += 1
        self._statistics_request_id += 1
        self._statistics_pending = None
        self._statistics_task = None
        if self.detail_dialog is not None:
            self.detail_dialog.close()
        for page in (
            self.detail_page,
            self.library_page,
            self.generator_page,
        ):
            cancel = getattr(page, "cancel_pending_tasks", None)
            if callable(cancel):
                cancel()
        if self.backtest_page is not None:
            self.backtest_page.shutdown_background_tasks()

    def closeEvent(self, event) -> None:
        self.shutdown_background_tasks()
        super().closeEvent(event)
