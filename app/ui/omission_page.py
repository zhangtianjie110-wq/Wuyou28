from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from itertools import product
from typing import Any, Iterable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QColor, QBrush, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..integration import IntegrationGateway
from .trend_page import _trend_row
from .widgets import polish_table


NUMBER_EVENTS = tuple(str(value) for value in range(28))
CLASS_EVENTS = ("大", "小", "单", "双", "大单", "大双", "小单", "小双")
SHAPE_EVENTS = ("对子", "顺子", "豹子")
TAIL_EVENTS = tuple(f"{value}尾" for value in range(10))
EVENTS = NUMBER_EVENTS + CLASS_EVENTS + SHAPE_EVENTS + TAIL_EVENTS
STAT_ROWS = ("标准间隔", "标准次数", "实际次数", "当前遗漏", "当前最大间隔", "平均开出间隔")
PERIODS = (500, 1000, 5000, 10000, 50000)
HISTORY_PAGE_SIZE = 500
HISTORY_BAND_BACKGROUND = "#FFFFFF"
HISTORY_HIT_BACKGROUND = "#2F6FED"
OMISSION_MULTIPLIERS = (
    ("1倍", "#FACC15", "#263B59"),
    ("2倍", "#2F6FED", "#FFFFFF"),
    ("3倍", "#D64545", "#FFFFFF"),
    ("4倍", "#7C3AED", "#FFFFFF"),
    ("5倍", "#F59E0B", "#263B59"),
    ("6倍", "#22A06B", "#FFFFFF"),
    ("7倍", "#7F1D1D", "#FFFFFF"),
    ("8倍", "#111827", "#FFFFFF"),
)
# Compatibility export consumed by the existing hot/cold page.
DIMENSIONS = (
    ("号码", "NUMBER"),
    ("大小", "BIG_SMALL"),
    ("单双", "ODD_EVEN"),
    ("四组合", "FOUR_COMBINATIONS"),
)


@dataclass(frozen=True)
class OmissionMetric:
    name: str
    standard_interval: float | None
    standard_count: float
    actual_count: int
    current_omission: int
    maximum_gap: int
    average_gap: float | None


