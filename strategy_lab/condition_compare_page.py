from __future__ import annotations

import logging
import time

from PySide6.QtCore import QObject, QRect, QRunnable, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QBrush, QColor, QPainter
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.ui.widgets import Card, PageHeader, secondary_button
from strategy_lab.data_adapter import StrategyLabReadOnlyAdapter
from strategy_lab.services import StatisticsService
from strategy_lab.sortable import configure_sortable_table, set_sort_value
from strategy_lab.ui_tokens import (
    PAGE_MARGIN, PAGE_TOP, PAGE_BOTTOM, CARD_SPACING, BADGE_HEIGHT,
    TABLE_ROW_HEIGHT, format_participation, format_hit, format_miss,
    format_accuracy, format_win_streak, format_loss_streak,
)


_COMPARE_POOL = QThreadPool()
_COMPARE_POOL.setMaxThreadCount(1)
LOGGER = logging.getLogger(__name__)


class _CompareBadgeDelegate(QStyledItemDelegate):
    """Draw compact labels on the exact center of their table cell."""

    def __init__(self, kind: str, parent=None) -> None:
        super().__init__(parent)
        self.kind = str(kind)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        base = QStyleOptionViewItem(option)
        self.initStyleOption(base, index)
        text = base.text
        base.text = ""
        style = base.widget.style() if base.widget is not None else None
        if style is not None:
            style.drawControl(QStyle.CE_ItemViewItem, base, painter, base.widget)

        if self.kind == "status":
            background, foreground, minimum_width = "#DDF7EC", "#18A46A", 92
        else:
            blue = text in ("大", "小", "小单+大双")
            background = "#E5F0FF" if blue else "#FFF1D4"
            foreground = "#1769F5" if blue else "#D48500"
            minimum_width = 76

        width = min(
            max(0, option.rect.width() - 16),
            max(minimum_width, option.fontMetrics.horizontalAdvance(text) + 20),
        )
        height = min(BADGE_HEIGHT, max(0, option.rect.height() - 8))
        badge = QRect(0, 0, width, height)
        badge.moveCenter(option.rect.center())
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(background))
        painter.drawRoundedRect(badge, 4, 4)
        painter.setPen(QColor(foreground))
        painter.setFont(option.font)
        painter.drawText(badge, Qt.AlignCenter | Qt.TextSingleLine, text)
        painter.restore()


class _CompareLoadSignals(QObject):
    completed = Signal(object)
    failed = Signal(object)


class _CompareLoadTask(QRunnable):
    def __init__(self, adapter, request_id: int, period: str, selected_ids, force: bool):
        super().__init__()
        self.setAutoDelete(True)
        self.adapter = adapter
        self.request_id = int(request_id)
        self.period = str(period)
        self.selected_ids = tuple(selected_ids)
        self.force = bool(force)
        self.signals = _CompareLoadSignals()

    def run(self) -> None:
        worker_started_at = time.perf_counter()
        try:
            snapshot = self.adapter.load(force=self.force)
            conditions = list(snapshot.get("conditions") or ())
            available_ids = [str(item.get("id") or "") for item in conditions]
            selected_ids = [value for value in self.selected_ids if value in available_ids]
            if not selected_ids:
                defaults = [value for value in ("C-001", "C-020", "C-056") if value in available_ids]
                selected_ids = defaults[:3] or available_ids[:3]
            selected_ids = selected_ids[:5]
            statistics = StatisticsService(self.adapter).for_conditions(
                selected_ids, (self.period,)
            )
            self.signals.completed.emit({
                "request_id": self.request_id,
                "worker_started_at": worker_started_at,
                "worker_finished_at": time.perf_counter(),
                "period": self.period,
                "conditions": conditions,
                "selected_ids": selected_ids,
                "metrics": {
                    condition_id: statistics.get(condition_id, {}).get(self.period, {})
                    for condition_id in selected_ids
                },
            })
        except Exception as exc:
            try:
                self.signals.failed.emit({
                    "request_id": self.request_id,
                    "message": f"{type(exc).__name__}: {exc}",
                })
            except RuntimeError:
                return


