from __future__ import annotations

import logging
import time

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.ui.widgets import Card, PageHeader, StatCard, secondary_button
from strategy_lab.data_adapter import StrategyLabReadOnlyAdapter
from strategy_lab.models import StrategyCondition
from strategy_lab.services import StatisticsService
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.sortable import configure_sortable_table
from .ui_tokens import (
    PAGE_MARGIN, PAGE_TOP, PAGE_BOTTOM, CARD_SPACING, TABLE_ROW_HEIGHT,
    format_participation, format_hit, format_miss, format_accuracy,
    format_win_streak, format_loss_streak,
)


_DETAIL_POOL = QThreadPool()
_DETAIL_POOL.setMaxThreadCount(1)
LOGGER = logging.getLogger(__name__)


class _DetailLoadSignals(QObject):
    completed = Signal(object)
    failed = Signal(object)


class _DetailLoadTask(QRunnable):
    def __init__(self, adapter, request_id: int, condition_id: str, period: str, limit: int):
        super().__init__()
        self.setAutoDelete(True)
        self.adapter = adapter
        self.request_id = int(request_id)
        self.condition_id = str(condition_id)
        self.period = str(period)
        self.limit = int(limit)
        self.signals = _DetailLoadSignals()

    def run(self) -> None:
        worker_started_at = time.perf_counter()
        try:
            requested_periods = tuple(dict.fromkeys((self.period, 20, 100, 1000)))
            detail_reader = getattr(self.adapter, "condition_detail_snapshot", None)
            if callable(detail_reader):
                detail = detail_reader(self.condition_id, requested_periods)
                statistics = {
                    window: StatisticsService._normalize_metrics(self.condition_id, window, metrics)
                    for window, metrics in detail["statistics"].items()
                }
                snapshot = detail["snapshot"]
                records = detail["records"][self.period]
            else:
                statistics = StatisticsService(self.adapter).for_conditions(
                    (self.condition_id,), requested_periods
                ).get(self.condition_id, {})
                snapshot = self.adapter.load()
                records = self.adapter.condition_records(self.condition_id, self.limit)
            self.signals.completed.emit({
                "request_id": self.request_id,
                "worker_started_at": worker_started_at,
                "worker_finished_at": time.perf_counter(),
                "condition_id": self.condition_id,
                "period": self.period,
                "metrics": statistics.get(self.period, {}),
                "observations": {
                    window: statistics.get(window, {}) for window in (20, 100, 1000)
                },
                "snapshot": snapshot,
                "records": records,
            })
        except Exception as exc:
            try:
                self.signals.failed.emit({
                    "request_id": self.request_id,
                    "message": f"{type(exc).__name__}: {exc}",
                })
            except RuntimeError:
                return


