from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.ui.widgets import Card, PageHeader, StatCard, secondary_button
from .live_workflow import StrategyLabLiveWorkflow
from .conditions import MAX_CANDIDATES
from .sortable import configure_sortable_table
from .table_cells import table_action_button
from .lifecycle import display_status
from .recommendation import recommend_condition
from .ui_tokens import (
    PAGE_MARGIN, PAGE_TOP, PAGE_BOTTOM, CARD_SPACING, TABLE_ROW_HEIGHT,
    format_participation, format_hit, format_miss, format_accuracy,
    format_win_streak, format_loss_streak,
)


class _GenerationSignals(QObject):
    completed = Signal(object)
    failed = Signal(object)


class _GenerationTask(QRunnable):
    def __init__(self, workflow, generation_id: int, count: int, period: str, condition_type: str):
        super().__init__()
        self.workflow = workflow
        self.generation_id = int(generation_id)
        self.count = int(count)
        self.period = str(period)
        self.condition_type = str(condition_type)
        self.signals = _GenerationSignals()

    def run(self) -> None:
        try:
            payload = self.workflow.run_generation_batch(
                limit=self.count,
                period=self.period,
                condition_type=self.condition_type,
            )
            self.signals.completed.emit({**payload, "generation_id": self.generation_id})
        except Exception as exc:
            self.signals.failed.emit(
                {"generation_id": self.generation_id, "message": f"{type(exc).__name__}: {exc}"}
            )


class _CandidateRefreshSignals(QObject):
    completed = Signal(object)
    failed = Signal(object)


def _prediction_tuple(value) -> tuple[str, ...]:
    """Convert one persisted prediction payload to the page tuple shape."""

    if value is None:
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value if str(item).strip())
    text = str(value).strip()
    return (text,) if text else ()


def _persisted_current_predictions(workflow, conditions):
    """Read the current target prediction snapshot without recalculating it.

    The generator page used to call ``predict_many`` while loading.  That
    method reads the whole history and may persist a new prediction, so the
    generator and library pages could observe different target issues when a
    new draw arrived between their background tasks.  Startup recovery owns
    prediction creation; page navigation only projects the already persisted
    row for one target issue.
    """

    source = getattr(workflow, "source", None)
    storage = getattr(workflow, "storage", None)
    if source is None or storage is None:
        return {}, ""
    target_issue = ""
    try:
        status = dict(source.data_status() or {})
        latest = str(status.get("latest_issue") or "").strip()
        if latest.isdigit():
            target_issue = str(int(latest) + 1).zfill(len(latest))
    except (AttributeError, OSError, TypeError, ValueError):
        target_issue = ""
    if not target_issue:
        try:
            records = list(source.backtest_records() or ())
            target_issue = str(workflow.predictions.target_issue(records))
        except (AttributeError, OSError, TypeError, ValueError):
            return {}, ""
    try:
        rows = storage.latest_prediction_records(
            [condition.condition_id for condition in conditions],
            issue=target_issue,
            include_flagged=True,
        )
    except (AttributeError, OSError, RuntimeError, ValueError):
        return {}, target_issue
    predictions = {}
    for condition in conditions:
        row = dict(rows.get(condition.condition_id) or {})
        status = str(row.get("prediction_status") or "").upper()
        if status in {"INVALID", "UNVERIFIED"}:
            predictions[condition.condition_id] = ()
            continue
        predictions[condition.condition_id] = _prediction_tuple(row.get("prediction"))
    return predictions, target_issue


class _CandidateRefreshTask(QRunnable):
    """Load saved candidates or recalculate period statistics off the UI thread."""

    def __init__(self, workflow, request_id: int, mode: str, *, conditions=(), period: str = ""):
        super().__init__()
        self.workflow = workflow
        self.request_id = int(request_id)
        self.mode = str(mode)
        self.conditions = tuple(conditions or ())
        self.period = str(period)
        self.signals = _CandidateRefreshSignals()

    def run(self) -> None:
        try:
            if self.mode == "load":
                conditions = list(self.workflow.load_generated_conditions() or ())
                predictions, prediction_issue = (
                    _persisted_current_predictions(self.workflow, conditions)
                    if conditions
                    else ({}, "")
                )
                # Lightweight test/fallback workflows may not expose the
                # production source and storage boundary. Preserve their
                # contract without affecting the packaged runtime path.
                if conditions and not prediction_issue and not predictions:
                    predictions = dict(self.workflow.predict_many(conditions) or {})
                statistics = (
                    dict(
                        self.workflow.cached_statistics_for_conditions(
                            conditions, period=self.period
                        )
                        if hasattr(self.workflow, "cached_statistics_for_conditions")
                        else self.workflow.statistics_for_conditions(
                            conditions, period=self.period
                        )
                        or {}
                    )
                    if conditions else {}
                )
                payload = {
                    "mode": self.mode,
                    "request_id": self.request_id,
                    "conditions": conditions,
                    "predictions": predictions,
                    "prediction_issue": prediction_issue,
                    "statistics": statistics,
                    "statistics_complete": len(statistics) == len(conditions),
                    "period": self.period,
                }
            else:
                statistics = dict(
                    self.workflow.statistics_for_conditions(self.conditions, period=self.period) or {}
                )
                payload = {
                    "mode": self.mode,
                    "request_id": self.request_id,
                    "statistics": statistics,
                    "period": self.period,
                }
            self.signals.completed.emit(payload)
        except Exception as exc:
            self.signals.failed.emit({
                "mode": self.mode,
                "request_id": self.request_id,
                "period": self.period,
                "message": f"{type(exc).__name__}: {exc}",
            })