class StrategyLabConditionComparePage(QWidget):
    """UI-only comparison workspace for multiple saved conditions."""

    back_requested = Signal()

    CONDITIONS = ()
    PERIODS = ("最近20期", "最近50期", "最近100期", "最近1000期", "全部历史")

    def __init__(self, parent=None, data_adapter=None, defer_initial_load=False):
        super().__init__(parent)
        self.setObjectName("StrategyLabConditionComparePage")
        self._defer_initial_load = bool(defer_initial_load)
        self.data_adapter = data_adapter or StrategyLabReadOnlyAdapter()
        self.statistics = StatisticsService(self.data_adapter)
        self._condition_rows = []
        self._load_task = None
        self._load_request_id = 0
        self._active_request_id = None
        self._active_request_key = None
        self._pending_request = None
        self._refresh_started_at = 0.0
        self.last_refresh_timing: dict[str, float] = {}
        default_ids = ("C-001", "C-020", "C-056")
        available_ids = {item["id"] for item in self._condition_rows}
        self._selected_ids = [item for item in default_ids if item in available_ids][:3]
        if not self._selected_ids and self._condition_rows:
            self._selected_ids = [item["id"] for item in self._condition_rows[:3]]
        self._build_ui()
        self._apply_style()
        if not getattr(self, "_defer_initial_load", False):
            self.refresh()

    def refresh(self, *, force: bool = False) -> None:
        self._request_refresh(force=force)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(PAGE_MARGIN, PAGE_TOP, PAGE_MARGIN, PAGE_BOTTOM)
        root.setSpacing(CARD_SPACING)

        header = QHBoxLayout()
        header.setSizeConstraint(QHBoxLayout.SetFixedSize)
        header.addWidget(PageHeader("条件对比中心", "同时查看多个条件在同一周期内的表现"), 1)
        root.addLayout(header)
        root.addWidget(self._build_selection_card())
        root.addWidget(self._build_compare_card(), 1)

    def _build_selection_card(self) -> QFrame:
        card = Card()
        card.setObjectName("StrategyLabCompareCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        banner = self._section_banner("▣", "选择条件", "最多同时对比 5 个条件，不进行排名或推荐")
        card.layout_body.addWidget(banner)

        controls = QHBoxLayout()
        controls.setContentsMargins(8, 8, 8, 8)
        controls.setSpacing(14)
        label = QLabel("添加条件")
        label.setObjectName("StrategyLabCompareFieldLabel")
        controls.addWidget(label)
        self.condition_selector = QComboBox()
        self.condition_selector.setObjectName("StrategyLabCompareControl")
        ids = [item["id"] for item in self._condition_rows]
        self.condition_selector.addItems(ids or ["暂无条件"])
        self.condition_selector.setEnabled(bool(ids))
        self.condition_selector.setMinimumWidth(238)
        # Keep long condition lists inside a compact popup with its own scroll.
        self.condition_selector.setMaxVisibleItems(8)
        self.condition_selector.view().setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        controls.addWidget(self.condition_selector)
        self.add_button = QPushButton("＋  添加条件")
        self.add_button.setObjectName("StrategyLabPrimary")
        self.add_button.setMinimumWidth(154)
        self.add_button.clicked.connect(self._add_condition)
        controls.addWidget(self.add_button)

        divider = QFrame()
        divider.setObjectName("StrategyLabCompareDivider")
        divider.setFrameShape(QFrame.VLine)
        divider.setFixedHeight(34)
        controls.addWidget(divider)

        period_label = QLabel("对比周期")
        period_label.setObjectName("StrategyLabCompareFieldLabel")
        controls.addWidget(period_label)
        self.period_selector = QComboBox()
        self.period_selector.setObjectName("StrategyLabCompareControl")
        self.period_selector.addItems(self.PERIODS)
        self.period_selector.setCurrentText("最近100期")
        self.period_selector.setMinimumWidth(256)
        self.period_selector.currentIndexChanged.connect(self._refresh_selected)
        controls.addWidget(self.period_selector)
        controls.addStretch()
        self.selection_hint = QLabel("已选择 3 个条件")
        self.selection_hint.setObjectName("StrategyLabCompareHelper")
        self.selection_hint.setVisible(False)
        controls.addWidget(self.selection_hint)
        card.layout_body.addLayout(controls)
        return card

    def _build_compare_card(self) -> QFrame:
        card = Card()
        card.setObjectName("StrategyLabCompareCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        heading = QHBoxLayout()
        heading.setContentsMargins(8, 0, 8, 8)
        heading.addWidget(self._section_banner("▥", "条件表现对比", "仅展示真实条件的回测与预测结果"))
        heading.addStretch()
        self.period_hint = QLabel("▣  当前周期：最近100期")
        self.period_hint.setObjectName("StrategyLabComparePeriodBadge")
        self.period_hint.setAlignment(Qt.AlignCenter)
        heading.addWidget(self.period_hint)
        card.layout_body.addLayout(heading)

        self.compare_table = QTableWidget(0, 9)
        self.compare_table.setObjectName("StrategyLabCompareTable")
        self.compare_table.setToolTip("统计数字按当前周期实时计算。")
        self.compare_table.setHorizontalHeaderLabels(
            ("条件编号", "参与次数", "命中次数", "错误次数", "准确率", "最大连中", "最大连错", "下一期预测", "状态")
        )
        self.compare_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.compare_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.compare_table.setSelectionMode(QTableWidget.SingleSelection)
        self.compare_table.verticalHeader().setVisible(False)
        self.compare_table.verticalHeader().setMinimumSectionSize(TABLE_ROW_HEIGHT)
        self.compare_table.verticalHeader().setDefaultSectionSize(TABLE_ROW_HEIGHT)
        self.compare_table.setAlternatingRowColors(False)
        self.compare_table.setMinimumHeight(286)
        self.compare_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.compare_table.setItemDelegateForColumn(
            7, _CompareBadgeDelegate("prediction", self.compare_table)
        )
        self.compare_table.setItemDelegateForColumn(
            8, _CompareBadgeDelegate("status", self.compare_table)
        )
        header = self.compare_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignCenter)
        header.setMinimumSectionSize(86)
        header.setSectionResizeMode(QHeaderView.Stretch)
        self.compare_sort = configure_sortable_table(
            self.compare_table,
            range(7),
            identity_column=0,
        )
        card.layout_body.addWidget(self.compare_table, 1)
        return card

    @staticmethod
    def _section_banner(icon: str, title: str, subtitle: str) -> QFrame:
        banner = QFrame()
        banner.setObjectName("StrategyLabCompareBanner")
        layout = QHBoxLayout(banner)
        layout.setContentsMargins(0, 4, 12, 4)
        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(1)
        title_label = QLabel(title)
        title_label.setObjectName("StrategyLabCompareBannerTitle")
        text_layout.addWidget(title_label)
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("StrategyLabCompareBannerSubtitle")
        text_layout.addWidget(subtitle_label)
        layout.addLayout(text_layout)
        return banner

    def _add_condition(self) -> None:
        condition_id = self.condition_selector.currentData()
        if condition_id not in self._selected_ids and len(self._selected_ids) < 5:
            self._selected_ids.append(str(condition_id))
        self._refresh_selected()

    def _remove_condition(self, condition_id: str) -> None:
        if len(self._selected_ids) > 1 and condition_id in self._selected_ids:
            self._selected_ids.remove(condition_id)
        self._refresh_selected()

    def _refresh_selected(self, *_args) -> None:
        self._request_refresh()

    def _request_refresh(self, *, force: bool = False) -> None:
        period = self.period_selector.currentText()
        self.selection_hint.setText(f"已选择 {len(self._selected_ids)} 个条件")
        self.period_hint.setText(f"▣  当前周期：{period}")
        request_key = (period, tuple(self._selected_ids), bool(force))
        if self._load_task is not None:
            if request_key == self._active_request_key or (
                self._pending_request is not None
                and request_key == self._pending_request[-1]
            ):
                return
            self._load_request_id += 1
            self._pending_request = (
                self._load_request_id,
                period,
                tuple(self._selected_ids),
                bool(force),
                request_key,
            )
            return
        self._load_request_id += 1
        self._start_refresh(
            self._load_request_id,
            period,
            tuple(self._selected_ids),
            bool(force),
            request_key,
        )

    def _start_refresh(
        self,
        request_id: int,
        period: str,
        selected_ids,
        force: bool,
        request_key,
    ) -> None:
        self._refresh_started_at = time.perf_counter()
        task = _CompareLoadTask(
            self.data_adapter, request_id, period, selected_ids, force
        )
        self._load_task = task
        self._active_request_id = int(request_id)
        self._active_request_key = request_key
        task.signals.completed.connect(self._refresh_completed)
        task.signals.failed.connect(self._refresh_failed)
        _COMPARE_POOL.start(task)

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
        self._load_task = None
        self._active_request_id = None
        self._active_request_key = None
        if request_id == self._load_request_id:
            self._apply_refresh_payload(payload)
        self._start_pending_refresh()

    @Slot(object)
    def _refresh_failed(self, payload: dict) -> None:
        request_id = int(payload.get("request_id") or -1)
        if request_id != self._active_request_id:
            return
        self._load_task = None
        self._active_request_id = None
        self._active_request_key = None
        if request_id == self._load_request_id:
            self.period_hint.setText(
                f"读取失败：{payload.get('message') or '未知错误'}"
            )
        self._start_pending_refresh()

    def _apply_refresh_payload(self, payload: dict) -> None:
        apply_started_at = time.perf_counter()
        self._condition_rows = list(payload.get("conditions") or ())
        self._selected_ids = list(payload.get("selected_ids") or ())
        metrics_by_id = dict(payload.get("metrics") or {})
        period = str(payload.get("period") or self.period_selector.currentText())
        current = self.condition_selector.currentData()
        ids = [item["id"] for item in self._condition_rows]
        self.condition_selector.blockSignals(True)
        self.condition_selector.clear()
        for item in self._condition_rows:
            self.condition_selector.addItem(
                str(item.get("display_id") or item["id"]), item["id"]
            )
        if not ids:
            self.condition_selector.addItem("暂无条件", None)
        self.condition_selector.setEnabled(bool(ids))
        if current in ids:
            self.condition_selector.setCurrentIndex(ids.index(current))
        self.condition_selector.blockSignals(False)
        self.selection_hint.setText(f"已选择 {len(self._selected_ids)} 个条件")
        self.period_hint.setText(f"▣  当前周期：{period}")

        rows = [item for item in self._condition_rows if item["id"] in self._selected_ids]
        self.compare_sort.begin_refresh()
        self.compare_table.clearContents()
        self.compare_table.setRowCount(len(rows))
        if not rows:
            self.compare_sort.complete_refresh()
            return
        for row, condition in enumerate(rows):
            self.compare_table.setRowHeight(row, TABLE_ROW_HEIGHT)
            metrics = metrics_by_id.get(condition["id"], {})
            participation = metrics.get("participation_count")
            values = (
                condition.get("display_id") or condition["id"],
                format_participation(participation),
                format_hit(metrics.get("hit_count")),
                format_miss(metrics.get("miss_count")),
                format_accuracy(metrics.get("accuracy"), participation),
                format_win_streak(metrics.get("max_hit_streak"), participation),
                format_loss_streak(metrics.get("max_miss_streak"), participation),
                str(condition.get("prediction") or "待预测"),
                str(condition["status"]),
            )
            for column, value in enumerate(values):
                if column == 0:
                    identity = set_sort_value(
                        QTableWidgetItem(str(value)), str(value), identity=condition["id"]
                    )
                    identity.setTextAlignment(Qt.AlignCenter)
                    identity.setToolTip(str(condition["id"]))
                    self.compare_table.setItem(row, column, identity)
                    continue
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignCenter)
                if column == 4:
                    item.setForeground(QBrush(QColor("#1769F5")))
                self.compare_table.setItem(row, column, item)
        self.compare_sort.complete_refresh()
        self.compare_table.doItemsLayout()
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
        LOGGER.info("strategy lab compare refresh timing=%s", self.last_refresh_timing)

    def cancel_pending_tasks(self) -> None:
        self._load_request_id += 1
        self._load_task = None
        self._active_request_id = None
        self._active_request_key = None
        self._pending_request = None

    def closeEvent(self, event) -> None:
        self.cancel_pending_tasks()
        super().closeEvent(event)

    def _apply_style(self) -> None:
        self.setStyleSheet(
            "QWidget#StrategyLabConditionComparePage{background:#FFFFFF;color:#152A50;}"
            "QFrame#StrategyLabCompareCard{background:#FFFFFF;border:1px solid #DDEAF8;border-radius:12px;}"
            "QLabel#PageHeaderTitle,QLabel#PageHeaderSubtitle{background:transparent;border:0;}"
            "QFrame#StrategyLabCompareBanner{background:transparent;border:0;}"
            "QLabel#StrategyLabCompareBannerTitle{background:transparent;color:#102956;font-size:17px;font-weight:700;}"
            "QLabel#StrategyLabCompareBannerSubtitle{background:transparent;color:#7890B4;font-size:12px;}"
            "QLabel#StrategyLabCompareHelper{background:transparent;color:#7890B4;font-size:12px;}"
            "QLabel#StrategyLabCompareFieldLabel{background:transparent;color:#213D6D;font-size:15px;font-weight:650;}"
            "QFrame#StrategyLabCompareDivider{background:#AFC7E3;border:0;max-width:1px;}"
            "QComboBox#StrategyLabCompareControl{background:#FFFFFF;color:#152A50;border:1px solid #C7D8ED;border-radius:8px;padding:0 12px;min-height:44px;font-size:15px;}"
            "QComboBox#StrategyLabCompareControl:focus{border:2px solid #2F80ED;padding:0 11px;}"
            "QPushButton#StrategyLabPrimary{background:#1769F5;color:#FFFFFF;border:1px solid #1769F5;border-radius:8px;padding:0 18px;min-height:44px;font-size:15px;font-weight:650;}"
            "QPushButton#StrategyLabPrimary:hover{background:#0D5BD7;border-color:#0D5BD7;}"
            "QPushButton#StrategyLabSecondary{background:#FFFFFF;color:#213D6D;border:1px solid #C7D8ED;border-radius:8px;padding:0 14px;min-height:44px;font-size:15px;}"
            "QPushButton#StrategyLabSecondary:hover{background:#F1F7FF;border-color:#1769F5;color:#1769F5;}"
            "QLabel#StrategyLabComparePeriodBadge{background:#EEF6FF;color:#1769F5;border-radius:8px;padding:0 18px;min-height:44px;font-size:15px;font-weight:650;}"
            "QTableWidget#StrategyLabCompareTable{background:#FFFFFF;color:#152A50;border:1px solid #D8E5F4;border-radius:10px;gridline-color:#E5EEF8;font-size:14px;}"
            "QTableWidget#StrategyLabCompareTable QHeaderView::section{background:#F2F7FD;color:#213D6D;border:0;border-right:1px solid #DFEAF6;border-bottom:1px solid #D8E5F4;padding:12px 8px;font-size:14px;font-weight:650;}"
            "QTableWidget#StrategyLabCompareTable::item{padding:10px 8px;border-bottom:1px solid #E7EFF8;}"
            "QTableWidget#StrategyLabCompareTable::item:selected{background:#EEF6FF;color:#152A50;}"
        )


__all__ = ["StrategyLabConditionComparePage"]
