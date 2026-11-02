from __future__ import annotations

from datetime import datetime
import csv
import logging
import time

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.ui.widgets import Card, PageHeader, secondary_button

from .live_workflow import StrategyLabLiveWorkflow
from .sortable import configure_sortable_table, set_sort_value
from .table_cells import table_action_button
from .ui_tokens import (
    PAGE_MARGIN, PAGE_TOP, PAGE_BOTTOM, CARD_SPACING, TABLE_ROW_HEIGHT,
    format_participation, format_hit, format_miss, format_accuracy,
    format_win_streak, format_loss_streak,
)


_SIMULATION_POOL = QThreadPool()
_SIMULATION_POOL.setMaxThreadCount(1)
LOGGER = logging.getLogger(__name__)


class _SimulationSignals(QObject):
    completed = Signal(int, object)
    failed = Signal(int, str)


class _SimulationTask(QRunnable):
    """Run historical simulation away from the GUI thread."""

    def __init__(self, workflow, conditions, period: str, request_id: int):
        super().__init__()
        self.setAutoDelete(True)
        self.workflow = workflow
        self.conditions = list(conditions)
        self.period = str(period)
        self.request_id = int(request_id)
        self.signals = _SimulationSignals()
        self.requested_at = time.perf_counter()
        self.worker_started_at = 0.0
        self.worker_finished_at = 0.0

    def run(self) -> None:
        self.worker_started_at = time.perf_counter()
        try:
            result = self.workflow.simulate(self.conditions, period=self.period)
            self.worker_finished_at = time.perf_counter()
            self.signals.completed.emit(self.request_id, result)
        except Exception as exc:
            self.worker_finished_at = time.perf_counter()
            try:
                self.signals.failed.emit(
                    self.request_id, str(exc) or "模拟失败"
                )
            except RuntimeError:
                return


class _SimulationMetricCard(QFrame):
    """Compact metric card used only for the simulation page presentation."""

    def __init__(self, title: str, icon: str, tone: str, parent=None):
        super().__init__(parent)
        self.setObjectName("StrategyLabSimulationMetric")
        self.setProperty("tone", tone)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(5)

        heading = QHBoxLayout()
        heading.setSpacing(9)
        icon_label = QLabel(icon)
        icon_label.setObjectName("StrategyLabSimulationMetricIcon")
        icon_label.setAlignment(Qt.AlignCenter)
        icon_label.setFixedSize(38, 38)
        heading.addWidget(icon_label)
        title_label = QLabel(title)
        title_label.setObjectName("StrategyLabSimulationMetricTitle")
        heading.addWidget(title_label)
        heading.addStretch()
        layout.addLayout(heading)

        self.value_label = QLabel("—")
        self.value_label.setObjectName("StrategyLabSimulationMetricValue")
        layout.addWidget(self.value_label)

        self.bar = QFrame()
        self.bar.setObjectName("StrategyLabSimulationMetricBar")
        self.bar.setProperty("tone", tone)
        self.bar.setFixedHeight(8)
        layout.addWidget(self.bar)

    def set_value(self, value: object) -> None:
        self.value_label.setText(str(value))