class _ProgressRing(QProgressBar):
    """Compact progress ring used by the generator status card."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRange(0, 100)
        self.setValue(0)
        self.setTextVisible(False)
        self.setFixedSize(108, 108)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bounds = self.rect().adjusted(10, 10, -10, -10)
        painter.setPen(QPen(QColor("#E1E8F0"), 8, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(bounds, 0, 360 * 16)
        progress = max(0, min(100, self.value()))
        if progress:
            painter.setPen(QPen(QColor("#1677F5"), 8, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(bounds, 90 * 16, -int(progress * 360 * 16 / 100))
        painter.setPen(QColor("#1677F5"))
        painter.setFont(self.font())
        painter.drawText(self.rect(), Qt.AlignCenter, f"{progress}%")
        painter.end()


class StrategyLabConditionGeneratorPage(QWidget):
    """Condition generation center backed by the real lab workflow."""

    back_requested = Signal()
    detail_requested = Signal(str)
    library_requested = Signal()
    backtest_requested = Signal()
    workflow_requested = Signal(str)

    PERIODS = (
        ("最近20期", 20),
        ("最近50期", 50),
        ("最近100期", 100),
        ("最近1000期", 1000),
        ("全部历史", None),
        ("更多周期", "more"),
        ("自定义", "custom"),
    )
    CANDIDATE_PAGE_SIZE = 5

    def __init__(self, parent=None, workflow=None):
        super().__init__(parent)
        self.setObjectName("StrategyLabConditionGeneratorPage")
        self.workflow = workflow or StrategyLabLiveWorkflow()
        self.generated_conditions = []
        self.generated_predictions = {}
        self.generated_prediction_issue = ""
        self.generated_statistics = {}
        self._loaded_saved_candidates = False
        self._candidate_load_request_id = 0
        self._candidate_load_active_id = None
        self._candidate_load_task = None
        self._statistics_request_id = 0
        self._statistics_active_id = None
        self._statistics_task = None
        self._statistics_pending_period = None
        self.candidate_page = 1
        self._candidate_rows = []
        self._progress = 0
        self._generation_id = 0
        self._generation_task = None
        self._generation_task_id = None
        self._background_shutdown = False
        self.generation_instrumentation = {}
        self._build_ui()
        self._apply_style()
        self._refresh_candidates()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(PAGE_MARGIN, PAGE_TOP, PAGE_MARGIN, PAGE_BOTTOM)
        root.setSpacing(CARD_SPACING)

        header_row = QHBoxLayout()
        header_row.setSpacing(12)
        header_row.addWidget(
            PageHeader("自动生成条件中心", "配置条件、执行真实回测并查看候选结果"), 1
        )
        root.addLayout(header_row)

        root.addLayout(self._build_summary_strip())

        config_status = QHBoxLayout()
        config_status.setSpacing(10)
        config_status.addWidget(self._build_config_card(), 3)
        config_status.addWidget(self._build_task_card(), 2)
        root.addLayout(config_status)
        root.addWidget(self._build_candidate_card(), 1)
        root.addWidget(self._build_pagination_bar(), 0)

        self._timer = QTimer(self)
        self._timer.setInterval(100)

    def _build_flow_strip(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("StrategyLabGeneratorFlow")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(6)
        heading = QHBoxLayout()
        title = QLabel("实验流程")
        title.setObjectName("StrategyLabFlowTitle")
        heading.addWidget(title)
        helper = QLabel("从条件生成开始，逐步进入回测、统计和结果管理")
        helper.setObjectName("StrategyLabHelper")
        heading.addWidget(helper)
        heading.addStretch()
        layout.addLayout(heading)
        steps = QHBoxLayout()
        steps.setSpacing(6)
        workflow = (
            ("01  自动生成", "generator"),
            ("02  回测中心", "backtest"),
            ("03  统计结果", "statistics"),
            ("条件预测", "library"),
        )
        for index, (label, target) in enumerate(workflow):
            step = QPushButton(label)
            step.setObjectName("StrategyLabWorkflowStep")
            step.setProperty("active", index == 0)
            step.setMinimumHeight(30)
            step.setCursor(Qt.PointingHandCursor)
            step.clicked.connect(
                lambda _checked=False, destination=target: self.workflow_requested.emit(destination)
            )
            steps.addWidget(step)
        steps.addStretch(1)
        layout.addLayout(steps)
        return panel

    def _build_summary_strip(self) -> QHBoxLayout:
        summary = QHBoxLayout()
        summary.setSpacing(10)
        self.result_count = self._summary_card(summary, "生成数量", "100", "本次实验生成的条件总数")
        self.completed_count = self._summary_card(summary, "完成数量", "0", "已完成回测的条件数量")
        self.current_condition_stat = self._summary_card(summary, "当前测试条件", "—", "正在回测的条件")
        self.result_time = self._summary_card(summary, "预计时间", "—", "预计全部完成时间")
        self.count_value = self.result_count.value_label
        return summary

    @staticmethod
    def _summary_card(layout: QHBoxLayout, title: str, value: str, hint: str) -> StatCard:
        card = StatCard(title, value, subtitle=hint, compact=True)
        card.setObjectName("StrategyLabGeneratorSummary")
        card.setFixedHeight(78)
        layout.addWidget(card, 1)
        return card

    def _build_config_card(self) -> QFrame:
        card = Card()
        card.setObjectName("StrategyLabGeneratorCard")
        layout = card.layout_body
        fields = QFormLayout()
        fields.setHorizontalSpacing(12)
        fields.setVerticalSpacing(8)
        fields.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        fields.setFormAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.condition_type = QComboBox()
        self.condition_type.setObjectName("StrategyLabControl")
        self.condition_type.addItems(("双组合", "大小单双"))
        self.condition_type.setFixedWidth(132)
        fields.addRow(self._label("条件类型"), self.condition_type)
        self.generation_count = QComboBox()
        self.generation_count.setObjectName("StrategyLabControl")
        # Keep the D4 interaction contract: users may enter a supported count
        # directly as well as choose one of the existing presets.
        self.generation_count.setEditable(True)
        self.generation_count.addItems(("10", "50", "100", "500", "1000", "5000", str(MAX_CANDIDATES)))
        self.generation_count.setCurrentText("100")
        self.generation_count.setFixedWidth(92)
        fields.addRow(self._label("生成数量"), self.generation_count)
        self.test_period = QComboBox()
        self.test_period.setObjectName("StrategyLabControl")
        self.test_period.addItems([label for label, _value in self.PERIODS])
        self.test_period.setCurrentText("最近100期")
        self.test_period.setFixedWidth(132)
        fields.addRow(self._label("测试周期"), self.test_period)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.start_button = QPushButton("开始生成")
        self.start_button.setObjectName("StrategyLabPrimary")
        self.start_button.setMinimumWidth(108)
        self.start_button.clicked.connect(self._start_generation)
        actions.addWidget(self.start_button)
        self.reset_button = QPushButton("重置")
        secondary_button(self.reset_button)
        self.reset_button.setObjectName("StrategyLabSecondary")
        self.reset_button.setMinimumWidth(108)
        self.reset_button.clicked.connect(self._reset_generation)
        actions.addWidget(self.reset_button)
        actions.addStretch()
        fields.addRow("", actions)
        layout.addLayout(fields)
        self.config_notice = QLabel("准备就绪")
        self.config_notice.setObjectName("StrategyLabHelper")
        layout.addWidget(self.config_notice)
        return card

    def _build_task_card(self) -> QFrame:
        card = Card()
        card.setObjectName("StrategyLabGeneratorCard")
        layout = card.layout_body
        heading = QHBoxLayout()
        self.status_value = QLabel("未开始")
        self.status_value.setObjectName("StrategyLabStatusBadge")
        heading.addStretch()
        status_dot = QLabel("●")
        status_dot.setObjectName("StrategyLabStatusDot")
        heading.addWidget(status_dot)
        heading.addWidget(self.status_value)
        layout.addLayout(heading)

        body = QHBoxLayout()
        self.progress_bar = _ProgressRing()
        self.progress_bar.setObjectName("StrategyLabProgress")
        body.addWidget(self.progress_bar, 0, Qt.AlignCenter)
        metrics = QVBoxLayout()
        metrics.setSpacing(8)
        metrics_top = QHBoxLayout()
        metrics_bottom = QHBoxLayout()
        self.task_value = self._metric(metrics_top, "当前任务", "等待开始")
        self.completed_value = self._metric(metrics_top, "完成数量", "0 / 100")
        self.current_value = self._metric(metrics_bottom, "当前测试条件", "—")
        self.eta_value = self._metric(metrics_bottom, "预计时间", "—")
        metrics.addLayout(metrics_top)
        metrics.addLayout(metrics_bottom)
        body.addLayout(metrics, 1)
        layout.addLayout(body)

        footer = QHBoxLayout()
        footer.addStretch()
        self.stop_button = QPushButton("停止")
        secondary_button(self.stop_button)
        self.stop_button.setObjectName("StrategyLabSecondary")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self._stop_generation)
        footer.addWidget(self.stop_button)
        layout.addLayout(footer)
        self.progress_value = QLabel("总体进度")
        self.progress_value.setObjectName("StrategyLabProgressValue")
        self.progress_value.setVisible(False)
        layout.addWidget(self.progress_value)
        return card

    def _build_result_card(self) -> QFrame:
        """Compatibility hook retained for callers from the first UI phase."""
        card = QFrame()
        card.setObjectName("StrategyLabGeneratorResultCompat")
        return card

    def _build_candidate_card(self) -> QFrame:
        card = Card("条件列表", "")
        card.setObjectName("StrategyLabGeneratorCard")
        layout = card.layout_body

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        toolbar.addWidget(self._label("回测周期"))
        self.period_selector = QComboBox()
        self.period_selector.setObjectName("StrategyLabControl")
        self.period_selector.addItems([label for label, _value in self.PERIODS])
        self.period_selector.setCurrentText("最近100期")
        self.period_selector.setFixedWidth(132)
        self.period_selector.currentTextChanged.connect(self._period_selector_changed)
        self.test_period.currentTextChanged.connect(self._sync_period_selector)
        toolbar.addWidget(self.period_selector)
        self.period_hint = QLabel("当前周期：最近100期")
        self.period_hint.setObjectName("StrategyLabHelper")
        toolbar.addWidget(self.period_hint)
        toolbar.addStretch()
        self.search_input = QLineEdit()
        self.search_input.setObjectName("StrategyLabSearch")
        self.search_input.setPlaceholderText("搜索条件编号或状态...")
        self.search_input.setFixedWidth(190)
        self.search_input.textChanged.connect(self._refresh_candidates)
        toolbar.addWidget(self.search_input)
        self.save_button = QPushButton("保存条件")
        secondary_button(self.save_button)
        self.save_button.setObjectName("StrategyLabSecondary")
        self.save_button.clicked.connect(self._save_generation)
        toolbar.addWidget(self.save_button)
        self.view_library_button = QPushButton("条件预测")
        self.view_library_button.setObjectName("StrategyLabPrimary")
        self.view_library_button.clicked.connect(self.library_requested.emit)
        toolbar.addWidget(self.view_library_button)
        layout.addLayout(toolbar)

        self.result_status = QLabel("真实历史：只读 · 等待生成条件")
        self.result_status.setObjectName("StrategyLabHelper")
        self.table_notice = self.result_status
        layout.addWidget(self.result_status)

        self.backtest_button = QPushButton("进入回测")
        secondary_button(self.backtest_button)
        self.backtest_button.setObjectName("StrategyLabSecondary")
        self.backtest_button.setToolTip("进入回测中心，查看当前条件的真实回测")
        self.backtest_button.clicked.connect(self.backtest_requested.emit)
        toolbar.addWidget(self.backtest_button)

        self.candidate_table = QTableWidget(0, 8)
        self.candidate_table.setObjectName("StrategyLabGeneratorTable")
        self.candidate_table.setToolTip("统计数字按当前周期实时计算。")
        self.candidate_table.setHorizontalHeaderLabels(
            ("条件编号", "状态", "参与次数", "命中次数", "错误次数", "准确率", "下一期预测", "操作")
        )
        self.candidate_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.candidate_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.candidate_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.candidate_table.verticalHeader().setVisible(False)
        self.candidate_table.setAlternatingRowColors(False)
        self.candidate_table.setShowGrid(False)
        self.candidate_table.setFrameShape(QFrame.NoFrame)
        self.candidate_table.setMinimumHeight(250)
        self.candidate_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        header = self.candidate_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignCenter)
        header.setHighlightSections(False)
        header.setMinimumSectionSize(58)
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 88)
        header.setSectionResizeMode(7, QHeaderView.Fixed)
        header.resizeSection(7, 96)
        self.candidate_sort = configure_sortable_table(
            self.candidate_table,
            (0, 1, 2, 3, 4, 5, 6),
            identity_column=0,
        )
        layout.addWidget(self.candidate_table, 1)

        return card

    def _build_pagination_bar(self) -> QWidget:
        """Keep the pagination below the table, matching the omission page."""
        bar = QWidget()
        bar.setObjectName("StrategyLabPaginationBar")
        bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        footer = QHBoxLayout(bar)
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)
        footer.addStretch()
        self.result_total = QLabel("共 0 条")
        self.result_total.setObjectName("StrategyLabHelper")
        self.result_total.setVisible(False)
        self.candidate_previous = QPushButton("上一页")
        self.candidate_previous.setObjectName("OmissionPageButton")
        self.candidate_previous.setMinimumWidth(84)
        self.candidate_previous.clicked.connect(
            lambda: self._set_candidate_page(self.candidate_page - 1)
        )
        footer.addWidget(self.candidate_previous)
        self.candidate_page_label = QLabel("第 1 / 1 页 · 共 0 条")
        self.candidate_page_label.setObjectName("Muted")
        self.candidate_page_label.setAlignment(Qt.AlignCenter)
        self.candidate_page_label.setMinimumWidth(190)
        footer.addWidget(self.candidate_page_label)
        self.candidate_next = QPushButton("下一页")
        self.candidate_next.setObjectName("OmissionPageButton")
        self.candidate_next.setMinimumWidth(84)
        self.candidate_next.clicked.connect(
            lambda: self._set_candidate_page(self.candidate_page + 1)
        )
        footer.addWidget(self.candidate_next)
        # Compatibility alias for callers that only check the presence of the
        # old pagination collection.
        self.page_buttons = [self.candidate_previous, self.candidate_next]
        footer.addStretch()
        return bar

    @staticmethod
    def _label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("StrategyLabFieldLabel")
        return label

    @staticmethod
    def _metric(layout: QHBoxLayout, title: str, value: str) -> QLabel:
        wrapper = QFrame()
        wrapper.setObjectName("StrategyLabGeneratorMetric")
        body = QVBoxLayout(wrapper)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(2)
        caption = QLabel(title)
        caption.setObjectName("StrategyLabMetricLabel")
        result = QLabel(value)
        result.setObjectName("StrategyLabMetricValue")
        body.addWidget(caption)
        body.addWidget(result)
        layout.addWidget(wrapper, 1)
        return result

    def _period_selector_changed(self, value: str) -> None:
        self.period_hint.setText(f"当前周期：{value}")
        if self.test_period.currentText() != value:
            self.test_period.blockSignals(True)
            self.test_period.setCurrentText(value)
            self.test_period.blockSignals(False)
        if self.generated_conditions:
            self.table_notice.setText(f"正在后台计算{value}统计，当前列表暂时保留…")
            self._request_candidate_statistics(value)

    def _request_candidate_statistics(self, period: str) -> None:
        if not self.generated_conditions:
            return
        self._statistics_request_id += 1
        request_id = self._statistics_request_id
        if self._statistics_task is not None:
            self._statistics_pending_period = str(period)
            return
        task = _CandidateRefreshTask(
            self.workflow,
            request_id,
            "statistics",
            conditions=tuple(self.generated_conditions),
            period=str(period),
        )
        self._statistics_task = task
        self._statistics_active_id = request_id
        task.signals.completed.connect(self._candidate_refresh_completed)
        task.signals.failed.connect(self._candidate_refresh_failed)
        QThreadPool.globalInstance().start(task)

    def _load_saved_candidates_async(self) -> None:
        if self._candidate_load_task is not None:
            return
        self._loaded_saved_candidates = True
        self._candidate_load_request_id += 1
        task = _CandidateRefreshTask(
            self.workflow,
            self._candidate_load_request_id,
            "load",
            period=self.period_selector.currentText(),
        )
        self._candidate_load_task = task
        self._candidate_load_active_id = self._candidate_load_request_id
        task.signals.completed.connect(self._candidate_refresh_completed)
        task.signals.failed.connect(self._candidate_refresh_failed)
        QThreadPool.globalInstance().start(task)

    def _candidate_refresh_completed(self, payload: dict) -> None:
        mode = str(payload.get("mode") or "")
        request_id = int(payload.get("request_id") or -1)
        if mode == "load":
            if request_id != self._candidate_load_active_id:
                return
            self._candidate_load_task = None
            self._candidate_load_active_id = None
            if request_id != self._candidate_load_request_id or self.generated_conditions:
                return
            self.generated_conditions = list(payload.get("conditions") or ())
            self.generated_predictions = dict(payload.get("predictions") or {})
            self.generated_prediction_issue = str(payload.get("prediction_issue") or "")
            self.generated_statistics = dict(payload.get("statistics") or {})
            self._refresh_candidates()
            if not bool(payload.get("statistics_complete")) and self.generated_conditions:
                self.table_notice.setText("条件列表已显示，正在后台补齐历史统计…")
                # Let Qt paint the first page before starting the expensive
                # cache warm-up.  This removes the blank-page perception on
                # navigation while preserving the canonical calculations.
                QTimer.singleShot(
                    0,
                    lambda: self._request_candidate_statistics(
                        self.period_selector.currentText()
                    ),
                )
            return
        if request_id != self._statistics_active_id:
            return
        self._statistics_task = None
        self._statistics_active_id = None
        if request_id == self._statistics_request_id:
            self.generated_statistics = dict(payload.get("statistics") or {})
            self._refresh_candidates()
            self.table_notice.setText(
                f"真实历史统计已更新：{payload.get('period') or self.period_selector.currentText()}"
            )
        pending = self._statistics_pending_period
        self._statistics_pending_period = None
        if pending is not None and pending != payload.get("period"):
            self._request_candidate_statistics(pending)

    def _candidate_refresh_failed(self, payload: dict) -> None:
        mode = str(payload.get("mode") or "")
        request_id = int(payload.get("request_id") or -1)
        if mode == "load":
            if request_id != self._candidate_load_active_id:
                return
            self._candidate_load_task = None
            self._candidate_load_active_id = None
            if request_id == self._candidate_load_request_id:
                self.result_status.setText(
                    f"已保存条件读取失败：{payload.get('message') or '未知错误'}"
                )
            return
        if request_id != self._statistics_active_id:
            return
        self._statistics_task = None
        self._statistics_active_id = None
        if request_id == self._statistics_request_id:
            self.table_notice.setText(
                f"后台统计失败：{payload.get('message') or '未知错误'}；保留上次结果"
            )
        pending = self._statistics_pending_period
        self._statistics_pending_period = None
        if pending is not None and pending != payload.get("period"):
            self._request_candidate_statistics(pending)

    def _sync_period_selector(self, value: str) -> None:
        if self.period_selector.currentText() != value:
            self.period_selector.blockSignals(True)
            self.period_selector.setCurrentText(value)
            self.period_selector.blockSignals(False)
        self.period_hint.setText(f"当前周期：{value}")

    def _start_generation(self) -> None:
        if self._generation_task is not None:
            return
        self._background_shutdown = False
        target = self.generation_count.currentText().strip()
        count = max(1, min(int(target) if target.isdigit() else 100, MAX_CANDIDATES))
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self._set_status("运行中", "running")
        self.task_value.setText(f"生成{count}个真实条件")
        self.result_count.set_value(str(count))
        self.completed_count.set_value("0")
        self.completed_value.setText(f"0 / {count}")
        self.progress_bar.setValue(0)
        self.progress_value.setText("0%")
        self.current_condition_stat.set_value("—")
        self.result_time.set_value("—")
        self._generation_id += 1
        task = _GenerationTask(
            self.workflow,
            self._generation_id,
            count,
            self.test_period.currentText(),
            self.condition_type.currentText(),
        )
        self._generation_task = task
        self._generation_task_id = self._generation_id
        task.signals.completed.connect(self._generation_completed)
        task.signals.failed.connect(self._generation_failed)
        QThreadPool.globalInstance().start(task)

    def _generation_completed(self, payload: dict) -> None:
        generation_id = int(payload.get("generation_id") or -1)
        owns_running_task = generation_id == self._generation_task_id
        if owns_running_task:
            self._generation_task = None
            self._generation_task_id = None
        if generation_id != self._generation_id:
            if owns_running_task and not self._background_shutdown:
                self.start_button.setEnabled(True)
                self.stop_button.setEnabled(False)
                self.config_notice.setText("后台任务已安全结束，结果未应用")
            return
        self.generated_conditions = list(payload.get("conditions") or ())
        self.generated_predictions = dict(payload.get("predictions") or {})
        self.generated_prediction_issue = str(payload.get("prediction_issue") or "")
        self.generated_statistics = dict(payload.get("statistics") or {})
        self.generation_instrumentation = dict(payload.get("instrumentation") or {})
        self._progress = 100
        self.progress_bar.setValue(100)
        self.progress_value.setText("100%")
        count = max(1, len(self.generated_conditions))
        self.completed_value.setText(f"{count} / {count}")
        self.completed_count.set_value(str(count))
        self.current_value.setText("—")
        self.current_condition_stat.set_value("—")
        self.eta_value.setText("已完成")
        self.result_status.setText("真实条件生成与回测完成，结果已保存到策略实验库")
        self.result_time.set_value(datetime.now().strftime("%Y-%m-%d %H:%M"))
        self.config_notice.setText("真实生成完成，未写入正式数据")
        self._refresh_candidates()
        self._set_status("已完成", "complete")
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)

    def _generation_failed(self, payload: dict) -> None:
        generation_id = int(payload.get("generation_id") or -1)
        owns_running_task = generation_id == self._generation_task_id
        if owns_running_task:
            self._generation_task = None
            self._generation_task_id = None
        if generation_id != self._generation_id:
            if owns_running_task and not self._background_shutdown:
                self.start_button.setEnabled(True)
                self.stop_button.setEnabled(False)
                self.config_notice.setText("后台任务已安全结束，结果未应用")
            return
        self._set_status("失败", "failed")
        self.config_notice.setText(str(payload.get("message") or "条件生成失败"))
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)

    def _advance_generation(self) -> None:
        self._progress = min(100, self._progress + 15)
        target = self.count_value.text()
        number = max(1, int(int(target) * self._progress / 100)) if target.isdigit() else self._progress
        self.progress_bar.setValue(self._progress)
        self.progress_value.setText(f"{self._progress}%")
        self.completed_value.setText(f"{number} / {target}")
        self.completed_count.set_value(f"{number} / {target}")
        self.current_value.setText(f"条件{number:03d}")
        self.current_condition_stat.set_value(f"条件{number:03d}")
        if self._progress >= 100:
            self._timer.stop()
            self.start_button.setEnabled(True)
            self.stop_button.setEnabled(False)
            self.status_value.setText("已完成")
            self.status_value.setProperty("state", "complete")
            self.status_value.style().unpolish(self.status_value)
            self.status_value.style().polish(self.status_value)
            self.eta_value.setText("已完成")
            self.result_status.setText("生成完成，可查看候选条件")
            self.result_time.set_value(datetime.now().strftime("%Y-%m-%d %H:%M"))
            self.config_notice.setText("生成完成")

    def _stop_generation(self) -> None:
        self._timer.stop()
        if self._generation_task is not None:
            self._generation_id += 1
        self.start_button.setEnabled(self._generation_task is None)
        self.stop_button.setEnabled(False)
        self.status_value.setText("未开始")
        self.status_value.setProperty("state", "")
        self.status_value.style().unpolish(self.status_value)
        self.status_value.style().polish(self.status_value)
        self.config_notice.setText(
            "任务已停止"
            if self._generation_task is None
            else "停止请求已记录，等待后台任务安全结束"
        )

    def closeEvent(self, event) -> None:
        self.cancel_pending_tasks()
        super().closeEvent(event)

    def cancel_pending_tasks(self) -> None:
        self._background_shutdown = True
        self._timer.stop()
        self._generation_id += 1
        self._candidate_load_request_id += 1
        self._candidate_load_active_id = None
        self._candidate_load_task = None
        self._statistics_request_id += 1
        self._statistics_active_id = None
        self._statistics_task = None
        self._statistics_pending_period = None

    def _reset_generation(self) -> None:
        self._timer.stop()
        self._progress = 0
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.status_value.setText("未开始")
        self.status_value.setProperty("state", "")
        self.status_value.style().unpolish(self.status_value)
        self.status_value.style().polish(self.status_value)
        self.task_value.setText("等待开始")
        self.completed_value.setText("0 / 100")
        self.completed_count.set_value("0")
        self.current_value.setText("—")
        self.eta_value.setText("—")
        self.current_condition_stat.set_value("—")
        self.progress_bar.setValue(0)
        self.progress_value.setText("0%")
        self.result_status.setText("等待任务完成")
        self.result_count.set_value("100")
        self.result_time.set_value("--")
        self.config_notice.setText("准备就绪")
        self.generated_conditions = []
        self.generated_predictions = {}
        self.generated_prediction_issue = ""
        self.generated_statistics = {}
        self._refresh_candidates()

    def _save_generation(self) -> None:
        if self.generated_conditions:
            self.result_status.setText("候选条件已保存到独立策略实验库")
        else:
            self.result_status.setText("尚未生成条件")

    def _refresh_candidates(self) -> None:
        # Loading saved conditions can require prediction/statistics work over
        # the real history. Never do that synchronously in a navigation or UI
        # event handler.
        if not self.generated_conditions and not self._loaded_saved_candidates:
            self._load_saved_candidates_async()
        actual_rows = []
        conditions_by_id = {item.condition_id: item for item in self.generated_conditions}
        try:
            display_ids = self.workflow.storage.condition_display_ids(conditions_by_id)
        except (AttributeError, OSError, RuntimeError):
            display_ids = {condition_id: condition_id for condition_id in conditions_by_id}
        if self.generated_conditions:
            for condition in self.generated_conditions:
                stats = self.generated_statistics.get(condition.condition_id, {})
                participation = stats.get("participation_count")
                hits = stats.get("hit_count")
                misses = stats.get("miss_count")
                accuracy = stats.get("accuracy")
                recommendation = recommend_condition(
                    dict(condition.params), participation, hits
                )
                recommendation_label = recommendation.label
                actual_rows.append(
                    (
                        display_ids.get(condition.condition_id, condition.condition_id),
                        recommendation_label,
                        format_participation(participation),
                        format_hit(hits),
                        format_miss(misses),
                        format_accuracy(accuracy, participation),
                        " / ".join(self.generated_predictions.get(condition.condition_id) or ()) or "未触发",
                        condition.condition_id,
                    )
                )
        else:
            actual_rows = []

        query = self.search_input.text().strip().lower() if hasattr(self, "search_input") else ""
        rows = [
            value
            for value in actual_rows
            if not query or any(query in str(value[index]).lower() for index in (0, 1, 6, 7))
        ]
        self._candidate_rows = rows
        page_count = self._candidate_page_count()
        self.candidate_page = max(1, min(self.candidate_page, page_count))
        first = (self.candidate_page - 1) * self.CANDIDATE_PAGE_SIZE
        page_rows = rows[first:first + self.CANDIDATE_PAGE_SIZE]
        self.candidate_sort.begin_refresh()
        self.candidate_table.clearContents()
        self.candidate_table.setRowCount(len(page_rows))
        for row, values in enumerate(page_rows):
            self.candidate_table.setRowHeight(row, TABLE_ROW_HEIGHT)
            for column, value in enumerate(values[:7]):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setToolTip(values[9])
                    item.setData(Qt.UserRole, values[9])
                item.setTextAlignment(Qt.AlignCenter)
                if column == 1:
                    color = {
                        "跟随候选": "#16834B",
                        "反向候选": "#B35A00",
                        "观察中（样本不足）": "#52647A",
                        "观察中（暂无样本）": "#52647A",
                        "观察中（待观察）": "#52647A",
                    }.get(value, "#52647A")
                    item.setForeground(QBrush(QColor(color)))
                    condition_id = str(values[9])
                    stats = self.generated_statistics.get(condition_id, {})
                    recommendation = recommend_condition(
                        next(
                            (dict(item.params) for item in self.generated_conditions
                             if item.condition_id == condition_id),
                            {},
                        ),
                        stats.get("participation_count"),
                        stats.get("hit_count"),
                    )
                    item.setToolTip(
                        f"{recommendation.reason}；基准 {recommendation.baseline:.0f}%；"
                        f"调整后 {recommendation.adjusted_accuracy:.2f}%"
                        if recommendation.adjusted_accuracy is not None
                        else recommendation.reason
                    )
                self.candidate_table.setItem(row, column, item)
            detail = table_action_button(
                "查看详情", object_name="StrategyLabDetailButton", color="#1677F5"
            )
            detail.setMinimumHeight(28)
            detail.clicked.connect(
                lambda _checked=False, condition_id=values[9]: self.detail_requested.emit(condition_id)
            )
            self.candidate_table.setCellWidget(row, 7, detail)
        self.result_total.setText(f"共 {len(rows)} 条")
        recommendation_counts: dict[str, int] = {}
        for value in rows:
            label = str(value[1])
            recommendation_counts[label] = recommendation_counts.get(label, 0) + 1
        if rows and not self._generation_task:
            summary = " · ".join(
                f"{label} {count}" for label, count in recommendation_counts.items()
            )
            self.result_status.setText(
                f"推荐状态：{summary}；所有条件保留，后续开奖后自动重新评估"
            )
        self.candidate_page_label.setText(
            f"第 {self.candidate_page} / {page_count} 页 · 共 {len(rows)} 条"
        )
        self.candidate_previous.setEnabled(self.candidate_page > 1)
        self.candidate_next.setEnabled(self.candidate_page < page_count)
        self.candidate_sort.complete_refresh()

    def _candidate_page_count(self) -> int:
        return max(1, (len(self._candidate_rows) + self.CANDIDATE_PAGE_SIZE - 1) // self.CANDIDATE_PAGE_SIZE)

    def _set_candidate_page(self, page: int) -> None:
        self.candidate_page = max(1, min(int(page), self._candidate_page_count()))
        self._refresh_candidates()

    def _page_requested(self, page: str) -> None:
        """Compatibility hook for older callers of the pagination controls."""
        try:
            self._set_candidate_page(int(page))
        except (TypeError, ValueError):
            self.result_status.setText("分页按钮已切换为上一页 / 下一页")

    def _set_status(self, text: str, state: str) -> None:
        self.status_value.setText(text)
        self.status_value.setProperty("state", state)
        self.status_value.style().unpolish(self.status_value)
        self.status_value.style().polish(self.status_value)

    def _apply_style(self) -> None:
        self.setStyleSheet(
            "QWidget#StrategyLabConditionGeneratorPage{background:#FFFFFF;color:#172033;}"
            "QWidget#StrategyLabPaginationBar{background:#FFFFFF;}"
            "QFrame#StrategyLabGeneratorFlow,QFrame#StrategyLabGeneratorCard{background:#FFFFFF;border:1px solid #E1EAF3;border-radius:7px;}"
            "QFrame#StrategyLabGeneratorSummary{background:#FFFFFF;border:1px solid #E6EDF5;border-radius:7px;}"
            "QLabel#CardTitle,QLabel#CardSubtitle{background:transparent;border:0;}"
            "QLabel#PageHeaderTitle,QLabel#PageHeaderSubtitle{background:transparent;border:0;}"
            "QFrame#StrategyLabGeneratorSummary QLabel{background:transparent;border:0;}"
            "QLabel#StrategyLabFlowTitle{background:transparent;color:#172033;font-size:13px;font-weight:700;}"
            "QLabel#StrategyLabHelper{background:transparent;color:#7D8CA1;font-size:11px;}"
            "QLabel#StrategyLabFieldLabel,QLabel#StrategyLabMetricLabel{background:transparent;color:#687A91;font-size:11px;font-weight:600;}"
            "QLabel#StrategyLabMetricValue{background:transparent;color:#172033;font-size:13px;font-weight:600;}"
            "QPushButton#StrategyLabWorkflowStep{background:#FFFFFF;color:#52647A;border:1px solid #CAD8E7;border-radius:5px;padding:4px 10px;font-size:11px;}"
            "QPushButton#StrategyLabWorkflowStep:hover{background:#F5F9FD;color:#1769C2;border-color:#9CC6F7;}"
            "QPushButton#StrategyLabWorkflowStep[active='true']{background:#EAF3FF;color:#1769C2;border-color:#B8D8F7;font-weight:700;}"
            "QComboBox#StrategyLabControl,QLineEdit#StrategyLabSearch{background:#FFFFFF;color:#172033;border:1px solid #CBD8E6;border-radius:5px;padding:0 9px;min-height:32px;font-size:12px;}"
            "QComboBox#StrategyLabControl:hover,QLineEdit#StrategyLabSearch:focus{border-color:#1677F5;}"
            "QComboBox#StrategyLabControl QLineEdit{background:#FFFFFF;color:#172033;}"
            "QPushButton#StrategyLabPrimary{background:#1677F5;color:#FFFFFF;border:1px solid #1677F5;border-radius:5px;padding:0 13px;min-height:32px;font-size:12px;font-weight:600;}"
            "QPushButton#StrategyLabPrimary:hover{background:#0F65D3;border-color:#0F65D3;}"
            "QPushButton#StrategyLabSecondary{background:#FFFFFF;color:#52647A;border:1px solid #CAD8E7;border-radius:5px;padding:0 12px;min-height:32px;font-size:12px;}"
            "QPushButton#StrategyLabSecondary:hover{background:#F1F7FF;border-color:#9CC6F7;color:#1769C2;}"
            "QPushButton#StrategyLabSecondary:disabled{background:#F7F9FC;color:#A0AAB8;border-color:#E3EAF2;}"
            "QLabel#StrategyLabStatusBadge{background:#F1F5F9;color:#52647A;border:0;border-radius:8px;padding:3px 8px;font-size:11px;font-weight:600;}"
            "QLabel#StrategyLabStatusBadge[state='running']{background:#EAF3FF;color:#1769C2;}"
            "QLabel#StrategyLabStatusBadge[state='complete']{background:#EAF8F1;color:#16834B;}"
            "QLabel#StrategyLabStatusBadge[state='failed']{background:#FFF1F2;color:#B42318;}"
            "QLabel#StrategyLabStatusDot{background:transparent;color:#12B76A;font-size:12px;}"
            "QFrame#StrategyLabGeneratorMetric{background:transparent;border-bottom:1px solid #E9EFF5;padding-bottom:3px;}"
            "QLabel#StrategyLabProgressValue{background:transparent;color:#1677F5;font-size:11px;font-weight:600;}"
            "QTableWidget#StrategyLabGeneratorTable{background:#FFFFFF;color:#172033;border:1px solid #E1EAF3;border-radius:5px;gridline-color:transparent;alternate-background-color:#FBFCFE;font-size:11px;}"
            "QTableWidget#StrategyLabGeneratorTable QHeaderView{background:#F8FAFD;border:0;}"
            "QTableWidget#StrategyLabGeneratorTable QHeaderView::section{background:#F8FAFD;color:#63758C;border:0;border-bottom:1px solid #DFE8F1;padding:6px 4px;font-size:11px;font-weight:600;}"
            "QTableWidget#StrategyLabGeneratorTable::item{padding:5px 4px;border-bottom:1px solid #EDF2F7;}"
            "QTableWidget#StrategyLabGeneratorTable::item:selected{background:#EAF3FF;color:#172033;}"
            "QPushButton#StrategyLabDetailButton{background:transparent;color:#1677F5;border:0;padding:3px 5px;font-size:11px;font-weight:600;}"
            "QPushButton#StrategyLabDetailButton:hover{background:#EEF6FF;border-radius:4px;}"
        )


__all__ = ["StrategyLabConditionGeneratorPage"]
