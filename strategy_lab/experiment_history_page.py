from __future__ import annotations

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.ui.widgets import Card, PageHeader, secondary_button
from strategy_lab.data_adapter import StrategyLabReadOnlyAdapter
from strategy_lab.backtest_adapter import StrategyLabBacktestAdapter
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.sortable import configure_sortable_table
from strategy_lab.lifecycle import display_status
from strategy_lab.ui_tokens import PAGE_MARGIN, PAGE_TOP, PAGE_BOTTOM, CARD_SPACING, TABLE_ROW_HEIGHT


_HISTORY_LOAD_POOL = QThreadPool()
_HISTORY_LOAD_POOL.setMaxThreadCount(1)


class _HistoryLoadSignals(QObject):
    finished = Signal(int, object)
    failed = Signal(int, str)


class _HistoryLoadTask(QRunnable):
    """Load GUI runs or the reconstructed-history fallback off the GUI thread."""

    def __init__(self, storage, data_adapter, generation: int):
        super().__init__()
        self.setAutoDelete(False)
        self.storage = storage
        self.generation = int(generation)
        self.signals = _HistoryLoadSignals()
        self.data_adapter = data_adapter

    def run(self) -> None:
        try:
            gui_runs = self.storage.list_gui_runs(limit=200)
            if gui_runs:
                payload = {"source": "gui_runs", "gui_runs": gui_runs}
            else:
                adapter = self.data_adapter
                if getattr(adapter, "history_source", None) is not None:
                    # Keep a private adapter cache so concurrent lab pages
                    # never race while updating the UI adapter's snapshot.
                    adapter = StrategyLabReadOnlyAdapter(
                        history_source=adapter.history_source,
                        lab_storage_path=adapter.lab_storage_path,
                    )
                loader = getattr(adapter, "load", None)
                snapshot = loader(force=True) if callable(loader) else {
                    "available": False,
                    "reason": "实验历史和历史数据源均不可用",
                }
                payload = {
                    "source": "vip100_history",
                    "snapshot": snapshot,
                }
            self.signals.finished.emit(self.generation, payload)
        except Exception as exc:
            try:
                self.signals.failed.emit(
                    self.generation, f"{type(exc).__name__}: {exc}"
                )
            except RuntimeError:
                return


class _HistoryRerunSignals(QObject):
    finished = Signal(int, object)
    failed = Signal(int, str)


class _HistoryRerunTask(QRunnable):
    """Re-run the persisted condition snapshot without blocking Qt."""

    def __init__(self, storage, source, experiment_id: str, period: str, generation: int):
        super().__init__()
        self.setAutoDelete(False)
        self.storage = storage
        self.source = source
        self.experiment_id = str(experiment_id)
        self.period = str(period)
        self.generation = int(generation)
        self.signals = _HistoryRerunSignals()

    def run(self) -> None:
        try:
            conditions = self.storage.list_experiment_conditions(self.experiment_id)
            if not conditions:
                raise ValueError("原实验没有可恢复的条件")
            adapter = StrategyLabBacktestAdapter(
                source=self.source, storage=self.storage
            )
            result = adapter.run(conditions, period=self.period)
            self.signals.finished.emit(self.generation, result)
        except Exception as exc:
            try:
                self.signals.failed.emit(
                    self.generation, f"{type(exc).__name__}: {exc}"
                )
            except RuntimeError:
                return