class StrategyLabSimulationPage(QWidget):
    """Simulation-only page; it never places bets or writes production data."""

    back_requested = Signal()
    MAX_VISIBLE_RECORDS = 200
    PERIODS = ("最近20期", "最近50期", "最近100期", "最近1000期", "全部历史")

    def __init__(self, parent=None, workflow=None):
        super().__init__(parent)
        self.setObjectName("StrategyLabSimulationPage")
        self.workflow = workflow or StrategyLabLiveWorkflow()
        self.conditions = {}
        self.condition_display_ids: dict[str, str] = {}
        self._selected_ids: list[str] = []
        self._simulation_records: list[dict] = []
        self._simulation_task: _SimulationTask | None = None
        self._simulation_task_id: int | None = None
        self._simulation_request_id = 0
        self._simulation_period = "最近100期"
        self._simulation_shutdown = False
        self.last_run_timing: dict[str, float] = {}
        self._build_ui()
        self._apply_style()
        self.set_conditions([])

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(PAGE_MARGIN, PAGE_TOP, PAGE_MARGIN, PAGE_BOTTOM)
        root.setSpacing(CARD_SPACING)

        header = QHBoxLayout()
        header.setSizeConstraint(QHBoxLayout.SetFixedSize)
        header.addWidget(PageHeader("模拟测试", "仅使用历史数据计算，不涉及真实交易"), 1)
        root.addLayout(header)

        root.addWidget(self._build_model_card())

        metrics = QHBoxLayout()
        metrics.setSpacing(12)
        self.stat_cards = {}
        metric_specs = (
            ("samples", "测试次数", "▤", "blue"),
            ("hits", "命中", "◎", "green"),
            ("errors", "错误", "×", "red"),
            ("accuracy", "准确率", "◔", "purple"),
            ("max_win", "连中", "↗", "amber"),
            ("max_loss", "连错", "↘", "slate"),
        )
        for key, title, icon, tone in metric_specs:
            metric = _SimulationMetricCard(title, icon, tone)
            metrics.addWidget(metric, 1)
            self.stat_cards[key] = metric
        root.addLayout(metrics)

        root.addWidget(self._build_history_card(), 1)
        root.addStretch(1)

    def _build_model_card(self) -> QFrame:
        card = Card()
        card.setObjectName("StrategyLabSimulationCard")
        card.layout_body.addWidget(
            self._section_header("◈", "模型参数", "选择条件和测试周期，运行模拟测试")
        )

        condition_row = QFrame()
        condition_row.setObjectName("StrategyLabSimulationFieldRow")
        condition_layout = QHBoxLayout(condition_row)
        condition_layout.setContentsMargins(14, 10, 14, 10)
        condition_layout.setSpacing(12)
        condition_label = QLabel("条件")
        condition_label.setObjectName("StrategyLabSimulationFieldLabel")
        condition_label.setFixedWidth(110)
        condition_layout.addWidget(condition_label, 0, Qt.AlignTop)

        condition_body = QVBoxLayout()
        condition_body.setContentsMargins(0, 0, 0, 0)
        condition_body.setSpacing(8)
        chips_line = QHBoxLayout()
        chips_line.setContentsMargins(0, 0, 0, 0)
        chips_line.setSpacing(8)
        self.condition_chip_layout = chips_line
        self.add_condition_button = QPushButton("＋  添加条件")
        self.add_condition_button.setObjectName("StrategyLabSimulationAdd")
        self.add_condition_button.setMinimumWidth(132)
        self.add_condition_button.clicked.connect(self._add_selected_condition)
        chips_line.addStretch()
        chips_line.addWidget(self.add_condition_button)
        condition_body.addLayout(chips_line)

        self.condition_selector = QComboBox()
        self.condition_selector.setObjectName("StrategyLabSimulationControl")
        self.condition_selector.setMinimumHeight(34)
        condition_body.addWidget(self.condition_selector)
        condition_layout.addLayout(condition_body, 1)
        card.layout_body.addWidget(condition_row)

        period_row = QFrame()
        period_row.setObjectName("StrategyLabSimulationFieldRow")
        period_layout = QHBoxLayout(period_row)
        period_layout.setContentsMargins(14, 10, 14, 10)
        period_layout.setSpacing(12)
        period_label = QLabel("测试周期")
        period_label.setObjectName("StrategyLabSimulationFieldLabel")
        period_label.setFixedWidth(110)
        period_layout.addWidget(period_label)
        self.period_selector = QComboBox()
        self.period_selector.setObjectName("StrategyLabSimulationControl")
        self.period_selector.addItems(self.PERIODS)
        self.period_selector.setCurrentText("最近100期")
        self.period_selector.setMinimumWidth(286)
        period_layout.addWidget(self.period_selector)
        period_layout.addStretch()
        self.run_button = QPushButton("▶  运行模拟")
        self.run_button.setObjectName("StrategyLabSimulationRun")
        self.run_button.setMinimumWidth(176)
        self.run_button.clicked.connect(self._run)
        period_layout.addWidget(self.run_button)
        self.notice = QLabel("◷  等待运行")
        self.notice.setObjectName("StrategyLabSimulationWaiting")
        self.notice.setAlignment(Qt.AlignCenter)
        self.notice.setMinimumWidth(142)
        period_layout.addWidget(self.notice)
        card.layout_body.addWidget(period_row)

        # Retained as a non-visible selection model for callers using the old API.
        self.condition_list = QListWidget()
        self.condition_list.setVisible(False)
        return card

    def _build_history_card(self) -> QFrame:
        card = Card()
        card.setObjectName("StrategyLabSimulationCard")
        heading = QHBoxLayout()
        heading.setContentsMargins(2, 0, 2, 6)
        heading.addWidget(
            self._section_header("▤", "模拟记录", "展示每次模拟测试的详细结果")
        )
        heading.addStretch()
        self.export_button = QPushButton("⇩  导出结果")
        self.export_button.setObjectName("StrategyLabSimulationExport")
        self.export_button.setMinimumWidth(124)
        self.export_button.clicked.connect(self._export_records)
        heading.addWidget(self.export_button)
        card.layout_body.addLayout(heading)

        self.record_table = QTableWidget(0, 10)
        self.record_table.setObjectName("StrategyLabSimulationTable")
        self.record_table.setHorizontalHeaderLabels(
            ("#", "测试时间", "测试周期", "测试次数", "命中", "错误", "准确率", "连中", "连错", "操作")
        )
        self.record_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.record_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.record_table.setSelectionMode(QTableWidget.SingleSelection)
        self.record_table.verticalHeader().setVisible(False)
        self.record_table.setShowGrid(False)
        self.record_table.setAlternatingRowColors(False)
        self.record_table.setMinimumHeight(248)
        self.record_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        table_header = self.record_table.horizontalHeader()
        table_header.setDefaultAlignment(Qt.AlignCenter)
        table_header.setSectionResizeMode(QHeaderView.Stretch)
        table_header.setSectionResizeMode(0, QHeaderView.Fixed)
        table_header.resizeSection(0, 54)
        table_header.setSectionResizeMode(9, QHeaderView.Fixed)
        table_header.resizeSection(9, 92)
        self.record_sort = configure_sortable_table(
            self.record_table,
            range(9),
            identity_column=1,
        )
        card.layout_body.addWidget(self.record_table, 1)
        self._render_records()
        return card

    @staticmethod
    def _section_header(icon: str, title: str, subtitle: str) -> QFrame:
        banner = QFrame()
        banner.setObjectName("StrategyLabSimulationSection")
        layout = QHBoxLayout(banner)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        icon_label = QLabel(icon)
        icon_label.setObjectName("StrategyLabSimulationSectionIcon")
        icon_label.setAlignment(Qt.AlignCenter)
        icon_label.setFixedSize(38, 38)
        layout.addWidget(icon_label)
        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(1)
        title_label = QLabel(title)
        title_label.setObjectName("StrategyLabSimulationSectionTitle")
        text_layout.addWidget(title_label)
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("StrategyLabSimulationSectionSubtitle")
        text_layout.addWidget(subtitle_label)
        layout.addLayout(text_layout)
        return banner

    def set_conditions(self, conditions, display_ids=None) -> None:
        updated = {condition.condition_id: condition for condition in conditions}
        if self._simulation_task is not None and tuple(updated) != tuple(self.conditions):
            self.cancel_pending_tasks()
        self.conditions = updated
        if display_ids is None:
            storage = getattr(self.workflow, "storage", None)
            mapper = getattr(storage, "condition_display_ids", None)
            display_ids = mapper(updated) if callable(mapper) else {}
        self.condition_display_ids = {
            condition_id: str(display_ids.get(condition_id) or condition_id)
            for condition_id in updated
        }
        self.condition_list.clear()
        self.condition_selector.clear()
        self._selected_ids = []
        for condition in conditions:
            display_id = self.condition_display_ids[condition.condition_id]
            item = QListWidgetItem(f"{display_id} · {condition.name}")
            item.setToolTip(condition.condition_id)
            item.setData(Qt.UserRole, condition.condition_id)
            self.condition_list.addItem(item)
            item.setSelected(True)
            self.condition_selector.addItem(
                f"{display_id} - {condition.name}", condition.condition_id
            )
            self._selected_ids.append(condition.condition_id)
        self._render_condition_chips()

    def _render_condition_chips(self) -> None:
        while self.condition_chip_layout.count() > 1:
            item = self.condition_chip_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for condition_id in self._selected_ids:
            condition = self.conditions.get(condition_id)
            label = condition.name if condition else condition_id
            display_id = self.condition_display_ids.get(condition_id, condition_id)
            chip = QPushButton(f"{display_id} - {label}  ×")
            chip.setObjectName("StrategyLabSimulationChip")
            chip.setToolTip(f"移除条件 · {condition_id}")
            chip.clicked.connect(
                lambda _checked=False, value=condition_id: self._remove_condition(value)
            )
            self.condition_chip_layout.insertWidget(self.condition_chip_layout.count() - 1, chip)

    def _add_selected_condition(self) -> None:
        condition_id = self.condition_selector.currentData()
        if condition_id and condition_id not in self._selected_ids:
            self._selected_ids.append(str(condition_id))
            self._render_condition_chips()

    def _remove_condition(self, condition_id: str) -> None:
        if len(self._selected_ids) <= 1:
            return
        if condition_id in self._selected_ids:
            self._selected_ids.remove(condition_id)
            self._render_condition_chips()

    def _run(self) -> None:
        if self._simulation_task is not None:
            return
        self._simulation_shutdown = False
        selected = [
            self.conditions[condition_id]
            for condition_id in self._selected_ids
            if condition_id in self.conditions
        ]
        if not selected:
            self.notice.setText("请先选择条件")
            return
        self._simulation_request_id += 1
        request_id = self._simulation_request_id
        period = self.period_selector.currentText()
        self._simulation_period = period
        self.run_button.setEnabled(False)
        self.notice.setText("◷  正在运行模拟，界面仍可继续操作")
        task = _SimulationTask(self.workflow, selected, period, request_id)
        self._simulation_task = task
        self._simulation_task_id = request_id
        task.signals.completed.connect(self._on_simulation_completed)
        task.signals.failed.connect(self._on_simulation_failed)
        _SIMULATION_POOL.start(task)

    def _on_simulation_completed(self, request_id: int, result: object) -> None:
        apply_started_at = time.perf_counter()
        completed_task = self._simulation_task
        owns_running_task = int(request_id) == self._simulation_task_id
        if owns_running_task:
            self._simulation_task = None
            self._simulation_task_id = None
        if int(request_id) != self._simulation_request_id:
            if owns_running_task and not self._simulation_shutdown:
                self.notice.setText("模拟任务已取消，旧结果未应用")
                self.run_button.setEnabled(True)
            return
        samples = int(getattr(result, "samples", 0) or 0)
        values = {
            "samples": format_participation(samples),
            "hits": format_hit(getattr(result, "hits", 0)),
            "errors": format_miss(getattr(result, "errors", 0)),
            "accuracy": format_accuracy(getattr(result, "accuracy", None), samples),
            "max_win": format_win_streak(getattr(result, "max_win", 0), samples),
            "max_loss": format_loss_streak(getattr(result, "max_loss", 0), samples),
        }
        for key, value in values.items():
            self.stat_cards[key].set_value(value)
        self._simulation_records.insert(
            0,
            {
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "period": self._simulation_period,
                "condition_ids": tuple(self._selected_ids),
                **values,
            },
        )
        del self._simulation_records[self.MAX_VISIBLE_RECORDS:]
        self._render_records()
        self.notice.setText("✓  模拟完成")
        self.run_button.setEnabled(True)
        applied_at = time.perf_counter()
        if completed_task is not None:
            worker_started_at = completed_task.worker_started_at or completed_task.requested_at
            worker_finished_at = completed_task.worker_finished_at or apply_started_at
            self.last_run_timing = {
                "request_to_worker_ms": round(max(0.0, worker_started_at - completed_task.requested_at) * 1000, 3),
                "worker_ms": round(max(0.0, worker_finished_at - worker_started_at) * 1000, 3),
                "queue_to_apply_ms": round(max(0.0, apply_started_at - worker_finished_at) * 1000, 3),
                "gui_apply_ms": round(max(0.0, applied_at - apply_started_at) * 1000, 3),
                "total_ms": round(max(0.0, applied_at - completed_task.requested_at) * 1000, 3),
            }
            LOGGER.info("strategy lab simulation timing=%s", self.last_run_timing)

    def cancel_pending_tasks(self) -> None:
        self._simulation_request_id += 1
        if hasattr(self, "run_button"):
            self.run_button.setEnabled(self._simulation_task is None)

    def closeEvent(self, event) -> None:
        self._simulation_shutdown = True
        self.cancel_pending_tasks()
        super().closeEvent(event)

    def _on_simulation_failed(self, request_id: int, message: str) -> None:
        owns_running_task = int(request_id) == self._simulation_task_id
        if owns_running_task:
            self._simulation_task = None
            self._simulation_task_id = None
        if int(request_id) != self._simulation_request_id:
            if owns_running_task and not self._simulation_shutdown:
                self.notice.setText("模拟任务已取消，旧结果未应用")
                self.run_button.setEnabled(True)
            return
        self.notice.setText(str(message) or "模拟失败")
        self.run_button.setEnabled(True)

    def _render_records(self) -> None:
        if not hasattr(self, "record_table"):
            return
        self.record_sort.begin_refresh()
        self.record_table.clearContents()
        self.record_table.clearSpans()
        if not self._simulation_records:
            self.record_table.setRowCount(1)
            self.record_table.setSpan(0, 0, 1, self.record_table.columnCount())
            self.record_table.setRowHeight(0, 174)
            empty = QWidget()
            layout = QVBoxLayout(empty)
            layout.setContentsMargins(0, 22, 0, 22)
            layout.setSpacing(6)
            icon = QLabel("⌁")
            icon.setObjectName("StrategyLabSimulationEmptyIcon")
            icon.setAlignment(Qt.AlignCenter)
            layout.addWidget(icon)
            title = QLabel("暂无模拟记录")
            title.setObjectName("StrategyLabSimulationEmptyTitle")
            title.setAlignment(Qt.AlignCenter)
            layout.addWidget(title)
            helper = QLabel("选择条件和测试周期后，点击“运行模拟”开始测试")
            helper.setObjectName("StrategyLabSimulationEmptyHelper")
            helper.setAlignment(Qt.AlignCenter)
            layout.addWidget(helper)
            self.record_table.setCellWidget(0, 0, empty)
            self.record_sort.complete_refresh()
            return

        self.record_table.setRowCount(len(self._simulation_records))
        for row, record in enumerate(self._simulation_records):
            self.record_table.setRowHeight(row, TABLE_ROW_HEIGHT)
            values = (
                str(row + 1),
                record["created_at"],
                record["period"],
                str(record["samples"]),
                str(record["hits"]),
                str(record["errors"]),
                str(record["accuracy"]),
                str(record["max_win"]),
                str(record["max_loss"]),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 1:
                    set_sort_value(item, record["created_at"])
                item.setTextAlignment(Qt.AlignCenter)
                self.record_table.setItem(row, column, item)
            action = table_action_button(
                "查看", object_name="StrategyLabSimulationAction", color="#1769F5"
            )
            action.clicked.connect(
                lambda _checked=False, index=row: self._show_record(index)
            )
            self.record_table.setCellWidget(row, 9, action)
        self.record_sort.complete_refresh()

    def _show_record(self, index: int) -> None:
        if not 0 <= int(index) < len(self._simulation_records):
            return
        record = self._simulation_records[int(index)]
        for key in ("samples", "hits", "errors", "accuracy", "max_win", "max_loss"):
            self.stat_cards[key].set_value(record.get(key, "—"))
        self.record_table.selectRow(int(index))
        condition_labels = [
            self.condition_display_ids.get(value, value)
            for value in record.get("condition_ids", ())
        ]
        suffix = "、".join(condition_labels) or "原条件"
        self.notice.setText(
            f"正在查看 {record.get('created_at', '—')[5:16]} · {suffix}"
        )

    def _export_records(self) -> None:
        if not self._simulation_records:
            self.notice.setText("暂无可导出的模拟记录")
            return
        default_name = f"模拟记录_{datetime.now():%Y%m%d_%H%M%S}.csv"
        path, _selected_filter = QFileDialog.getSaveFileName(
            self, "导出模拟记录", default_name, "CSV 文件 (*.csv)"
        )
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(
                    ("测试时间", "测试周期", "条件编号", "测试次数", "命中", "错误", "准确率", "最大连中", "最大连错")
                )
                for record in self._simulation_records:
                    condition_ids = "、".join(
                        self.condition_display_ids.get(value, value)
                        for value in record.get("condition_ids", ())
                    )
                    writer.writerow(
                        (
                            record.get("created_at", ""), record.get("period", ""),
                            condition_ids, record.get("samples", "—"), record.get("hits", "—"),
                            record.get("errors", "—"), record.get("accuracy", "—"),
                            record.get("max_win", "—"), record.get("max_loss", "—"),
                        )
                    )
        except OSError as exc:
            self.notice.setText(f"导出失败：{exc}")
            return
        self.notice.setText(f"已导出：{path}")

    def _apply_style(self) -> None:
        self.setStyleSheet(
            "QWidget#StrategyLabSimulationPage{background:#FFFFFF;color:#152A50;}"
            "QFrame#StrategyLabSimulationCard{background:#FFFFFF;border:1px solid #DDEAF8;border-radius:12px;}"
            "QLabel#PageHeaderTitle,QLabel#PageHeaderSubtitle{background:transparent;border:0;}"
            "QLabel#CardTitle,QLabel#CardSubtitle{background:transparent;border:0;}"
            "QFrame#StrategyLabSimulationSection{background:transparent;}"
            "QLabel#StrategyLabSimulationSectionIcon{background:#E8F2FF;color:#1769F5;border-radius:10px;font-size:21px;font-weight:700;}"
            "QLabel#StrategyLabSimulationSectionTitle{background:transparent;color:#102956;font-size:17px;font-weight:700;}"
            "QLabel#StrategyLabSimulationSectionSubtitle{background:transparent;color:#7890B4;font-size:12px;}"
            "QFrame#StrategyLabSimulationFieldRow{background:#FBFDFF;border:1px solid #E2ECF8;border-radius:9px;}"
            "QLabel#StrategyLabSimulationFieldLabel{background:transparent;color:#213D6D;font-size:15px;font-weight:650;}"
            "QComboBox#StrategyLabSimulationControl{background:#FFFFFF;color:#152A50;border:1px solid #C7D8ED;border-radius:8px;padding:0 12px;min-height:38px;font-size:14px;}"
            "QComboBox#StrategyLabSimulationControl:focus{border:2px solid #2F80ED;padding:0 11px;}"
            "QPushButton#StrategyLabSimulationBack{background:#FFFFFF;color:#213D6D;border:1px solid #C7D8ED;border-radius:8px;padding:0 14px;min-height:42px;font-size:14px;}"
            "QPushButton#StrategyLabSimulationBack:hover{background:#F1F7FF;border-color:#1769F5;color:#1769F5;}"
            "QPushButton#StrategyLabSimulationAdd{background:#FFFFFF;color:#1769F5;border:1px solid #BFD5F3;border-radius:8px;padding:0 14px;min-height:36px;font-size:14px;font-weight:650;}"
            "QPushButton#StrategyLabSimulationAdd:hover{background:#EEF6FF;border-color:#1769F5;}"
            "QPushButton#StrategyLabSimulationChip{background:#E8F2FF;color:#1D579F;border:0;border-radius:7px;padding:0 10px;min-height:34px;font-size:13px;}"
            "QPushButton#StrategyLabSimulationChip:hover{background:#D8E9FF;}"
            "QPushButton#StrategyLabSimulationRun{background:#1769F5;color:#FFFFFF;border:1px solid #1769F5;border-radius:10px;padding:0 20px;min-height:52px;font-size:15px;font-weight:700;}"
            "QPushButton#StrategyLabSimulationRun:hover{background:#0D5BD7;border-color:#0D5BD7;}"
            "QPushButton#StrategyLabSimulationRun:disabled{background:#AFC9EC;border-color:#AFC9EC;}"
            "QLabel#StrategyLabSimulationWaiting{background:#FFFFFF;color:#5E7598;border:1px solid #D7E3F1;border-radius:10px;min-height:50px;font-size:14px;font-weight:650;}"
            "QPushButton#StrategyLabSimulationExport{background:#FFFFFF;color:#42648D;border:1px solid #C7D8ED;border-radius:8px;min-height:40px;font-size:14px;font-weight:650;}"
            "QPushButton#StrategyLabSimulationExport:hover{background:#F1F7FF;color:#1769F5;border-color:#1769F5;}"
            "QFrame#StrategyLabSimulationMetric{background:#FFFFFF;border:1px solid #E4EDF8;border-radius:12px;}"
            "QLabel#StrategyLabSimulationMetricIcon{border-radius:10px;font-size:21px;font-weight:700;}"
            "QLabel#StrategyLabSimulationMetricTitle{background:transparent;color:#6680A4;font-size:14px;}"
            "QLabel#StrategyLabSimulationMetricValue{background:transparent;color:#152A50;font-size:22px;font-weight:750;padding-left:4px;}"
            "QFrame#StrategyLabSimulationMetricBar{border:0;border-radius:4px;}"
            "QFrame#StrategyLabSimulationMetric[tone='blue'] QLabel#StrategyLabSimulationMetricIcon{background:#E6F0FF;color:#1769F5;}"
            "QFrame#StrategyLabSimulationMetric[tone='green'] QLabel#StrategyLabSimulationMetricIcon{background:#E4F7EE;color:#18A46A;}"
            "QFrame#StrategyLabSimulationMetric[tone='red'] QLabel#StrategyLabSimulationMetricIcon{background:#FFE8E9;color:#E0525C;}"
            "QFrame#StrategyLabSimulationMetric[tone='purple'] QLabel#StrategyLabSimulationMetricIcon{background:#F0E8FF;color:#8A4DE8;}"
            "QFrame#StrategyLabSimulationMetric[tone='amber'] QLabel#StrategyLabSimulationMetricIcon{background:#FFF1DF;color:#E08A12;}"
            "QFrame#StrategyLabSimulationMetric[tone='slate'] QLabel#StrategyLabSimulationMetricIcon{background:#EEF2F7;color:#44617F;}"
            "QFrame#StrategyLabSimulationMetricBar[tone='blue']{background:#DDEBFF;}"
            "QFrame#StrategyLabSimulationMetricBar[tone='green']{background:#DDF4E9;}"
            "QFrame#StrategyLabSimulationMetricBar[tone='red']{background:#FFE1E3;}"
            "QFrame#StrategyLabSimulationMetricBar[tone='purple']{background:#EEDFFF;}"
            "QFrame#StrategyLabSimulationMetricBar[tone='amber']{background:#FFEEDB;}"
            "QFrame#StrategyLabSimulationMetricBar[tone='slate']{background:#E7EDF4;}"
            "QTableWidget#StrategyLabSimulationTable{background:#FFFFFF;color:#152A50;border:1px solid #D8E5F4;border-radius:10px;gridline-color:#E5EEF8;font-size:13px;}"
            "QTableWidget#StrategyLabSimulationTable QHeaderView::section{background:#F2F7FD;color:#213D6D;border:0;border-right:1px solid #DFEAF6;border-bottom:1px solid #D8E5F4;padding:11px 8px;font-size:13px;font-weight:650;}"
            "QTableWidget#StrategyLabSimulationTable::item{padding:9px 7px;border-bottom:1px solid #E7EFF8;}"
            "QPushButton#StrategyLabSimulationAction{background:transparent;color:#1769F5;border:0;padding:4px 10px;font-weight:650;}"
            "QLabel#StrategyLabSimulationEmptyIcon{background:transparent;color:#8BB8FA;font-size:42px;font-weight:700;}"
            "QLabel#StrategyLabSimulationEmptyTitle{background:transparent;color:#5C78A0;font-size:15px;font-weight:650;}"
            "QLabel#StrategyLabSimulationEmptyHelper{background:transparent;color:#87A0C1;font-size:13px;}"
        )


__all__ = ["StrategyLabSimulationPage"]