class StrategyLabPhase2Page(QWidget):
    """UI-only condition detail view for the second Strategy Lab phase."""

    back_requested = Signal()
    saved_requested = Signal(str)

    PERIODS = (
        ("最近20期", 20),
        ("最近50期", 50),
        ("最近100期", 100),
        ("最近1000期", 1000),
        ("全部历史", "all"),
    )

    def __init__(self, condition: dict | None = None, parent=None, data_adapter=None, storage=None, defer_initial_refresh=False, compact=False):
        super().__init__(parent)
        self.compact = bool(compact)
        self.setObjectName("StrategyLabPhase2Page")
        self.condition = dict(condition or {})
        self.condition.setdefault("display_id", self.condition.get("id", ""))
        raw_params = self.condition.get("params")
        self._condition_params = dict(raw_params) if isinstance(raw_params, dict) else {}
        self.condition["name"] = self._condition_name(self.condition.get("name"), self.condition.get("id"))
        self.condition["params"] = self._display_source(self.condition.get("params"))
        self.data_adapter = data_adapter or StrategyLabReadOnlyAdapter()
        self.storage = storage or StrategyLabStorage(self.data_adapter.lab_storage_path)
        self.statistics = StatisticsService(self.data_adapter)
        self._saved = False
        self._refresh_task = None
        self._refresh_request_id = 0
        self._active_request_id = None
        self._active_request_key = None
        self._pending_request = None
        self._refresh_started_at = 0.0
        self.last_refresh_timing: dict[str, float] = {}
        self._build_ui()
        self._apply_style()
        if not defer_initial_refresh:
            self._refresh_period()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20 if self.compact else PAGE_MARGIN, 14 if self.compact else PAGE_TOP, 20 if self.compact else PAGE_MARGIN, 16 if self.compact else PAGE_BOTTOM)
        root.setSpacing(10 if self.compact else CARD_SPACING)

        header_row = QHBoxLayout()
        self.page_header = PageHeader("条件详情", "" if self.compact else "查看单个条件的周期表现与逐期记录")
        header_row.addWidget(self.page_header, 1)
        root.addLayout(header_row)

        summary_card = self._build_summary_card()
        if self.compact:
            self.saved_badge.setFixedSize(104, 38)
            self.saved_badge.setAlignment(Qt.AlignCenter)
            self.save_button.setFixedSize(104, 38)
            header_row.addWidget(self.saved_badge, 0, Qt.AlignVCenter)
            header_row.addWidget(self.save_button, 0, Qt.AlignVCenter)
        root.addWidget(summary_card)
        root.addWidget(self._build_statistics_card())
        root.addWidget(self._build_records_card(), 1)

    @staticmethod
    def _condition_name(value: object, fallback: object = "") -> str:
        return str(value or fallback or "未命名条件")

    @staticmethod
    def _display_source(value: object) -> str:
        text = str(value or "")
        if not text or text.startswith("真实来源") or text.startswith("历史来源"):
            return "历史数据"
        return text if not isinstance(value, dict) else "历史数据"

    def _build_summary_card(self) -> QFrame:
        card = Card()
        card.setObjectName("StrategyLabPhase2Card")
        layout = card.layout_body

        heading = QHBoxLayout()
        title = QLabel("条件信息")
        title.setObjectName("StrategyLabDetailSectionTitle")
        heading.addWidget(title)
        heading.addStretch()
        self.saved_badge = QLabel("未保存")
        self.saved_badge.setObjectName("StrategyLabSavedBadge")
        heading.addWidget(self.saved_badge)
        self.save_button = QPushButton("保存条件")
        self.save_button.setObjectName("StrategyLabPrimary")
        self.save_button.setMinimumWidth(104)
        self.save_button.clicked.connect(self._save_condition)
        heading.addWidget(self.save_button)
        if not self.compact:
            layout.addLayout(heading)
        else:
            # The save controls are placed in the dialog title row.
            heading.removeWidget(self.saved_badge)
            heading.removeWidget(self.save_button)
            title.deleteLater()

        detail_row = QHBoxLayout()
        detail_row.setSpacing(16 if self.compact else 34)
        for label, key in (
            ("条件编号", "display_id"),
            ("条件名称", "name"),
            ("条件参数", "params"),
            ("下一期预测", "prediction"),
            ("当前状态", "status"),
        ):
            block = QFrame(card)
            block.setObjectName("StrategyLabDetailMetric")
            body = QVBoxLayout(block)
            body.setContentsMargins(0, 0, 0, 0)
            body.setSpacing(3)
            caption = QLabel("条件参数" if self.compact and key == "name" else label)
            caption.setObjectName("StrategyLabMetricLabel")
            value = QLabel(str(self.condition.get(key, "预留")))
            value.setObjectName("StrategyLabMetricValue")
            value.setWordWrap(key == "params")
            if self.compact:
                value.setToolTip(value.text())
                if key in {"name", "params"}:
                    value.setMinimumWidth(0)
                    value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                    value.setMaximumHeight(40)
                    value.setWordWrap(True)
            body.addWidget(caption)
            body.addWidget(value)
            if self.compact and key in {"display_id", "params"}:
                block.hide()
            else:
                detail_row.addWidget(block, 4 if self.compact and key == "name" else 1)
            setattr(self, f"detail_{key}", value)
            if key == "display_id":
                self.detail_id = value
                value.setToolTip(str(self.condition.get("id") or ""))
        layout.addLayout(detail_row)
        return card

    def _build_statistics_card(self) -> QFrame:
        card = Card()
        card.setObjectName("StrategyLabPhase2Card")
        layout = card.layout_body

        toolbar = QHBoxLayout()
        title = QLabel("周期表现分析")
        title.setObjectName("StrategyLabDetailSectionTitle")
        toolbar.addWidget(title)
        toolbar.addSpacing(18)
        label = QLabel("查看周期")
        label.setObjectName("StrategyLabFieldLabel")
        toolbar.addWidget(label)
        self.period_selector = QComboBox()
        self.period_selector.setObjectName("StrategyLabControl")
        for text, value in self.PERIODS:
            self.period_selector.addItem(text, value)
        self.period_selector.setCurrentText("最近100期")
        self.period_selector.setMinimumWidth(132)
        self.period_selector.currentIndexChanged.connect(self._refresh_period)
        toolbar.addWidget(self.period_selector)
        self.period_hint = QLabel("仅展示当前选中周期")
        self.period_hint.setObjectName("StrategyLabHelper")
        toolbar.addWidget(self.period_hint)
        toolbar.addStretch()
        layout.addLayout(toolbar)

        stats_row = QGridLayout() if self.compact else QHBoxLayout()
        self._compact_stats_layout = stats_row if self.compact else None
        stats_row.setSpacing(10)
        self.stat_cards: dict[str, StatCard] = {}
        for key, title_text in (
            ("runs", "参与次数"),
            ("hits", "命中次数"),
            ("errors", "错误次数"),
            ("accuracy", "准确率"),
            ("win", "最大连中"),
            ("loss", "最大连错"),
            ("streak", "当前连续状态"),
        ):
            stat = StatCard(title_text, "—", compact=True)
            stat.setObjectName("StrategyLabPhase2Stat")
            stat.setFixedHeight(66)
            stat_layout = stat.layout()
            stat_layout.setContentsMargins(10, 4, 10, 4)
            stat_layout.setSpacing(2)
            stat.setMinimumWidth(112)
            if self.compact:
                stats_row.addWidget(stat, 0, len(self.stat_cards))
            else:
                stats_row.addWidget(stat, 1)
            self.stat_cards[key] = stat
        layout.addLayout(stats_row)
        observations = self._build_observation_row()
        if not self.compact:
            layout.addLayout(observations)
        else:
            # Keep the existing values/data contract without taking table space.
            host = QWidget(card)
            host.setLayout(observations)
            host.hide()
        if self.compact:
            layout.setContentsMargins(12, 8, 12, 8)
            layout.setSpacing(6)
            for stat in self.stat_cards.values():
                stat.setFixedHeight(54)
                stat.setMinimumWidth(0)
        return card

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        grid = getattr(self, "_compact_stats_layout", None)
        if grid is not None:
            columns = 7 if self.width() >= 1100 else 4
            if getattr(self, "_stats_columns", None) != columns:
                self._stats_columns = columns
                for index, stat in enumerate(self.stat_cards.values()):
                    grid.removeWidget(stat)
                    grid.addWidget(stat, index // columns, index % columns)

    def _build_observation_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        self.observation_values: dict[str, QLabel] = {}
        for key, title, period, value in (
            ("short", "短期观察", "最近20期", "—"),
            ("medium", "中期观察", "最近100期", "—"),
            ("long", "长期观察", "最近1000期", "—"),
        ):
            block = QFrame()
            block.setObjectName("StrategyLabObservationItem")
            body = QVBoxLayout(block)
            body.setContentsMargins(10, 8, 10, 8)
            body.setSpacing(2)
            heading = QLabel(title)
            heading.setObjectName("StrategyLabMetricLabel")
            range_label = QLabel(period)
            range_label.setObjectName("StrategyLabHelper")
            result = QLabel(value)
            result.setObjectName("StrategyLabObservationValue")
            body.addWidget(heading)
            body.addWidget(range_label)
            body.addWidget(result)
            row.addWidget(block, 1)
            self.observation_values[key] = result
        return row

    def _build_records_card(self) -> QFrame:
        card = Card()
        card.setObjectName("StrategyLabPhase2Card")
        layout = card.layout_body
        toolbar = QHBoxLayout()
        title = QLabel("逐期记录")
        title.setObjectName("StrategyLabDetailSectionTitle")
        toolbar.addWidget(title)
        toolbar.addStretch()
        self.record_hint = QLabel("等待真实观察记录")
        self.record_hint.setObjectName("StrategyLabHelper")
        toolbar.addWidget(self.record_hint)
        layout.addLayout(toolbar)

        self.record_table = QTableWidget(0, 4)
        self.record_table.setObjectName("StrategyLabRecordTable")
        self.record_table.setHorizontalHeaderLabels(
            ("期号", "预测", "实际开奖", "结果")
        )
        self.record_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.record_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.record_table.setSelectionMode(QTableWidget.SingleSelection)
        self.record_table.verticalHeader().setVisible(False)
        self.record_table.setAlternatingRowColors(True)
        self.record_table.setMinimumHeight(250)
        self.record_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        header = self.record_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignCenter)
        header.setSectionResizeMode(QHeaderView.Stretch)
        self.record_sort = configure_sortable_table(
            self.record_table,
            range(4),
            identity_column=0,
        )
        if self.compact:
            # The shared sorting header reserves extra space on the right.
            # Keep this table's headings on the same centre line as its cells.
            header.setStyleSheet("QHeaderView::section{padding-left:6px;padding-right:6px;}")
        layout.addWidget(self.record_table, 1)
        return card

    def _refresh_period(self, *_args) -> None:
        period = self.period_selector.currentText()
        selected = self.period_selector.currentData()
        limit = 50000 if selected == "all" else int(selected or 100)
        condition_id = str(self.condition.get("id") or "")
        request_key = (condition_id, period, limit)
        self.period_hint.setText(f"正在后台读取：{period}")
        if self._refresh_task is not None:
            if request_key == self._active_request_key or (
                self._pending_request is not None
                and request_key == self._pending_request[-1]
            ):
                return
            self._refresh_request_id += 1
            self._pending_request = (
                self._refresh_request_id,
                condition_id,
                period,
                limit,
                request_key,
            )
            return
        self._refresh_request_id += 1
        self._start_refresh(
            self._refresh_request_id, condition_id, period, limit, request_key
        )

    def _start_refresh(
        self,
        request_id: int,
        condition_id: str,
        period: str,
        limit: int,
        request_key,
    ) -> None:
        self._refresh_started_at = time.perf_counter()
        task = _DetailLoadTask(
            self.data_adapter, request_id, condition_id, period, limit
        )
        self._refresh_task = task
        self._active_request_id = int(request_id)
        self._active_request_key = request_key
        task.signals.completed.connect(self._refresh_completed)
        task.signals.failed.connect(self._refresh_failed)
        _DETAIL_POOL.start(task)

    def _start_pending_refresh(self) -> None:
        pending = self._pending_request
        self._pending_request = None
        if pending is not None:
            self._start_refresh(*pending)

    @Slot(object)
    def _refresh_completed(self, payload: dict) -> None:
        request_id = int(payload.get("request_id") or -1)
        if request_id != self._active_request_id:
            return
        self._refresh_task = None
        self._active_request_id = None
        self._active_request_key = None
        if (
            request_id == self._refresh_request_id
            and str(payload.get("condition_id") or "") == str(self.condition.get("id") or "")
        ):
            self._apply_refresh_payload(payload)
        self._start_pending_refresh()

    @Slot(object)
    def _refresh_failed(self, payload: dict) -> None:
        request_id = int(payload.get("request_id") or -1)
        if request_id != self._active_request_id:
            return
        self._refresh_task = None
        self._active_request_id = None
        self._active_request_key = None
        if request_id == self._refresh_request_id:
            self.period_hint.setText(
                f"读取失败：{payload.get('message') or '未知错误'}"
            )
        self._start_pending_refresh()

    def _apply_refresh_payload(self, payload: dict) -> None:
        apply_started_at = time.perf_counter()
        period = str(payload.get("period") or self.period_selector.currentText())
        metrics = dict(payload.get("metrics") or {})
        participation = metrics.get("participation_count", 0)
        values = (
            format_participation(participation),
            format_hit(metrics.get("hit_count")),
            format_miss(metrics.get("miss_count")),
            format_accuracy(metrics.get("accuracy"), participation),
            format_win_streak(metrics.get("max_hit_streak"), participation),
            format_loss_streak(metrics.get("max_miss_streak"), participation),
            metrics.get("streak") or "—",
        )
        for key, value in zip(self.stat_cards, values):
            self.stat_cards[key].set_value(value)
        observations = dict(payload.get("observations") or {})
        for key, window in (("short", 20), ("medium", 100), ("long", 1000)):
            observation = dict(observations.get(window) or {})
            self.observation_values[key].setText(
                format_accuracy(observation.get("accuracy"), observation.get("participation_count"))
            )
        source = dict(payload.get("snapshot") or {})
        if source.get("available"):
            self.period_hint.setText(
                f"当前查看：{period} · 真实历史 {source['latest_issue']} · 只读"
            )
        else:
            self.period_hint.setText("数据不完整，未写入任何数据")
        self._render_records(list(payload.get("records") or ()))
        applied_at = time.perf_counter()
        worker_started_at = float(payload.get("worker_started_at") or self._refresh_started_at)
        worker_finished_at = float(payload.get("worker_finished_at") or apply_started_at)
        self.last_refresh_timing = {
            "request_to_worker_ms": round(max(0.0, worker_started_at - self._refresh_started_at) * 1000, 3),
            "worker_ms": round(max(0.0, worker_finished_at - worker_started_at) * 1000, 3),
            "queue_to_apply_ms": round(max(0.0, apply_started_at - worker_finished_at) * 1000, 3),
            "gui_apply_ms": round(max(0.0, applied_at - apply_started_at) * 1000, 3),
            "total_ms": round(max(0.0, applied_at - self._refresh_started_at) * 1000, 3),
        }
        LOGGER.info("strategy lab detail refresh timing=%s", self.last_refresh_timing)

    def refresh_period(self) -> None:
        self._refresh_period()

    def _render_records(self, records) -> None:
        self.record_sort.begin_refresh()
        self.record_table.clearContents()
        self.record_table.setRowCount(len(records))
        if not records:
            self.record_hint.setText("暂无逐期记录")
            self.record_table.setToolTip("当前周期暂无逐期记录。")
        else:
            self.record_hint.setText("真实历史记录 · 只读")
        for row, values in enumerate(records):
            self.record_table.setRowHeight(row, 32 if self.compact else TABLE_ROW_HEIGHT)
            source_values = tuple(values)
            display_values = (
                (source_values[0], source_values[2], source_values[3], source_values[4])
                if len(source_values) >= 5
                else source_values[:4]
            )
            for column, value in enumerate(display_values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignCenter)
                self.record_table.setItem(row, column, item)
        self.record_sort.complete_refresh()

    def cancel_pending_tasks(self) -> None:
        self._refresh_request_id += 1
        self._refresh_task = None
        self._active_request_id = None
        self._active_request_key = None
        self._pending_request = None

    def closeEvent(self, event) -> None:
        self.cancel_pending_tasks()
        super().closeEvent(event)

    def _save_condition(self) -> None:
        condition_id = str(self.condition.get("id") or "").strip()
        if not condition_id:
            self.record_hint.setText("条件保存失败")
            return
        if self._condition_params:
            self.storage.save_generated_conditions(
                [StrategyCondition(
                    condition_id,
                    str(self.condition.get("name") or condition_id),
                    self._condition_params,
                )],
                test_period=self.period_selector.currentText(),
                status="PASS",
            )
        self.storage.set_condition_state(
            condition_id, favorite=1, active=1, deleted=0
        )
        self._saved = True
        self.saved_badge.setText("已保存")
        self.saved_badge.setProperty("state", "saved")
        self.saved_badge.style().unpolish(self.saved_badge)
        self.saved_badge.style().polish(self.saved_badge)
        self.save_button.setText("已保存")
        self.save_button.setEnabled(False)
        self.record_hint.setText("条件已保存")
        self.saved_requested.emit(condition_id)

    def set_condition(self, condition: dict) -> None:
        self.condition = dict(condition)
        self.condition.setdefault("display_id", self.condition.get("id", ""))
        raw_params = self.condition.get("params")
        self._condition_params = dict(raw_params) if isinstance(raw_params, dict) else {}
        self.condition["name"] = self._condition_name(self.condition.get("name"), self.condition.get("id"))
        self.condition["params"] = self._display_source(self.condition.get("params"))
        for key in ("display_id", "name", "params", "prediction", "status"):
            getattr(self, f"detail_{key}").setText(str(self.condition.get(key, "预留")))
            getattr(self, f"detail_{key}").setToolTip(str(self.condition.get(key, "")))
        if self.compact:
            self.page_header.title_label.setText(f"条件详情 · {self.condition['display_id']}")
            self.detail_name.setToolTip(
                f"{self.condition['name']}\n{self.condition.get('params') or ''}"
            )
        self.detail_id = self.detail_display_id
        self.detail_id.setToolTip(str(self.condition.get("id") or ""))
        self._saved = False
        self.saved_badge.setText("未保存")
        self.saved_badge.setProperty("state", "")
        self.save_button.setText("保存条件")
        self.save_button.setEnabled(True)
        self.saved_badge.style().unpolish(self.saved_badge)
        self.saved_badge.style().polish(self.saved_badge)
        self._refresh_period()

    def _apply_style(self) -> None:
        self.setStyleSheet(
            "QWidget#StrategyLabPhase2Page{background:#FFFFFF;color:#172033;}"
            "QFrame#StrategyLabPhase2Card{background:#FFFFFF;border:1px solid #E3E8EF;border-radius:8px;}"
            "QLabel#PageHeaderTitle,QLabel#PageHeaderSubtitle{background:transparent;border:0;}"
            "QLabel#StrategyLabDetailSectionTitle{background:transparent;color:#172033;font-size:16px;font-weight:700;}"
            "QLabel#StrategyLabMetricLabel,QLabel#StrategyLabFieldLabel{background:transparent;color:#526176;font-size:12px;font-weight:600;}"
            "QLabel#StrategyLabMetricValue{background:transparent;color:#172033;font-size:14px;font-weight:600;}"
            "QLabel#StrategyLabHelper{background:transparent;color:#7D8799;font-size:12px;}"
            "QComboBox#StrategyLabControl{background:#FFFFFF;color:#172033;border:1px solid #CBD5E1;border-radius:6px;padding:0 10px;min-height:36px;}"
            "QComboBox#StrategyLabControl:hover{border-color:#1769C2;}"
            "QPushButton#StrategyLabPrimary{background:#1769C2;color:#FFFFFF;border:1px solid #1769C2;border-radius:6px;padding:0 15px;min-height:36px;font-weight:600;}"
            "QPushButton#StrategyLabPrimary:hover{background:#12569E;border-color:#12569E;}"
            "QPushButton#StrategyLabPrimary:disabled{background:#EAF8F1;color:#16834B;border-color:#B9E6CC;}"
            "QPushButton#StrategyLabSecondary{background:#FFFFFF;color:#526176;border:1px solid #CBD5E1;border-radius:6px;padding:0 12px;min-height:36px;}"
            "QPushButton#StrategyLabSecondary:hover{background:#F5F9FD;border-color:#1769C2;color:#1769C2;}"
            "QLabel#StrategyLabSavedBadge{background:#F1F5F9;color:#526176;border:1px solid #CBD5E1;border-radius:5px;padding:5px 12px;font-weight:600;}"
            "QLabel#StrategyLabSavedBadge[state='saved']{background:#EAF8F1;color:#16834B;border-color:#B9E6CC;}"
            "QFrame#StrategyLabDetailMetric{background:transparent;border-left:1px solid #E3E8EF;padding-left:12px;}"
            "QLabel#CardTitle,QLabel#CardSubtitle{background:transparent;border:0;}"
            "QFrame#StrategyLabPhase2Stat{background:#F1F5F9;border:1px solid #DCE5EE;border-radius:6px;}"
            "QFrame#StrategyLabPhase2Stat QLabel#CardTitle,QFrame#StrategyLabPhase2Stat QLabel#CardSubtitle,QFrame#StrategyLabPhase2Stat QLabel#StatNumber,QFrame#StrategyLabPhase2Stat QLabel#StatusValue{background:#F1F5F9;}"
            "QFrame#StrategyLabObservationItem{background:#F8FAFC;border:1px solid #E8EEF4;border-radius:6px;}"
            "QLabel#StrategyLabObservationValue{background:transparent;color:#1769C2;font-size:16px;font-weight:700;}"
            "QTableWidget#StrategyLabRecordTable{background:#FFFFFF;color:#172033;border:1px solid #E3E8EF;border-radius:6px;gridline-color:#EEF2F6;}"
            "QTableWidget#StrategyLabRecordTable QHeaderView::section{background:#F8FAFC;color:#526176;border:0;border-bottom:1px solid #CBD5E1;padding:8px 6px;font-size:12px;font-weight:600;}"
            "QTableWidget#StrategyLabRecordTable::item{padding:7px 6px;border-bottom:1px solid #EEF2F6;}"
            "QTableWidget#StrategyLabRecordTable::item:selected{background:#EEF6FF;color:#172033;}"
        )
        if self.compact:
            self.saved_badge.setStyleSheet(
                "QLabel#StrategyLabSavedBadge{border:0;border-radius:6px;padding:0;}"
            )