class StrategyLabExperimentHistoryPage(QWidget):
    """History projection of real Strategy Lab runs."""

    back_requested = Signal()
    result_requested = Signal(str)

    STATUSES = ("全部状态", "运行中", "已完成")
    SORTS = ("最新实验", "最早实验")
    PAGE_SIZE = 10
    def __init__(self, parent=None, data_adapter=None, storage=None, defer_initial_refresh=False):
        super().__init__(parent)
        self.setObjectName("StrategyLabExperimentHistoryPage")
        self.data_adapter = data_adapter or StrategyLabReadOnlyAdapter()
        self.storage = storage or StrategyLabStorage()
        self._experiments: list[dict] = []
        self._task_records: list[tuple[str, str, str, str, str]] = []
        self._current_page = 1
        self._page_count = 1
        self._refresh_generation = 0
        self._load_task = None
        self._rerun_task = None
        self._rerun_generation = 0
        self._refresh_pending = False
        self._build_ui()
        self._apply_style()
        if not defer_initial_refresh:
            self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(PAGE_MARGIN, PAGE_TOP, PAGE_MARGIN, PAGE_BOTTOM)
        root.setSpacing(CARD_SPACING)

        header = QHBoxLayout()
        header.setSizeConstraint(QVBoxLayout.SetFixedSize)
        header.addWidget(PageHeader("实验历史中心", "查看过去执行的条件生成、回测和统计流程"), 1)
        root.addLayout(header)
        root.addWidget(self._build_toolbar_card())
        # Keep one record area, but make it the actionable experiment list.
        # The compact D4 restoration mounted only the task-summary table,
        # which made search, pagination and result_requested unreachable.
        root.addWidget(self._build_experiment_table_card(), 1)


    def _build_toolbar_card(self) -> QFrame:
        card = Card()
        card.setObjectName("StrategyLabHistoryCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(12)

        search_label = QLabel("搜索")
        search_label.setObjectName("StrategyLabHistoryFieldLabel")
        controls.addWidget(search_label)
        self.search_input = QLineEdit()
        self.search_input.setObjectName("StrategyLabHistorySearch")
        self.search_input.setPlaceholderText("实验名称或实验编号")
        self.search_input.setMinimumWidth(250)
        self.search_input.textChanged.connect(self._filter_changed)
        controls.addWidget(self.search_input)

        status_label = QLabel("状态")
        status_label.setObjectName("StrategyLabHistoryFieldLabel")
        controls.addWidget(status_label)
        self.status_filter = QComboBox()
        self.status_filter.setObjectName("StrategyLabHistoryControl")
        self.status_filter.addItems(self.STATUSES)
        self.status_filter.setMinimumWidth(128)
        self.status_filter.currentIndexChanged.connect(self._filter_changed)
        controls.addWidget(self.status_filter)

        sort_label = QLabel("排序")
        sort_label.setObjectName("StrategyLabHistoryFieldLabel")
        controls.addWidget(sort_label)
        self.sort_selector = QComboBox()
        self.sort_selector.setObjectName("StrategyLabHistoryControl")
        self.sort_selector.addItems(self.SORTS)
        self.sort_selector.setMinimumWidth(128)
        self.sort_selector.currentIndexChanged.connect(self._filter_changed)
        controls.addWidget(self.sort_selector)

        date_label = QLabel("时间范围")
        date_label.setObjectName("StrategyLabHistoryFieldLabel")
        controls.addWidget(date_label)
        self.start_date_input = QLineEdit()
        self.start_date_input.setObjectName("StrategyLabHistoryDate")
        self.start_date_input.setPlaceholderText("开始日期")
        self.start_date_input.setMinimumWidth(116)
        self.start_date_input.setToolTip("格式：YYYY-MM-DD")
        self.start_date_input.editingFinished.connect(self._filter_changed)
        controls.addWidget(self.start_date_input)
        date_separator = QLabel("至")
        date_separator.setObjectName("StrategyLabHistorySeparator")
        date_separator.setAlignment(Qt.AlignCenter)
        date_separator.setFixedWidth(20)
        controls.addWidget(date_separator)
        self.end_date_input = QLineEdit()
        self.end_date_input.setObjectName("StrategyLabHistoryDate")
        self.end_date_input.setPlaceholderText("结束日期")
        self.end_date_input.setMinimumWidth(116)
        self.end_date_input.setToolTip("格式：YYYY-MM-DD")
        self.end_date_input.editingFinished.connect(self._filter_changed)
        controls.addWidget(self.end_date_input)
        controls.addStretch()
        self.result_hint = QLabel("共 4 条实验")
        self.result_hint.setObjectName("StrategyLabHistoryHelper")
        controls.addWidget(self.result_hint)
        self.refresh_button = QPushButton("刷新")
        self.refresh_button.setObjectName("StrategyLabHistoryRefresh")
        self.refresh_button.setToolTip("重新读取实验记录")
        self.refresh_button.clicked.connect(self.refresh)
        controls.addWidget(self.refresh_button)
        card.layout_body.addLayout(controls)
        return card

    def _build_experiment_table_card(self) -> QFrame:
        card = Card("实验记录", "查看和管理所有实验的执行结果")
        card.setObjectName("StrategyLabHistoryCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        heading = QHBoxLayout()
        heading.setContentsMargins(0, 0, 0, 0)
        heading.addStretch()
        self.result_button = QPushButton("查看结果")
        secondary_button(self.result_button)
        self.result_button.setObjectName("StrategyLabSecondary")
        self.result_button.setEnabled(False)
        self.result_button.clicked.connect(self._show_selected_result)
        heading.addWidget(self.result_button)
        self.rerun_button = QPushButton("重新运行")
        secondary_button(self.rerun_button)
        self.rerun_button.setObjectName("StrategyLabSecondary")
        self.rerun_button.setEnabled(False)
        self.rerun_button.clicked.connect(self._rerun_selected)
        heading.addWidget(self.rerun_button)
        self.more_button = QPushButton("记录详情")
        secondary_button(self.more_button)
        self.more_button.setObjectName("StrategyLabSecondary")
        self.more_button.setEnabled(False)
        self.more_button.clicked.connect(self._show_more_for_selected)
        heading.addWidget(self.more_button)
        # Preserve load diagnostics without occupying the action area.
        self.table_notice = QLabel()
        self.table_notice.hide()
        card.layout_body.addLayout(heading)

        self.experiment_table = QTableWidget(0, 7)
        self.experiment_table.setObjectName("StrategyLabExperimentTable")
        self.experiment_table.setHorizontalHeaderLabels(
            ("实验编号", "实验名称", "创建时间", "条件数量", "测试周期", "生成状态", "回测状态")
        )
        self.experiment_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.experiment_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.experiment_table.setSelectionMode(QTableWidget.SingleSelection)
        self.experiment_table.verticalHeader().setVisible(False)
        self.experiment_table.setAlternatingRowColors(False)
        self.experiment_table.setShowGrid(False)
        self.experiment_table.setFrameShape(QFrame.NoFrame)
        self.experiment_table.setMinimumHeight(224)
        self.experiment_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        header = self.experiment_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignCenter)
        header.setHighlightSections(False)
        header.setSectionResizeMode(QHeaderView.Stretch)
        self.experiment_sort = configure_sortable_table(
            self.experiment_table,
            range(7),
            identity_column=0,
        )
        self.experiment_table.itemSelectionChanged.connect(
            self._update_action_button_state
        )
        card.layout_body.addWidget(self.experiment_table, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)
        footer.addStretch(1)
        self.previous_page_button = QPushButton("上一页")
        self.previous_page_button.setObjectName("OmissionPageButton")
        self.previous_page_button.setMinimumWidth(84)
        self.previous_page_button.clicked.connect(lambda: self._change_page(-1))
        footer.addWidget(self.previous_page_button)
        self.page_label = QLabel("第 1 / 1 页 · 共 0 条实验")
        self.page_label.setObjectName("Muted")
        self.page_label.setAlignment(Qt.AlignCenter)
        self.page_label.setMinimumWidth(190)
        footer.addWidget(self.page_label)
        self.next_page_button = QPushButton("下一页")
        self.next_page_button.setObjectName("OmissionPageButton")
        self.next_page_button.setMinimumWidth(84)
        self.next_page_button.clicked.connect(lambda: self._change_page(1))
        footer.addWidget(self.next_page_button)
        footer.addStretch(1)
        card.layout_body.addLayout(footer)
        return card

    def _build_task_record_card(self) -> QFrame:
        card = Card("实验记录", "所选实验的执行记录（简要记录）")
        card.setObjectName("StrategyLabHistoryCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.task_table = QTableWidget(0, 5)
        self.task_table.setObjectName("StrategyLabTaskTable")
        self.task_table.setHorizontalHeaderLabels(("实验步骤", "状态", "耗时", "数量", "完成时间"))
        self.task_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.task_table.verticalHeader().setVisible(False)
        self.task_table.setAlternatingRowColors(False)
        self.task_table.setShowGrid(False)
        self.task_table.setFrameShape(QFrame.NoFrame)
        self.task_table.setFixedHeight(128)
        header = self.task_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignCenter)
        header.setSectionResizeMode(QHeaderView.Stretch)
        self.task_sort = configure_sortable_table(
            self.task_table,
            range(5),
            identity_column=0,
        )
        card.layout_body.addWidget(self.task_table)
        return card

    def refresh(self, *_args) -> None:
        """Load history metadata off the GUI thread; never scan 5000 periods inline."""
        if self._load_task is not None:
            self._refresh_pending = True
            return
        self._refresh_generation += 1
        generation = self._refresh_generation
        task = _HistoryLoadTask(self.storage, self.data_adapter, generation)
        self._load_task = task
        self.refresh_button.setEnabled(False)
        if hasattr(self, "table_notice"):
            self.table_notice.setText("正在读取实验历史…")
        task.signals.finished.connect(self._on_history_loaded)
        task.signals.failed.connect(self._on_history_load_failed)
        _HISTORY_LOAD_POOL.start(task)

    def _on_history_loaded(self, generation: int, payload: object) -> None:
        task = self._load_task
        if generation != self._refresh_generation:
            return
        self._load_task = None
        self.refresh_button.setEnabled(True)
        result = dict(payload) if isinstance(payload, dict) else {}
        self._current_page = 1
        if result.get("source") == "gui_runs":
            self._apply_gui_runs(list(result.get("gui_runs") or ()))
        else:
            self._apply_source_history(dict(result.get("snapshot") or {}))
        self._filter_and_render()
        self._finish_pending_refresh()

    def _on_history_load_failed(self, generation: int, message: str) -> None:
        if generation != self._refresh_generation:
            return
        self._load_task = None
        self.refresh_button.setEnabled(True)
        if hasattr(self, "table_notice"):
            self.table_notice.setText(f"实验历史读取失败：{message}")
        else:
            self.result_hint.setText(f"实验历史读取失败：{message}")
        self._finish_pending_refresh()

    def _finish_pending_refresh(self) -> None:
        if not self._refresh_pending:
            return
        self._refresh_pending = False
        QTimer.singleShot(0, self.refresh)

    def _apply_gui_runs(self, gui_runs: list[dict]) -> None:
        self._experiments = []
        self._task_records = []
        ordered_ids = [
            str(run.get("gui_run_id") or "—")
            for run in sorted(
                gui_runs,
                key=lambda run: (
                    str(run.get("started_at") or ""),
                    str(run.get("gui_run_id") or ""),
                ),
            )
        ]
        display_ids = {
            experiment_id: f"E{index:03d}"
            for index, experiment_id in enumerate(ordered_ids, start=1)
        }
        for run in gui_runs:
            summary = run.get("result_summary") or {}
            params = run.get("parameters") or {}
            status = self._display_status(run.get("status"))
            self._experiments.append(
                {
                    "id": str(run.get("gui_run_id") or "—"),
                    "display_id": display_ids.get(
                        str(run.get("gui_run_id") or "—"), "—"
                    ),
                    "name": str(run.get("experiment_type") or "真实回测"),
                    "created_at": str(run.get("started_at") or "—"),
                    "count": str(summary.get("condition_count") or params.get("condition_count") or "—"),
                    "period": str(summary.get("period") or "—"),
                    "generate": display_status(run.get("status")),
                    "backtest": status,
                    "finished_at": str(summary.get("completed_at") or "—"),
                    "experiment_id": str(summary.get("experiment_id") or ""),
                }
            )
            self._task_records.append(
                (
                    "真实回测",
                    status,
                    "—",
                    str(summary.get("condition_count") or "—"),
                    str(summary.get("completed_at") or "—"),
                )
            )
        if hasattr(self, "table_notice"):
            self.table_notice.setText(
                "真实回测结果来自独立实验库，不写入正式数据"
                if gui_runs
                else "暂无实验记录"
            )

    @staticmethod
    def _display_status(value: object) -> str:
        """Keep persisted status codes out of the Chinese UI."""
        return display_status(value)

    @staticmethod
    def _short_time(value: object) -> str:
        """Display month, day and minute while retaining raw values for sorting."""
        text = str(value or "").strip().replace("T", " ").rstrip("Z")
        if not text or text == "—":
            return "—"
        date_part, _, time_part = text.partition(" ")
        date_bits = date_part.split("-")
        compact_date = "-".join(date_bits[-2:]) if len(date_bits) >= 2 else date_part
        compact_time = ":".join(time_part.split(":")[:2]) if time_part else ""
        return f"{compact_date} {compact_time}".strip()

    def _apply_source_history(self, snapshot: dict) -> None:
        if snapshot.get("available"):
            self._experiments = [
                {
                    "id": "VIP100_HISTORY",
                    "display_id": "VIP100",
                    "name": "VIP100真实历史",
                    "created_at": snapshot["last_updated"] or "—",
                    "count": str(snapshot["algorithm_count"]),
                    "period": f"最近{snapshot['period_count']}期",
                    "generate": "已完成" if snapshot.get("periods") else "待验证",
                    "backtest": "已完成" if snapshot.get("periods") else "待验证",
                    "finished_at": snapshot["last_updated"] or "—",
                    "experiment_id": "",
                }
            ]
            self._task_records = [
                ("条件生成（历史读取）", "已完成" if snapshot.get("periods") else "待验证", "—", str(snapshot["algorithm_count"]), snapshot["last_updated"] or "—"),
                ("回测统计（历史读取）", "已完成" if snapshot.get("periods") else "待验证", "—", str(snapshot["period_count"]), snapshot["last_updated"] or "—"),
            ]
            if hasattr(self, "table_notice"):
                self.table_notice.setText(
                    f"真实历史来源：{snapshot['source']} · 最新期号 {snapshot['latest_issue']} · 只读"
                )
        else:
            self._experiments = []
            self._task_records = []
            if hasattr(self, "table_notice"):
                self.table_notice.setText(
                    f"{snapshot.get('reason') or '数据不完整'} · 未写入任何数据"
                )
    def _filter_changed(self, *_args) -> None:
        self._current_page = 1
        self._filter_and_render()

    def _change_page(self, delta: int) -> None:
        self._current_page = max(1, min(self._page_count, self._current_page + int(delta)))
        self._filter_and_render()

    def _filter_and_render(self) -> None:
        # D4's original history layout shows the selected experiment's task
        # record card only. Keep the legacy full-list widget builder available
        # for compatibility, but do not mount a second duplicate record area.
        if not hasattr(self, "experiment_table"):
            self._refresh_tasks()
            return
        selected_id = self._selected_experiment_id()
        query = self.search_input.text().strip().lower()
        status = self.status_filter.currentText()
        start_date = self.start_date_input.text().strip()
        end_date = self.end_date_input.text().strip()
        rows = [
            item
            for item in self._experiments
            if (status == "全部状态" or item["backtest"] == status)
            and (
                not query
                or query in item["id"].lower()
                or query in item.get("display_id", "").lower()
                or query in item["name"].lower()
            )
            and (not start_date or item["created_at"][:10] >= start_date)
            and (not end_date or item["created_at"][:10] <= end_date)
        ]
        if self.sort_selector.currentText() == "最早实验":
            rows.sort(key=lambda item: item["created_at"])
        else:
            rows.sort(key=lambda item: item["created_at"], reverse=True)

        total_count = len(rows)
        page_size = self.PAGE_SIZE
        self._page_count = max(1, (total_count + page_size - 1) // page_size)
        self._current_page = max(1, min(self._current_page, self._page_count))
        start_index = (self._current_page - 1) * page_size
        visible_rows = rows[start_index:start_index + page_size]
        self.page_label.setText(
            f"第 {self._current_page} / {self._page_count} 页 · 共 {total_count} 条实验"
        )
        self.previous_page_button.setEnabled(self._current_page > 1)
        self.next_page_button.setEnabled(self._current_page < self._page_count)
        self.experiment_sort.begin_refresh()
        self.experiment_table.clearContents()
        self.experiment_table.setRowCount(len(visible_rows))
        if not rows:
            self.result_hint.setText("暂无实验记录")
            self.experiment_sort.complete_refresh()
            self.experiment_table.clearSelection()
            self._update_action_button_state()
            self._refresh_tasks()
            return
        for row, experiment in enumerate(visible_rows):
            self.experiment_table.setRowHeight(row, TABLE_ROW_HEIGHT)
            values = (
                experiment.get("display_id") or experiment["id"],
                experiment["name"],
                self._short_time(experiment["created_at"]),
                experiment["count"],
                experiment["period"],
                experiment["generate"],
                experiment["backtest"],
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignCenter)
                if column == 0:
                    item.setData(Qt.UserRole, experiment["id"])
                    item.setToolTip(experiment["id"])
                if column in (5, 6):
                    if value == "已完成":
                        item.setForeground(QBrush(QColor("#16834B")))
                        item.setBackground(QBrush(QColor("#EAF8F1")))
                    elif value in ("运行中", "RUNNING"):
                        item.setForeground(QBrush(QColor("#1769C2")))
                        item.setBackground(QBrush(QColor("#EAF3FF")))
                self.experiment_table.setItem(row, column, item)

        self.experiment_sort.complete_refresh()
        target_row = 0
        if selected_id:
            for row in range(self.experiment_table.rowCount()):
                item = self.experiment_table.item(row, 0)
                if item is not None and item.data(Qt.UserRole) == selected_id:
                    target_row = row
                    break
        self.experiment_table.selectRow(target_row)
        self._update_action_button_state()
        self.result_hint.setText(f"共 {total_count} 条真实实验")
        self._refresh_tasks()

    def _refresh_tasks(self) -> None:
        if not hasattr(self, "task_table"):
            return
        records = self._task_records[:2]
        self.task_sort.begin_refresh()
        self.task_table.setRowCount(len(records))
        for row, values in enumerate(records):
            self.task_table.setRowHeight(row, 36)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignCenter)
                self.task_table.setItem(row, column, item)
        self.task_sort.complete_refresh()

    def _request_rerun(self, experiment_id: str) -> None:
        if self._rerun_task is not None:
            return
        experiment = next(
            (item for item in self._experiments if item["id"] == experiment_id), None
        )
        source_experiment_id = str((experiment or {}).get("experiment_id") or "")
        if not source_experiment_id:
            self.result_hint.setText("该记录没有可恢复的真实条件")
            return
        self._rerun_generation += 1
        generation = self._rerun_generation
        source = getattr(self.data_adapter, "history_source", None)
        task = _HistoryRerunTask(
            self.storage, source, source_experiment_id,
            str(experiment.get("period") or "最近100期"), generation,
        )
        self._rerun_task = task
        self.rerun_button.setEnabled(False)
        self.result_hint.setText("正在后台重新运行真实回测…")
        task.signals.finished.connect(self._on_rerun_finished)
        task.signals.failed.connect(self._on_rerun_failed)
        _HISTORY_LOAD_POOL.start(task)

    def _on_rerun_finished(self, generation: int, result: object) -> None:
        if generation != self._rerun_generation:
            return
        self._rerun_task = None
        self.result_hint.setText("重新运行完成，正在刷新实验记录…")
        self.refresh()

    def _on_rerun_failed(self, generation: int, message: str) -> None:
        if generation != self._rerun_generation:
            return
        self._rerun_task = None
        self.result_hint.setText(f"重新运行失败：{message}")
        self._update_action_button_state()

    def _selected_experiment_id(self) -> str:
        row = self.experiment_table.currentRow()
        item = self.experiment_table.item(row, 0) if row >= 0 else None
        return str(item.data(Qt.UserRole) or "") if item is not None else ""

    def _selected_experiment(self) -> dict | None:
        experiment_id = self._selected_experiment_id()
        return next(
            (item for item in self._experiments if item["id"] == experiment_id),
            None,
        )

    def _update_action_button_state(self) -> None:
        experiment = self._selected_experiment()
        enabled = experiment is not None
        can_show_result = bool(
            enabled
            and experiment["backtest"] == "已完成"
            and experiment["id"] != "VIP100_HISTORY"
        )
        self.result_button.setEnabled(can_show_result)
        self.rerun_button.setEnabled(
            bool(enabled and experiment.get("experiment_id") and self._rerun_task is None)
        )
        self.more_button.setEnabled(enabled)

    def _show_selected_result(self) -> None:
        experiment_id = self._selected_experiment_id()
        if experiment_id:
            self.result_requested.emit(experiment_id)

    def _rerun_selected(self) -> None:
        experiment_id = self._selected_experiment_id()
        if experiment_id:
            self._request_rerun(experiment_id)

    def _show_more_for_selected(self) -> None:
        experiment = self._selected_experiment()
        if experiment:
            self.result_hint.setText(
                "记录详情："
                f"{experiment.get('display_id') or experiment['id']} · "
                f"{self._short_time(experiment.get('created_at'))} · "
                f"{experiment.get('count', '—')} 个条件 · "
                f"{experiment.get('period', '—')} · "
                f"生成{experiment.get('generate', '—')} · "
                f"回测{experiment.get('backtest', '—')}"
            )

    def cancel_pending_tasks(self) -> None:
        self._refresh_generation += 1
        self._rerun_generation += 1
        self._refresh_pending = False
        self._load_task = None
        self._rerun_task = None

    def closeEvent(self, event) -> None:
        self.cancel_pending_tasks()
        super().closeEvent(event)

    def _apply_style(self) -> None:
        self.setStyleSheet(
            "QWidget#StrategyLabExperimentHistoryPage{background:#FFFFFF;color:#172033;}"
            "QFrame#StrategyLabHistoryCard{background:#FFFFFF;border:1px solid #E1EAF3;border-radius:10px;}"
            "QLabel#PageHeaderTitle{background:transparent;color:#172033;font-size:22px;font-weight:700;}"
            "QLabel#PageHeaderSubtitle{background:transparent;color:#7187A2;font-size:13px;}"
            "QLabel#CardTitle{background:transparent;border:0;color:#172033;font-size:16px;font-weight:700;}"
            "QLabel#CardSubtitle{background:transparent;border:0;color:#7890AA;font-size:12px;}"
            "QLabel#StrategyLabHistoryHelper{background:transparent;color:#7890AA;font-size:13px;}"
            "QLabel#StrategyLabHistoryFieldLabel{background:transparent;color:#526B88;font-size:13px;font-weight:650;}"
            "QLabel#StrategyLabHistorySeparator{background:transparent;color:#526B88;font-size:13px;}"
            "QLineEdit#StrategyLabHistorySearch,QLineEdit#StrategyLabHistoryDate,QComboBox#StrategyLabHistoryControl{background:#FFFFFF;color:#172033;border:1px solid #C9D8E8;border-radius:6px;padding:0 10px;min-height:36px;font-size:13px;}"
            "QLineEdit#StrategyLabHistorySearch:focus,QLineEdit#StrategyLabHistoryDate:focus,QComboBox#StrategyLabHistoryControl:focus{border:2px solid #2F80ED;padding:0 9px;}"
            "QPushButton#StrategyLabHistoryRefresh{background:#FFFFFF;color:#526B88;border:1px solid #C9D8E8;border-radius:7px;min-width:38px;min-height:36px;font-size:15px;font-weight:700;}"
            "QPushButton#StrategyLabHistoryRefresh:hover{background:#EEF6FF;color:#1769C2;border-color:#A9C9ED;}"
            "QTableWidget#StrategyLabExperimentTable,QTableWidget#StrategyLabTaskTable{background:#FFFFFF;color:#172033;border:1px solid #E1EAF3;border-radius:5px;gridline-color:transparent;alternate-background-color:#FFFFFF;font-size:14px;}"
            "QTableWidget#StrategyLabExperimentTable QHeaderView::section,QTableWidget#StrategyLabTaskTable QHeaderView::section{background:#F4F8FC;color:#526B88;border:0;border-bottom:1px solid #DDE7F1;padding:9px 6px;font-size:13px;font-weight:650;}"
            "QTableWidget#StrategyLabExperimentTable::item,QTableWidget#StrategyLabTaskTable::item{padding:8px 6px;border-bottom:1px solid #EDF2F7;}"
            "QTableWidget#StrategyLabExperimentTable::item:selected{background:#EAF3FF;color:#172033;}"
            "QWidget#StrategyLabHistoryActions{background:transparent;}"
            "QPushButton#StrategyLabHistoryAction{background:transparent;color:#1769C2;border:0;padding:4px 5px;font-size:12px;font-weight:650;}"
            "QPushButton#StrategyLabHistoryAction:hover{background:#EEF6FF;border-radius:4px;}"
            "QPushButton#StrategyLabHistoryAction:disabled{color:#A0AAB8;}"
            "QPushButton#StrategyLabHistoryMenu{background:transparent;color:#1769C2;border:0;min-width:22px;min-height:26px;font-size:18px;}"
            "QPushButton#StrategyLabHistoryMenu:hover{background:#EEF6FF;border-radius:4px;}"
            "QPushButton#OmissionPageButton{min-height:34px;font-size:13px;}"
            "QLabel#Muted{background:transparent;color:#7D8799;font-size:13px;}"
            "QPushButton#StrategyLabSecondary{background:#FFFFFF;color:#526B88;border:1px solid #C9D8E8;border-radius:7px;padding:0 13px;min-height:36px;font-size:13px;font-weight:600;}"
            "QPushButton#StrategyLabSecondary:hover{background:#EEF6FF;border-color:#A9C9ED;color:#1769C2;}"
        )


__all__ = ["StrategyLabExperimentHistoryPage"]