class _OmissionCellDelegate(QStyledItemDelegate):
    """Paint per-cell omission colors without Qt stylesheet overrides."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        painter.save()
        painter.setClipRect(option.rect)
        background = index.data(Qt.ItemDataRole.BackgroundRole)
        if isinstance(background, QBrush):
            painter.fillRect(option.rect, background)
        foreground = index.data(Qt.ItemDataRole.ForegroundRole)
        foreground_color = foreground.color() if isinstance(foreground, QBrush) else QColor("#263B59")
        font = index.data(Qt.ItemDataRole.FontRole)
        painter.setFont(font if font is not None else option.font)
        alignment = index.data(Qt.ItemDataRole.TextAlignmentRole)
        flags = Qt.AlignmentFlag(int(alignment)) if alignment is not None else Qt.AlignmentFlag.AlignCenter
        text = str(index.data() or "")
        text_rect = option.rect.adjusted(4, 0, -4, 0)
        if foreground_color == QColor("#FFFFFF") and text:
            painter.setPen(QColor(45, 55, 70, 180))
            painter.drawText(text_rect.translated(1, 1), flags, text)
        painter.setPen(foreground_color)
        painter.drawText(text_rect, flags, text)
        painter.restore()


def _event_names(row: Any) -> tuple[str, ...]:
    numbers = (int(row.first), int(row.second), int(row.third))
    names = [
        str(row.total),
        row.big_small,
        row.odd_even,
        row.combination,
        f"{int(row.total) % 10}尾",
    ]
    unique = len(set(numbers))
    if unique == 1:
        names.append("豹子")
    elif unique == 2:
        names.append("对子")
    if unique == 3 and max(numbers) - min(numbers) == 2:
        names.append("顺子")
    return tuple(names)


def theoretical_probabilities() -> dict[str, float]:
    """Return exact three-digit YU28 event probabilities from the sample space."""
    return dict(_theoretical_probability_cache())


def _max_gap(present: list[bool]) -> int:
    longest = current = 0
    for value in present:
        if value:
            longest = max(longest, current)
            current = 0
        else:
            current += 1
    return max(longest, current)


def _metric(name: str, rows: list[Any], probabilities: dict[str, float]) -> OmissionMetric:
    probability = probabilities.get(name, 0.0)
    present = [name in _event_names(row) for row in rows]
    positions = [index for index, value in enumerate(present) if value]
    actual = len(positions)
    current = len(present) - 1 - positions[-1] if positions else len(present)
    completed = [right - left - 1 for left, right in zip(positions, positions[1:])]
    average = sum(completed) / len(completed) if completed else None
    return OmissionMetric(
        name=name,
        standard_interval=(1.0 / probability if probability > 0 else None),
        standard_count=len(rows) * probability,
        actual_count=actual,
        current_omission=current,
        maximum_gap=_max_gap(present),
        average_gap=average,
    )


def _metric_from_events(
    name: str,
    event_sets: tuple[frozenset[str], ...],
    probabilities: dict[str, float],
) -> OmissionMetric:
    """Calculate one metric from pre-normalized event sets.

    The previous implementation reparsed every draw once per event. Keeping
    the normalized event sets makes the large-window calculation linear in the
    number of rows and keeps the same omission semantics.
    """
    probability = probabilities.get(name, 0.0)
    present = [name in events for events in event_sets]
    positions = [index for index, value in enumerate(present) if value]
    actual = len(positions)
    current = len(present) - 1 - positions[-1] if positions else len(present)
    completed = [right - left - 1 for left, right in zip(positions, positions[1:])]
    average = sum(completed) / len(completed) if completed else None
    return OmissionMetric(
        name=name,
        standard_interval=(1.0 / probability if probability > 0 else None),
        standard_count=len(event_sets) * probability,
        actual_count=actual,
        current_omission=current,
        maximum_gap=_max_gap(present),
        average_gap=average,
    )


def _normalized_rows(draws: Iterable[Any]) -> tuple[Any, ...]:
    rows = []
    for draw in draws:
        try:
            row = _trend_row(draw)
        except (TypeError, ValueError):
            continue
        if row.total is not None:
            rows.append(row)
    return tuple(rows)


@lru_cache(maxsize=1)
def _theoretical_probability_cache() -> tuple[tuple[str, float], ...]:
    """Cache the fixed YU28 sample-space probabilities for all page opens."""
    counts = {event: 0 for event in EVENTS}
    outcomes = 0
    for digits in product(range(10), repeat=3):
        total = sum(digits)
        big = "大" if total >= 14 else "小"
        parity = "双" if total % 2 == 0 else "单"
        names = [str(total), big, parity, big + parity, f"{total % 10}尾"]
        unique = len(set(digits))
        if unique == 1:
            names.append("豹子")
        elif unique == 2:
            names.append("对子")
        if unique == 3 and max(digits) - min(digits) == 2:
            names.append("顺子")
        for name in names:
            counts[name] += 1
        outcomes += 1
    return tuple((name, counts[name] / outcomes) for name in EVENTS)


def calculate_omission_matrix(draws: Iterable[Any]) -> tuple[dict[str, OmissionMetric], int]:
    rows = _normalized_rows(draws)
    event_sets = tuple(frozenset(_event_names(row)) for row in rows)
    probabilities = theoretical_probabilities()
    return {
        name: _metric_from_events(name, event_sets, probabilities) for name in EVENTS
    }, len(rows)


def _build_history_cells(
    rows: tuple[Any, ...],
) -> dict[str, tuple[tuple[str, bool], ...]]:
    """Precompute omission cells once so page changes never rescan 50000 rows."""
    gaps = {event: 0 for event in EVENTS}
    cells: dict[str, tuple[tuple[str, bool], ...]] = {}
    for row in rows:
        present = set(_event_names(row))
        values: list[tuple[str, bool]] = []
        for event in EVENTS:
            if event in present:
                values.append((event, True))
                gaps[event] = 0
            else:
                gaps[event] += 1
                values.append((str(gaps[event]), False))
        cells[row.issue] = tuple(values)
    return cells


class _OmissionLoadSignals(QObject):
    finished = Signal(int, object)
    failed = Signal(int, str)


class _OmissionLoadTask(QRunnable):
    """Read and prepare one omission window away from the Qt GUI thread."""

    def __init__(self, gateway: IntegrationGateway, period: int, generation: int):
        super().__init__()
        self.setAutoDelete(False)
        self.gateway = gateway
        self.period = int(period)
        self.generation = int(generation)
        self.signals = _OmissionLoadSignals()

    def run(self) -> None:
        try:
            draws = tuple(self.gateway.draws.history(self.period))
            parsed: list[tuple[Any, str]] = []
            rows: list[Any] = []
            for draw in draws:
                try:
                    row = _trend_row(draw)
                except (TypeError, ValueError):
                    continue
                if row.total is None:
                    continue
                rows.append(row)
                parsed.append((row, str(getattr(draw, "draw_time", "") or "—")))
            normalized = tuple(rows)
            event_sets = tuple(frozenset(_event_names(row)) for row in normalized)
            probabilities = theoretical_probabilities()
            metrics = {
                name: _metric_from_events(name, event_sets, probabilities)
                for name in EVENTS
            }
            payload = {
                "period": self.period,
                "metrics": metrics,
                "sample_count": len(normalized),
                "history_rows": tuple(parsed),
                "history_cells": _build_history_cells(normalized),
            }
            try:
                self.signals.finished.emit(self.generation, payload)
            except RuntimeError:
                # The page can be closed while this read-only worker finishes.
                # Qt then deletes the signal object; there is no UI to update.
                return
        except Exception as exc:
            try:
                self.signals.failed.emit(
                    self.generation, f"{type(exc).__name__}: {exc}"
                )
            except RuntimeError:
                return


def omission_ratio_color(current: int, standard_interval: float | None) -> QColor:
    """Color only the current-omission value using strict ratio boundaries."""
    default = QColor("#263B59")
    if standard_interval is None or standard_interval <= 0:
        return default
    ratio = current / standard_interval
    if ratio < 2.0:
        return default
    if ratio < 4.0:
        return QColor("#EA580C")
    if ratio < 5.0:
        return QColor("#2F6FED")
    return QColor("#D64545")


class OmissionPage(QWidget):
    def __init__(
        self,
        gateway: IntegrationGateway | None = None,
        parent=None,
        *,
        defer_initial_refresh: bool = False,
    ):
        super().__init__(parent)
        self.gateway = gateway or IntegrationGateway()
        self.selected_period = 1000
        self.metrics: dict[str, OmissionMetric] = {}
        self.sample_count = 0
        self.history_rows: tuple[tuple[Any, str], ...] = ()
        self.history_cells: dict[str, tuple[tuple[str, bool], ...]] = {}
        self.history_page = 1
        self._cache: dict[int, dict[str, Any]] = {}
        self._load_task: _OmissionLoadTask | None = None
        self._load_generation = 0
        self._pending_period: int | None = None
        self._pending_force = False
        self._async_enabled = bool(defer_initial_refresh)
        self._defer_initial_refresh = bool(defer_initial_refresh)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 20)
        root.setSpacing(10)

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(6)
        controls.addWidget(QLabel("期数："))
        self.period_group = QButtonGroup(self)
        self.period_group.setExclusive(True)
        self.period_buttons: dict[int, QPushButton] = {}
        for period in PERIODS:
            button = QPushButton(str(period))
            button.setObjectName("OmissionPeriodButton")
            button.setCheckable(True)
            button.setProperty("period", period)
            button.clicked.connect(lambda _checked=False, value=period: self._set_period(value))
            self.period_group.addButton(button)
            self.period_buttons[period] = button
            controls.addWidget(button)
        self.period_buttons[self.selected_period].setChecked(True)
        controls.addSpacing(14)
        controls.addWidget(QLabel("间隔："))
        for index, (label, _background, _foreground) in enumerate(OMISSION_MULTIPLIERS, start=1):
            legend = QLabel(label)
            legend.setObjectName(f"OmissionLegend{index}")
            legend.setAlignment(Qt.AlignmentFlag.AlignCenter)
            legend.setFixedHeight(25)
            legend.setMinimumWidth(42)
            legend.setToolTip("遗漏倍数颜色说明")
            controls.addWidget(legend)
        controls.addStretch(1)
        root.addLayout(controls)

        self.matrix = QTableWidget(len(STAT_ROWS), len(EVENTS) + 1, self)
        self.matrix.setObjectName("OmissionMatrixTable")
        self.matrix.setHorizontalHeaderLabels(("指标", *EVENTS))
        self.matrix.verticalHeader().setVisible(False)
        self.matrix.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.matrix.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.matrix.setAlternatingRowColors(False)
        self.matrix.setWordWrap(False)
        self.matrix.setSortingEnabled(False)
        self.matrix.setItemDelegate(_OmissionCellDelegate(self.matrix))
        self.matrix.setShowGrid(True)
        self.matrix.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.matrix.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.matrix.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.matrix.verticalHeader().setDefaultSectionSize(36)
        self.matrix.setMinimumHeight(250)
        self.matrix.setMaximumHeight(290)
        self.matrix.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        polish_table(self.matrix, 500)
        # Keep the summary matrix vertically fixed while allowing the complete
        # event schema to be inspected horizontally.
        self.matrix.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.matrix.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.matrix.horizontalHeader().setMinimumSectionSize(36)
        self.matrix.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._configure_columns()
        root.addWidget(self.matrix)

        self.history_table = QTableWidget(0, 4 + len(EVENTS), self)
        self.history_table.setObjectName("OmissionHistoryTable")
        self.history_table.setHorizontalHeaderLabels(
            ("期号", "时间", "开奖号码", "和值", *EVENTS)
        )
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.history_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.history_table.setAlternatingRowColors(False)
        self.history_table.setWordWrap(False)
        self.history_table.setSortingEnabled(False)
        self.history_table.setItemDelegate(_OmissionCellDelegate(self.history_table))
        self.history_table.setShowGrid(True)
        self.history_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.history_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.history_table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.history_table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.history_table.verticalHeader().setDefaultSectionSize(30)
        self.history_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        polish_table(self.history_table, 500)
        self.history_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.history_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.history_table.setMinimumHeight(220)
        self.history_table.setMaximumHeight(16777215)
        self.history_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self._configure_history_columns()
        root.addWidget(self.history_table, 1)

        history_pager = QHBoxLayout()
        history_pager.setContentsMargins(0, 0, 0, 0)
        history_pager.setSpacing(8)
        history_pager.addStretch(1)
        self.history_previous = QPushButton("上一页")
        self.history_previous.setObjectName("OmissionPageButton")
        self.history_previous.clicked.connect(
            lambda: self._set_history_page(self.history_page - 1)
        )
        history_pager.addWidget(self.history_previous)
        self.history_page_label = QLabel()
        self.history_page_label.setObjectName("Muted")
        self.history_page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.history_page_label.setMinimumWidth(170)
        history_pager.addWidget(self.history_page_label)
        self.history_next = QPushButton("下一页")
        self.history_next.setObjectName("OmissionPageButton")
        self.history_next.clicked.connect(
            lambda: self._set_history_page(self.history_page + 1)
        )
        history_pager.addWidget(self.history_next)
        history_pager.addStretch(1)
        root.addLayout(history_pager)
        QTimer.singleShot(0, self._fit_matrix_height)
        if self._async_enabled:
            QTimer.singleShot(0, self.refresh)
        else:
            self.refresh()

    def _configure_columns(self) -> None:
        self.matrix.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.matrix.setColumnWidth(0, 126)
        for column, name in enumerate(EVENTS, start=1):
            if name in NUMBER_EVENTS:
                width = 52
            elif len(name) == 1:
                width = 58
            else:
                width = 72
            self.matrix.setColumnWidth(column, width)

    def _fit_matrix_height(self) -> None:
        """Fit header, six rows, borders, and the horizontal scrollbar exactly."""
        if not hasattr(self, "matrix"):
            return
        header_height = self.matrix.horizontalHeader().height() or 34
        row_height = self.matrix.verticalHeader().defaultSectionSize() or 36
        frame = self.matrix.frameWidth() * 2
        scrollbar = self.matrix.horizontalScrollBar().sizeHint().height()
        self.matrix.setFixedHeight(header_height + row_height * len(STAT_ROWS) + frame + scrollbar + 2)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        QTimer.singleShot(50, self._fit_matrix_height)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # The page is often created inside a stacked layout whose final
        # viewport width is assigned immediately after show().
        QTimer.singleShot(50, self._fit_matrix_height)

    def _configure_history_columns(self) -> None:
        time_width = max(
            150,
            self.history_table.fontMetrics().horizontalAdvance("2026-09-28 14:23") + 18,
        )
        event_widths = tuple(
            46 if name in NUMBER_EVENTS else 58 if len(name) == 1 else 70
            for name in EVENTS
        )
        widths = (100, time_width, 128, 56) + event_widths
        for column, width in enumerate(widths):
            self.history_table.setColumnWidth(column, width)

    def _set_period(self, period: int) -> None:
        self.selected_period = int(period)
        self.history_page = 1
        self.refresh()

    def _history_page_count(self) -> int:
        return max(1, (len(self.history_rows) + HISTORY_PAGE_SIZE - 1) // HISTORY_PAGE_SIZE)

    def _set_history_page(self, page: int) -> None:
        self.history_page = max(1, min(int(page), self._history_page_count()))
        self._render_history()

    def refresh(self, *_args, force: bool = False) -> None:
        """Load the selected window, using the prepared cache when possible."""
        period = int(self.selected_period)
        if force:
            self._cache.clear()
        if not self._async_enabled:
            if not force and period in self._cache:
                self._apply_payload(self._cache[period])
                return
            try:
                draws = tuple(self.gateway.draws.history(period))
                parsed: list[tuple[Any, str]] = []
                rows: list[Any] = []
                for draw in draws:
                    try:
                        row = _trend_row(draw)
                    except (TypeError, ValueError):
                        continue
                    if row.total is None:
                        continue
                    rows.append(row)
                    parsed.append((row, str(getattr(draw, "draw_time", "") or "—")))
                normalized = tuple(rows)
                event_sets = tuple(frozenset(_event_names(row)) for row in normalized)
                probabilities = theoretical_probabilities()
                payload = {
                    "period": period,
                    "metrics": {
                        name: _metric_from_events(name, event_sets, probabilities)
                        for name in EVENTS
                    },
                    "sample_count": len(normalized),
                    "history_rows": tuple(parsed),
                    "history_cells": _build_history_cells(normalized),
                }
            except Exception:
                payload = {
                    "period": period,
                    "metrics": {},
                    "sample_count": 0,
                    "history_rows": (),
                    "history_cells": {},
                }
            self._cache[period] = payload
            self._apply_payload(payload)
            return

        if not force and period in self._cache:
            self._apply_payload(self._cache[period])
            return
        if self._load_task is not None:
            self._pending_period = period
            self._pending_force = self._pending_force or bool(force)
            return
        self._load_generation += 1
        task = _OmissionLoadTask(self.gateway, period, self._load_generation)
        self._load_task = task
        task.signals.finished.connect(self._on_load_finished)
        task.signals.failed.connect(self._on_load_failed)
        QThreadPool.globalInstance().start(task)

    def invalidate_cache(self) -> None:
        """Discard every period when the shared draw source advances."""
        self._cache.clear()
        if self._load_task is not None:
            # The in-flight snapshot predates this invalidation. Coalesce one
            # replacement and refuse to cache or paint the stale completion.
            self._pending_period = int(self.selected_period)
            self._pending_force = True

    def force_refresh(self) -> None:
        self.refresh(force=True)

    def _apply_payload(self, payload: dict[str, Any]) -> None:
        self.metrics = payload.get("metrics", {})
        self.sample_count = int(payload.get("sample_count", 0))
        self.history_rows = tuple(payload.get("history_rows", ()))
        self.history_cells = dict(payload.get("history_cells", {}))
        self.history_page = max(1, min(self.history_page, self._history_page_count()))
        self._render_matrix()
        self._render_history()

    @Slot(int, object)
    def _on_load_finished(self, generation: int, payload: dict[str, Any]) -> None:
        if generation != self._load_generation:
            return
        loaded_period = int(payload.get("period", self.selected_period))
        self._load_task = None
        if not self._pending_force:
            self._cache[loaded_period] = payload
        if loaded_period == int(self.selected_period) and not self._pending_force:
            self._apply_payload(payload)
        pending = self._pending_period
        force = self._pending_force
        self._pending_period = None
        self._pending_force = False
        if pending is not None and (pending != loaded_period or force):
            self.selected_period = pending
            self.refresh(force=force)

    @Slot(int, str)
    def _on_load_failed(self, generation: int, _message: str) -> None:
        if generation != self._load_generation:
            return
        failed_period = int(
            getattr(self._load_task, "period", self.selected_period)
        )
        self._load_task = None
        if failed_period == int(self.selected_period) and not self._pending_force:
            self._apply_payload(
                {"metrics": {}, "sample_count": 0, "history_rows": (), "history_cells": {}}
            )
        pending = self._pending_period
        force = self._pending_force
        self._pending_period = None
        self._pending_force = False
        if pending is not None and (pending != failed_period or force):
            self.selected_period = pending
            self.refresh(force=force)

    @staticmethod
    def _format_number(value: float | int | None) -> str:
        if value is None:
            return "—"
        if isinstance(value, float):
            return f"{value:.1f}"
        return str(value)

    @staticmethod
    def _format_draw_time(value: Any) -> str:
        """Display source timestamps to minute precision without changing storage."""
        text = str(value or "—").strip().replace("T", " ")
        try:
            return datetime.fromisoformat(text).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return text[:16] if len(text) >= 16 else text

    def _render_matrix(self) -> None:
        self.matrix.clearContents()
        for row_index, label in enumerate(STAT_ROWS):
            label_item = QTableWidgetItem(label)
            label_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.matrix.setItem(row_index, 0, label_item)
            for column, name in enumerate(EVENTS, start=1):
                metric = self.metrics.get(name)
                if metric is None:
                    text = "—"
                elif label == "标准间隔":
                    text = self._format_number(metric.standard_interval)
                elif label == "标准次数":
                    text = self._format_number(metric.standard_count)
                elif label == "实际次数":
                    text = str(metric.actual_count)
                elif label == "当前遗漏":
                    text = str(metric.current_omission)
                elif label == "当前最大间隔":
                    text = str(metric.maximum_gap)
                else:
                    text = self._format_number(metric.average_gap)
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setBackground(QBrush(QColor("#FFFFFF")))
                if label == "当前遗漏" and metric is not None:
                    item.setForeground(omission_ratio_color(metric.current_omission, metric.standard_interval))
                    if metric.standard_interval and metric.standard_interval > 0:
                        ratio = metric.current_omission / metric.standard_interval
                        item.setToolTip(
                            f"当前遗漏：{metric.current_omission}期\n"
                            f"标准间隔：{metric.standard_interval:.1f}期\n"
                            f"遗漏倍数：{ratio:.2f}倍"
                        )
                self.matrix.setItem(row_index, column, item)

    def _render_history(self) -> None:
        """Render real draw history with per-number consecutive omission values."""
        if not hasattr(self, "history_table"):
            return
        page_count = self._history_page_count()
        self.history_page = max(1, min(self.history_page, page_count))
        newest_offset = (self.history_page - 1) * HISTORY_PAGE_SIZE
        newest_end = min(len(self.history_rows), newest_offset + HISTORY_PAGE_SIZE)
        first_index = max(0, len(self.history_rows) - newest_end)
        last_index = len(self.history_rows) - newest_offset

        page_rows = tuple(reversed(self.history_rows[first_index:last_index]))
        self.history_table.setRowCount(len(page_rows))
        for display_index, (row, draw_time) in enumerate(page_rows):
            base_values = (
                row.issue,
                self._format_draw_time(draw_time),
                row.raw,
                str(row.total if row.total is not None else "—"),
            )
            for column, value in enumerate(base_values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setBackground(QBrush(QColor("#FFFFFF")))
                self.history_table.setItem(display_index, column, item)
            for offset, (value, hit) in enumerate(self.history_cells.get(row.issue, ())):
                event = EVENTS[offset]
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if hit:
                    item.setBackground(QBrush(QColor(HISTORY_HIT_BACKGROUND)))
                    item.setForeground(QBrush(QColor("#FFFFFF")))
                else:
                    is_banded_sum = event in NUMBER_EVENTS and (
                        int(event) <= 9 or int(event) >= 18
                    )
                    background = HISTORY_BAND_BACKGROUND if is_banded_sum else "#FFFFFF"
                    item.setBackground(QBrush(QColor(background)))
                    foreground = "#000000" if is_banded_sum else "#263B59"
                    item.setForeground(QBrush(QColor(foreground)))
                self.history_table.setItem(display_index, offset + 4, item)
        self.history_page_label.setText(
            f"第 {self.history_page} / {page_count} 页 · 共 {len(self.history_rows)} 期"
        )
        self.history_previous.setEnabled(self.history_page > 1)
        self.history_next.setEnabled(self.history_page < page_count)


__all__ = [
    "OmissionPage",
    "OmissionMetric",
    "DIMENSIONS",
    "calculate_omission_matrix",
    "omission_ratio_color",
    "theoretical_probabilities",
]