class StrategyLabDetailDialog(QDialog):
    """Reusable modal presentation; closing never navigates the parent table."""

    def __init__(self, *, data_adapter, storage, parent=None):
        # Use Windows' standard caption control, as the main window does.
        super().__init__(parent, Qt.Window | Qt.CustomizeWindowHint |
                         Qt.WindowTitleHint | Qt.WindowSystemMenuHint |
                         Qt.WindowCloseButtonHint)
        self.setObjectName("StrategyLabDetailDialog")
        self.setWindowTitle("条件详情")
        self.setWindowModality(Qt.WindowModal)
        self.setModal(True)
        self.setStyleSheet("QDialog#StrategyLabDetailDialog{background:#FFFFFF;border:1px solid #DCE8F6;border-radius:8px;}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        self.page = StrategyLabPhase2Page(
            parent=self, data_adapter=data_adapter, storage=storage,
            defer_initial_refresh=True, compact=True,
        )
        layout.addWidget(self.page)
        self.page.back_requested.connect(self.reject)

    def present(self) -> None:
        owner = self.parentWidget().window()
        available = owner.screen().availableGeometry()
        bounds = owner.frameGeometry().intersected(available)
        width = min(available.width() - 24, max(740, int(bounds.width() * .90)))
        height = min(available.height() - 24, max(560, int(bounds.height() * .90)))
        self.resize(width, height)
        self.move(
            max(available.left(), min(bounds.center().x() - width // 2, available.right() - width)),
            max(available.top(), min(bounds.center().y() - height // 2, available.bottom() - height)),
        )
        self.show()
        frame = self.frameGeometry()
        frame_width = frame.width() - self.width()
        frame_height = frame.height() - self.height()
        self.resize(min(width, available.width() - 24 - frame_width),
                    min(height, available.height() - 24 - frame_height))
        frame = self.frameGeometry()
        self.move(
            max(available.left(), min(bounds.center().x() - frame.width() // 2,
                                      available.right() - frame.width() + 1)),
            max(available.top(), min(bounds.center().y() - frame.height() // 2,
                                     available.bottom() - frame.height() + 1)),
        )
        self.raise_()
        self.activateWindow()

    def done(self, result: int) -> None:
        self.page.cancel_pending_tasks()
        super().done(result)

    def closeEvent(self, event) -> None:
        self.page.cancel_pending_tasks()
        super().closeEvent(event)


__all__ = ["StrategyLabPhase2Page", "StrategyLabDetailDialog"]
