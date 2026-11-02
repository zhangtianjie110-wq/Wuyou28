from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
import logging
import os
import re
import sys
import threading
import time
from typing import Any

from PySide6.QtCore import (
    QCoreApplication,
    QObject,
    QPointF,
    QRunnable,
    QSize,
    QThreadPool,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtGui import QRadialGradient
from PySide6.QtWidgets import (
    QFrame,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedLayout,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QProgressBar,
)

from ..integration import IntegrationGateway
from ..prediction_sync import PredictionSyncService
from ..constants import OPPOSITE_COMBINATIONS
from ..countdown_service import CountdownService
from ..protection import prediction_display_guard
from ..stats import (
    kill_group_succeeds,
    normalize_buy_groups,
    normalize_result,
    prediction_buy_groups,
)
from strategy_lab.rules import evaluate_combo_selection
from .display_text import display_status
from .history_page import HistoryPage
from .widgets import (
    Card,
    PAGE_BOTTOM_MARGIN,
    PAGE_SIDE_MARGIN,
    PAGE_TOP_MARGIN,
    PageHeader,
    StatCard,
    polish_table,
)


GOOD_STATES = {"ONLINE", "RUNNING", "FRESH", "HEALTHY", "HASH_OK", "DRAWN", "SETTLED", "INGESTED"}
WAIT_STATES = {"STALE", "PENDING", "WAITING_DRAW", "WARNING"}
_ACTIVE_HOME_TASKS = set()
_ACTIVE_HOME_DATA_TASKS = set()
_ACTIVE_HOME_SYNC_TASKS = set()
_HOME_DATA_SINGLE_FLIGHT = threading.Semaphore(1)
_HOME_DATA_STATE_LOCK = threading.Lock()
_HOME_DATA_ACTIVE = False
_HOME_DATA_POOL = QThreadPool()
_HOME_DATA_POOL.setMaxThreadCount(1)
_HOME_SYNC_POOL = QThreadPool()
_HOME_SYNC_POOL.setMaxThreadCount(1)
logger = logging.getLogger(__name__)

PLAN_FIELDS = ("正确", "错误", "当前连中", "当前连错")
PLAN_OPERATORS = (">", "<", ">=", "<=", "=")
PLAN_MARK_COLORS = (
    "#F23B3B",
    "#FF7A00",
    "#F5B51B",
    "#12B84A",
    "#18BFC3",
    "#1F5EFF",
    "#7C3AED",
    "#F23B87",
)
_PLAN_CHECK_ICONS: dict[bool, QIcon] = {}


def _soft_card_fill(color: str, strength: float = 0.18) -> str:
    source = QColor(color)
    amount = max(0.0, min(float(strength), 1.0))
    return QColor(
        round(255 - (255 - source.red()) * amount),
        round(255 - (255 - source.green()) * amount),
        round(255 - (255 - source.blue()) * amount),
    ).name().upper()


def _plan_check_icon(checked: bool) -> QIcon:
    state = bool(checked)
    if state in _PLAN_CHECK_ICONS:
        return _PLAN_CHECK_ICONS[state]
    pixmap = QPixmap(14, 14)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if state:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#1F5EFF"))
        painter.drawRoundedRect(0, 0, 14, 14, 2, 2)
        pen = QPen(QColor("#FFFFFF"), 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(3, 7, 6, 10)
        painter.drawLine(6, 10, 11, 4)
    else:
        painter.setPen(QPen(QColor("#C9D1DB"), 1))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(0, 0, 13, 13, 2, 2)
    painter.end()
    icon = QIcon(pixmap)
    _PLAN_CHECK_ICONS[state] = icon
    return icon


@dataclass(frozen=True)
class _PlanResult:
    issue: str
    draw_time: str
    draw_number: str
    total: int | None
    combination: str
    hit: bool | None
    kill_combination: str
    kill_hit: bool | None


@dataclass(frozen=True)
class _PlanStats:
    position: int
    algorithm_id: str
    combination: str
    accuracy: float | None
    correct: int
    wrong: int
    streak_type: str
    streak_count: int
    kill_combination: str
    kill_accuracy: float | None
    kill_correct: int
    kill_wrong: int
    kill_streak_type: str
    kill_streak_count: int
    history: tuple[_PlanResult, ...]


def _current_streak(values: list[bool]) -> tuple[str, int]:
    if not values:
        return "NONE", 0
    streak_type = "HIT" if values[0] else "MISS"
    streak_count = 0
    for value in values:
        if ("HIT" if value else "MISS") != streak_type:
            break
        streak_count += 1
    return streak_type, streak_count


def _compute_plan_stats(
    latest_batch,
    batches: tuple[Any, ...],
    draw_records: dict[str, Any],
) -> dict[int, _PlanStats]:
    """Build the 100-plan history snapshot without accessing Qt objects."""
    values = _ordered_by_issue((latest_batch, *tuple(batches or ())))
    latest_batch = values[0] if values else None
    if latest_batch is None or len(getattr(latest_batch, "predictions", ())) != 100:
        return {}

    predictions_by_issue = {
        str(getattr(batch, "issue", "")): {
            str(getattr(item, "algorithm_id", "")): item
            for item in (getattr(batch, "predictions", ()) or ())
        }
        for batch in values
    }
    draw_cache: dict[str, tuple[str, int | None, str | None, str]] = {}
    for batch in values:
        issue = str(getattr(batch, "issue", ""))
        draw = draw_records.get(issue)
        draw_number = str(
            getattr(draw, "number", "")
            or getattr(batch, "actual_result", "")
            or ""
        )
        _numbers, total = _parse_draw(draw_number) if draw_number else ([], None)
        actual_combo = normalize_result(getattr(draw, "combination", ""))
        if actual_combo is None and total is not None:
            actual_combo = normalize_result(total)
        if actual_combo is None:
            batch_numbers, batch_total = _parse_draw(
                str(getattr(batch, "actual_result", "") or "")
            )
            if batch_numbers:
                actual_combo = normalize_result(batch_total)
        draw_time = str(
            getattr(draw, "draw_time", "")
            or getattr(batch, "generated_at", "")
        )
        draw_cache[issue] = (draw_number, total, actual_combo, draw_time)

    stats_by_position: dict[int, _PlanStats] = {}
    next_yield = time.perf_counter() + 0.02
    for position, current_prediction in enumerate(latest_batch.predictions, 1):
        if time.perf_counter() >= next_yield:
            # Background Python work shares the GIL with Qt input and paints.
            time.sleep(0.001)
            next_yield = time.perf_counter() + 0.02
        algorithm_id = str(getattr(current_prediction, "algorithm_id", ""))
        history: list[_PlanResult] = []
        results: list[bool] = []
        kill_results: list[bool] = []
        for batch in values:
            issue = str(getattr(batch, "issue", ""))
            prediction = predictions_by_issue.get(issue, {}).get(algorithm_id)
            if prediction is None:
                continue
            draw_number, total, actual_combo, draw_time = draw_cache.get(
                issue, ("", None, None, "")
            )
            buy_groups = prediction_buy_groups(prediction)
            prediction_combo = " + ".join(buy_groups)
            kill_combo = (
                OPPOSITE_COMBINATIONS[buy_groups[0]]
                if len(buy_groups) == 1 and buy_groups[0] in OPPOSITE_COMBINATIONS
                else ""
            )
            hit = (
                None
                if not buy_groups or actual_combo is None
                else evaluate_combo_selection(buy_groups, actual_combo)
            )
            kill_hit = (
                None
                if not kill_combo or actual_combo is None
                else kill_group_succeeds(kill_combo, actual_combo)
            )
            if hit is not None:
                results.append(bool(hit))
            if kill_hit is not None:
                kill_results.append(bool(kill_hit))
            history.append(
                _PlanResult(
                    issue=issue,
                    draw_time=draw_time,
                    draw_number=draw_number,
                    total=total,
                    combination=prediction_combo,
                    hit=None if hit is None else bool(hit),
                    kill_combination=kill_combo,
                    kill_hit=None if kill_hit is None else bool(kill_hit),
                )
            )
        correct = sum(results)
        wrong = len(results) - correct
        kill_correct = sum(kill_results)
        kill_wrong = len(kill_results) - kill_correct
        streak_type, streak_count = _current_streak(results)
        kill_streak_type, kill_streak_count = _current_streak(kill_results)
        current_groups = prediction_buy_groups(current_prediction)
        stats_by_position[position] = _PlanStats(
            position=position,
            algorithm_id=algorithm_id,
            combination=" + ".join(current_groups),
            accuracy=correct * 100.0 / len(results) if results else None,
            correct=correct,
            wrong=wrong,
            streak_type=streak_type,
            streak_count=streak_count,
            kill_combination=(
                OPPOSITE_COMBINATIONS.get(current_groups[0], "")
                if len(current_groups) == 1
                else ""
            ),
            kill_accuracy=(
                kill_correct * 100.0 / len(kill_results) if kill_results else None
            ),
            kill_correct=kill_correct,
            kill_wrong=kill_wrong,
            kill_streak_type=kill_streak_type,
            kill_streak_count=kill_streak_count,
            history=tuple(history),
        )
    return stats_by_position


class _PlanCard(QFrame):
    clicked = Signal(int)

    def __init__(self, position: int, parent=None):
        super().__init__(parent)
        self.position = position
        self.setObjectName("HomePlanCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(124)
        self.setMinimumWidth(166)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 8)
        layout.setSpacing(4)
        self.mark_bar = QFrame()
        self.mark_bar.setObjectName("HomePlanMark")
        self.mark_bar.setFixedHeight(3)
        self.mark_bar.setVisible(False)
        layout.addWidget(self.mark_bar)
        self.title = QLabel(f"无忧计划{position}")
        self.title.setObjectName("HomePlanTitle")
        layout.addWidget(self.title)
        self.prediction_row = QWidget()
        self.prediction_row.setObjectName("HomePredictionRow")
        prediction_layout = QHBoxLayout(self.prediction_row)
        prediction_layout.setContentsMargins(0, 0, 0, 0)
        prediction_layout.setSpacing(3)
        self.buy_caption = QLabel("预测：")
        self.buy_caption.setObjectName("HomePlanMetric")
        self.size_tag = QLabel("—")
        self.parity_tag = QLabel("—")
        for label in (self.size_tag, self.parity_tag):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setFixedSize(30, 22)
        prediction_layout.addWidget(self.buy_caption)
        for label in (self.size_tag, self.parity_tag):
            prediction_layout.addWidget(label)
        prediction_layout.addStretch(1)
        layout.addWidget(self.prediction_row)
        self.accuracy_label = QLabel("—")
        self.accuracy_label.setObjectName("HomePlanAccuracy")
        self.result_label = QLabel("— 对  — 错")
        self.streak_label = QLabel("暂无有效结果")
        for label in (self.result_label, self.streak_label):
            label.setObjectName("HomePlanMetric")
        for label in (self.accuracy_label, self.result_label, self.streak_label):
            layout.addWidget(label)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.position)
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit(self.position)
            event.accept()
            return
        super().keyPressEvent(event)


class _ScratchOverlay(QWidget):
    """Inline scratch surface that reveals the real draw underneath by dragging."""

    revealed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("HomeScratchOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self._surface = QImage()
        self._complete = False
        self._scratching = False
        self._last_point = None
        self._reveal_check_counter = 0

    def reset(self) -> None:
        self._complete = False
        self._scratching = False
        self._last_point = None
        self._reveal_check_counter = 0
        self._surface = QImage(
            max(1, self.width()),
            max(1, self.height()),
            QImage.Format.Format_ARGB32_Premultiplied,
        )
        painter = QPainter(self._surface)
        painter.fillRect(self._surface.rect(), QColor("#1E90FF"))
        painter.end()
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._surface.size() != self.size():
            self.reset()

    def paintEvent(self, _event) -> None:
        if not self._surface.isNull():
            painter = QPainter(self)
            painter.drawImage(0, 0, self._surface)

    def _erase_points(self, points) -> None:
        """Erase a complete mouse segment with one painter and one repaint."""
        if self._complete or self._surface.isNull():
            return
        points = tuple(points)
        if not points:
            return
        painter = QPainter(self._surface)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
        radius = max(8, min(18, round(self.height() * 0.14)))
        painter.setPen(Qt.PenStyle.NoPen)
        for point in points:
            brush = QRadialGradient(point, radius)
            brush.setColorAt(0.0, QColor(255, 255, 255, 255))
            brush.setColorAt(0.6, QColor(255, 255, 255, 230))
            brush.setColorAt(0.86, QColor(255, 255, 255, 80))
            brush.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setBrush(brush)
            painter.drawEllipse(point, radius, radius)
        painter.end()
        self.update()

    def _erase_at(self, point: QPointF) -> None:
        self._erase_points((point,))

    def _check_reveal(self) -> None:
        """Check scratch coverage once per mouse event, not once per brush stamp."""
        if self._complete or self._surface.isNull():
            return
        sample = self._surface
        transparent = 0
        total = 0
        step = max(4, min(10, self.width() // 35 or 4))
        for y in range(0, sample.height(), step):
            for x in range(0, sample.width(), step):
                total += 1
                if sample.pixelColor(x, y).alpha() < 20:
                    transparent += 1
        if total and transparent / total >= 0.78:
            self._complete = True
            self.hide()
            self.revealed.emit()

    def mouseMoveEvent(self, event) -> None:
        if not (event.buttons() & Qt.MouseButton.LeftButton) or self._complete:
            return
        point = event.position()
        if self._last_point is None:
            points = (point,)
        else:
            distance = max(1, int((point - self._last_point).manhattanLength() / 2))
            points = tuple(
                self._last_point + (point - self._last_point) * (index / distance)
                for index in range(1, distance + 1)
            )
        self._erase_points(points)
        self._reveal_check_counter += 1
        # Coverage sampling is the expensive part of scratching. Check every
        # few mouse moves and always check on press/release so the reveal
        # threshold remains responsive without scanning the image each event.
        if self._reveal_check_counter % 4 == 0:
            self._check_reveal()
        self._last_point = point

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._scratching = True
            self._last_point = event.position()
            self._erase_at(self._last_point)
            self._check_reveal()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._check_reveal()
            self._scratching = False
            self._last_point = None
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _HomePlanHistoryTable(QTableWidget):
    def __init__(self, rows: int, columns: int, parent=None):
        super().__init__(rows, columns, parent)
        self.wheel_target: QScrollArea | None = None

    def wheelEvent(self, event) -> None:
        if self.wheel_target is None:
            event.ignore()
            return
        scroll_bar = self.wheel_target.verticalScrollBar()
        pixel_delta = event.pixelDelta().y()
        if pixel_delta:
            scroll_bar.setValue(scroll_bar.value() - pixel_delta)
        else:
            steps = event.angleDelta().y() / 120
            scroll_bar.setValue(
                scroll_bar.value() - round(steps * scroll_bar.singleStep() * 3)
            )
        event.accept()


class _MarkRuleRow(QFrame):
    changed = Signal()
    remove_requested = Signal(object)

    def __init__(self, color_index: int = 0, parent=None):
        super().__init__(parent)
        self.setObjectName("HomeRuleRow")
        self._color_index = color_index % len(PLAN_MARK_COLORS)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.field = QComboBox()
        self.field.addItems(PLAN_FIELDS)
        self.field.setFixedWidth(112)
        self.operator = QComboBox()
        self.operator.addItems(PLAN_OPERATORS)
        self.operator.setCurrentText(">=")
        self.operator.setFixedWidth(66)
        self.value = QDoubleSpinBox()
        self.value.setRange(0, 99999)
        self.value.setValue(80)
        self.value.setDecimals(0)
        self.value.setFixedWidth(94)
        self.unit = QLabel("期")
        self.unit.setFixedWidth(24)
        self.unit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.color_group = QButtonGroup(self)
        self.color_group.setExclusive(True)
        self.color_buttons: list[QPushButton] = []
        for index, color in enumerate(PLAN_MARK_COLORS):
            button = QPushButton()
            button.setObjectName("HomeRuleColor")
            button.setCheckable(True)
            button.setChecked(index == self._color_index)
            button.setFixedSize(20, 20)
            button.setToolTip(f"标记颜色 {index + 1}")
            button.clicked.connect(
                lambda _checked=False, value=index: self._select_color(value)
            )
            self.color_group.addButton(button, index)
            self.color_buttons.append(button)
        self.color_button = self.color_buttons[self._color_index]
        self.delete_button = QPushButton("删除")
        self.delete_button.setObjectName("HomeRuleDelete")
        self.delete_button.setFixedWidth(60)
        layout.addWidget(self.field)
        layout.addWidget(self.operator)
        layout.addWidget(self.value)
        layout.addWidget(self.unit)
        for button in self.color_buttons:
            layout.addWidget(button)
        layout.addWidget(self.delete_button)
        layout.addStretch(1)
        self.field.currentTextChanged.connect(self._field_changed)
        self.field.currentTextChanged.connect(self.changed)
        self.operator.currentTextChanged.connect(self.changed)
        self.value.valueChanged.connect(self.changed)
        self.delete_button.clicked.connect(lambda: self.remove_requested.emit(self))
        self._update_color()

    @property
    def color(self) -> str:
        return PLAN_MARK_COLORS[self._color_index]

    def _field_changed(self, field: str) -> None:
        accuracy = field == "准确率"
        self.unit.setText("%" if accuracy else "期")
        self.value.setDecimals(1 if accuracy else 0)
        self.value.setSingleStep(1)

    def _select_color(self, color_index: int) -> None:
        self._color_index = int(color_index) % len(PLAN_MARK_COLORS)
        self.color_button = self.color_buttons[self._color_index]
        self._update_color()
        self.changed.emit()

    def _update_color(self) -> None:
        for index, (button, color) in enumerate(zip(self.color_buttons, PLAN_MARK_COLORS)):
            selected = index == self._color_index
            button.setChecked(selected)
            button.setStyleSheet(
                f"background: {color}; border: {2 if selected else 0}px solid "
                f"{'#20354F' if selected else color}; border-radius: 10px; padding: 0; "
                "min-width: 20px; max-width: 20px; min-height: 20px; max-height: 20px;"
            )


def _load_vip_batches(gateway: IntegrationGateway, limit: int = 100) -> tuple[Any, ...]:
    """Load production batches by issue, never by individual plan card."""
    repository = getattr(gateway, "vip100", None)
    if repository is None:
        return ()
    loader = getattr(repository, "list_issues", None)
    getter = getattr(repository, "get", None)
    if not callable(loader) or not callable(getter):
        latest = repository.latest()
        return (latest,) if latest is not None else ()
    batch_loader = getattr(repository, "get_many", None)
    if callable(batch_loader):
        return _ordered_by_issue(batch_loader(loader(limit)))
    batches = []
    for issue in loader(limit):
        try:
            batch = getter(issue)
        except Exception as exc:
            # A producer settlement read can briefly see a locked SQLite
            # connection. Keep the rest of the home snapshot usable and let
            # the next scheduled refresh retry this issue.
            logger.warning(
                "home prediction batch skipped issue=%s error=%s: %s",
                issue,
                type(exc).__name__,
                exc,
            )
            continue
        if batch is not None:
            batches.append(batch)
    return _ordered_by_issue(batches)


def _issue_order(value: Any) -> tuple[int, str]:
    issue = str(getattr(value, "issue", value.get("issue", "") if isinstance(value, dict) else ""))
    try:
        return int(issue), issue
    except (TypeError, ValueError):
        return -1, issue


def _ordered_by_issue(values) -> tuple[Any, ...]:
    """Return one value per issue in numeric descending order."""
    by_issue: dict[str, Any] = {}
    for value in values or ():
        issue = _issue_order(value)[1]
        if issue and issue not in by_issue:
            by_issue[issue] = value
    return tuple(sorted(by_issue.values(), key=_issue_order, reverse=True))


class _TaskSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)


class _HomeDataTask(QRunnable):
    """Read the complete home snapshot away from the Qt GUI thread."""

    def __init__(self, gateway: IntegrationGateway, request_id: int = 0, database=None):
        super().__init__()
        # Keep Python ownership until run() has completely returned. Qt's
        # default auto-delete can otherwise free a Python QRunnable wrapper
        # while a page is closing and its worker is still inside socket/I/O.
        self.setAutoDelete(False)
        self.gateway = gateway
        self.request_id = int(request_id)
        self.database = database
        # The task remains strongly referenced until GUI-thread cleanup, so
        # this unparented signal object is destroyed safely with the wrapper.
        self.signals = _TaskSignals()
        self._done = threading.Event()

    def run(self) -> None:
        # File-backed snapshots are expensive and are not safe to fan out
        # across a burst of short-lived preview windows. Keep one snapshot
        # read active process-wide; each page still receives its own result.
        # Release the admission flag in the worker's finally block rather than
        # relying on a Qt signal reaching a page that may already be closing.
        global _HOME_DATA_ACTIVE
        try:
            with _HOME_DATA_SINGLE_FLIGHT:
                self._run_snapshot()
        finally:
            with _HOME_DATA_STATE_LOCK:
                _HOME_DATA_ACTIVE = False
            # The GUI thread polls this event before releasing the last strong
            # reference; no QObject/signal source is touched during teardown.
            self._done.set()

    def _run_snapshot(self) -> None:
        try:
            query_metrics = {
                "health": 0,
                "data_center_snapshot": 0,
                "draw_latest": 0,
                "draw_recent": 0,
                "vip_latest": 0,
                "vip_issue_list": 0,
            }
            health = dict(self.gateway.health() or {})
            query_metrics["health"] += 1
            snapshot = self.gateway.data_center.snapshot(recent_limit=100)
            query_metrics["data_center_snapshot"] += 1
            recent_draws = _ordered_by_issue(self.gateway.draws.recent(100))
            query_metrics["draw_recent"] += 1
            # `recent_draws` is already ordered and contains the latest
            # committed draw; avoid a second latest() query on every refresh.
            latest_candidates = recent_draws
            if not latest_candidates:
                fallback_latest = self.gateway.draws.latest()
                query_metrics["draw_latest"] += 1
                latest_candidates = _ordered_by_issue((fallback_latest,))
            latest = latest_candidates[0] if latest_candidates else None
            scratch_enabled = None
            read_setting = getattr(self.database, "get_setting", None)
            if callable(read_setting):
                try:
                    scratch_enabled = str(read_setting("scratch_enabled", "1")) == "1"
                except Exception:
                    logger.warning("home background preference read failed; preserve current setting", exc_info=True)
            vip_batches = _load_vip_batches(self.gateway, 100)
            query_metrics["vip_issue_list"] += 1
            # The bounded batch load already returns newest-first.
            batch_candidates = vip_batches
            vip_batch = batch_candidates[0] if batch_candidates else None
            plan_stats = _compute_plan_stats(
                vip_batch,
                vip_batches,
                {str(item.issue): item for item in recent_draws},
            )
            strategy_status = {}
            strategies = ()
            try:
                strategy_status = dict(self.gateway.strategies.status() or {})
                loader = getattr(self.gateway.strategies, "list_strategies", None)
                strategies = tuple(loader(200) or ()) if callable(loader) else ()
            except Exception as exc:
                # Strategy research storage is optional on a fresh install.
                # Keep the primary draw/VIP100 dashboard usable while retaining
                # a diagnostic record for the unavailable summary.
                logger.warning(
                    "home strategy summary unavailable: %s: %s",
                    type(exc).__name__,
                    exc,
                    exc_info=True,
                )
            payload = {
                "health": health,
                "latest": latest,
                "snapshot": snapshot,
                "recent_draws": recent_draws,
                "vip_batch": vip_batch,
                "vip_batches": vip_batches,
                "plan_stats": plan_stats,
                "strategy_status": strategy_status,
                "strategies": strategies,
                "query_metrics": query_metrics,
                "scratch_enabled": scratch_enabled,
                "_request_id": self.request_id,
            }
        except Exception as exc:
            logger.exception("home background data load failed")
            try:
                self.signals.failed.emit(f"{type(exc).__name__}: {exc}")
            except RuntimeError:
                return
            return
        try:
            self.signals.finished.emit(payload)
        except RuntimeError:
            # Closing the application invalidates the Qt signal receiver while
            # this read-only task may still be completing.
            return


class _HomeSyncSignals(QObject):
    finished = Signal(object)


class _HomeSyncTask(QRunnable):
    """Run one announced issue, or the explicit full recovery sync."""

    def __init__(
        self,
        service: PredictionSyncService,
        issue: str | None = None,
        trace: dict[str, Any] | None = None,
    ):
        super().__init__()
        self.setAutoDelete(False)
        self.service = service
        self.issue = str(issue) if issue else None
        self.trace = dict(trace or {})
        self.signals = _HomeSyncSignals()
        self._done = threading.Event()

    def run(self) -> None:
        result: dict[str, Any]
        try:
            self.trace.setdefault("t8", time.perf_counter())
            result = (
                self.service.sync_issue(self.issue)
                if self.issue is not None
                else self.service.sync()
            )
            result = dict(result)
        except Exception as exc:
            logger.exception("home prediction sync task failed")
            result = {"status": "ERROR", "error": f"{type(exc).__name__}: {exc}"}
        self.trace["t9"] = time.perf_counter()
        result["_stage4_timing"] = self.trace
        try:
            self.signals.finished.emit(result)
        except RuntimeError:
            return
        finally:
            self._done.set()


def _release_home_task_when_done(task: _HomeDataTask) -> None:
    """Release a completed home QRunnable on the GUI thread, never in run()."""
    if task._done.is_set():
        with _HOME_DATA_STATE_LOCK:
            _ACTIVE_HOME_DATA_TASKS.discard(task)
        return
    QTimer.singleShot(10, lambda item=task: _release_home_task_when_done(item))


def _release_home_sync_task_when_done(task: _HomeSyncTask) -> None:
    if task._done.is_set():
        _ACTIVE_HOME_SYNC_TASKS.discard(task)
        return
    QTimer.singleShot(10, lambda item=task: _release_home_sync_task_when_done(item))


class HomePage(QWidget):
    """A dense desktop overview; all values come from the read-only gateway."""

    navigate_requested = Signal(str)
    refresh_started = Signal()
    refresh_completed = Signal(str)
    refresh_failed = Signal(str)

    def __init__(
        self,
        database=None,
        gateway: IntegrationGateway | None = None,
        parent=None,
        startup_lightweight: bool = False,
    ):
        super().__init__(parent)
        self.setObjectName("HomePage")
        self.database = database
        self.gateway = gateway or IntegrationGateway()
        self._draw_records: dict[str, Any] = {}
        self._deferred_loaded = not startup_lightweight
        self._startup_lightweight = bool(startup_lightweight)
        self._background_load_started = False
        self._background_loading = False
        self._background_task: _HomeDataTask | None = None
        self._background_request_id = 0
        self._closed = False
        self.last_apply_timing: dict[str, float] = {}
        self._source_refresh_pending = False
        self._manual_refresh_pending = False
        self._prediction_sync: PredictionSyncService | None = None
        self._prediction_sync_running = False
        self._prediction_sync_task: _HomeSyncTask | None = None
        self._prediction_sync_pending: tuple[str, dict[str, Any]] | None = None
        self._prediction_sync_retries: dict[str, int] = {}
        self._stage4_trace_pending: dict[str, Any] | None = None
        self.last_prediction_timing: dict[str, Any] = {}
        sync_enabled = os.environ.get(
            "WUYOU28_SYNC_ENABLED",
            "1" if getattr(sys, "frozen", False) else "0",
        ).strip().lower() in {"1", "true", "yes", "on"}
        if sync_enabled:
            paths = getattr(self.gateway, "paths", None)
            if paths is not None:
                self._prediction_sync = PredictionSyncService(paths, logger=logger)
        self._home_payload: dict[str, Any] | None = None
        self._recent_draws: tuple[Any, ...] = ()
        self._current_draw = None
        self._scratch_revealed = False
        self._scratch_enabled = True
        self._vip_batch = None
        self._vip_batches: tuple[Any, ...] = ()
        self._plan_stats: dict[int, _PlanStats] = {}
        self._selected_plan = 1
        self._plan_cards: dict[int, _PlanCard] = {}
        self._rule_rows: list[_MarkRuleRow] = []
        self._quick_startup_rendered = False
        self.countdown_service = CountdownService(self)
        self.countdown_service.changed.connect(self._on_countdown_changed)
        self._build_ui()
        if startup_lightweight:
            self._set_loading_state()
            # Preserve the existing eager admission of the single-flight
            # worker.  MainWindow's lightweight callback paints the latest
            # draw as soon as the event loop is available.
            QTimer.singleShot(0, self._start_background_load)
        else:
            self.refresh()
        read_setting = getattr(self.database, "get_setting", None)
        if not callable(read_setting) or read_setting("auto_update_data", "1") == "1":
            # Do not compete with the first home snapshot for the database.
            # The normal draw/runtime callbacks still trigger immediate
            # targeted syncs after startup.
            QTimer.singleShot(1200, self.start_prediction_sync)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self.page_header = PageHeader("首页", "开奖、倒计时与 VIP100 状态", self)
        self.updated_label = self.page_header.updated_label
        self.page_header.set_updated("最近更新 —")
        # The desktop home uses the compact top bar as its page identity. Keep
        # this header object for refresh/compatibility callers, but do not let
        # it consume the large blank block above the core cards.
        self.page_header.setVisible(False)

        self.alert = QLabel(self)
        self.alert.setObjectName("WarningText")
        self.alert.setWordWrap(True)
        self.alert.setVisible(False)
        # Keep the alert object for error-state compatibility, but keep the
        # normal dashboard free of a reserved banner area.
        root.addWidget(self.alert)

        health_panel = Card("数据健康", "正式数据读取状态", self)
        self.health_panel = health_panel
        health_grid = QGridLayout()
        health_grid.setHorizontalSpacing(10)
        health_grid.setVerticalSpacing(8)
        self.health_values: dict[str, QLabel] = {}
        health_specs = (
            ("state", "数据状态"),
            ("issue", "最新期号"),
            ("updated", "最新更新时间"),
            ("vip", "VIP100状态"),
            ("algorithms", "算法数量"),
        )
        for index, (key, caption) in enumerate(health_specs):
            metric = self._dashboard_metric(caption)
            self.health_values[key] = metric.value_label
            health_grid.addWidget(metric, index // 3, index % 3)
        health_panel.layout_body.addLayout(health_grid)
        # The visible top-right dashboard card already carries this health
        # summary; keep the legacy panel populated for compatibility without
        # consuming vertical space on the main page.
        health_panel.setVisible(False)

        draw_panel = QFrame()
        draw_panel.setObjectName("DrawBar")
        self.draw_panel = draw_panel
        draw_layout = QVBoxLayout(draw_panel)
        draw_layout.setContentsMargins(8, 4, 8, 4)
        draw_layout.setSpacing(2)

        issue_box = QVBoxLayout()
        issue_box.setSpacing(1)
        issue_caption = QLabel("当前期号")
        issue_caption.setObjectName("BarCaption")
        self.draw_issue = QLabel("—")
        self.draw_issue.setObjectName("DrawIssue")
        issue_box.addWidget(issue_caption)
        issue_box.addWidget(self.draw_issue)
        draw_layout.addLayout(issue_box)

        self.number_blocks: list[QLabel] = []
        numbers_box = QHBoxLayout()
        numbers_box.setSpacing(8)
        number_group = QHBoxLayout()
        number_group.setSpacing(8)
        for _ in range(3):
            block = QLabel("—")
            block.setObjectName("DrawBall")
            block.setAlignment(Qt.AlignCenter)
            block.setFixedSize(48, 48)
            self.number_blocks.append(block)
            number_group.addWidget(block)
        numbers_box.addLayout(number_group)
        numbers_box.addStretch(1)

        self.draw_numbers = QLabel("—")
        self.draw_numbers.setVisible(False)
        equals = QLabel("=")
        equals.setObjectName("DrawEquals")
        equals.setAlignment(Qt.AlignCenter)
        numbers_box.addWidget(equals)
        numbers_box.addSpacing(8)
        sum_box = QVBoxLayout()
        sum_box.setSpacing(1)
        sum_box.setAlignment(Qt.AlignCenter)
        sum_caption = QLabel("和值")
        sum_caption.setObjectName("BarCaption")
        self.draw_sum = QLabel("—")
        self.draw_sum.setObjectName("DrawTotal")
        self.draw_sum.setStyleSheet("font-size: 22px;")
        sum_box.addWidget(sum_caption)
        sum_box.addWidget(self.draw_sum)
        numbers_box.addLayout(sum_box)
        draw_layout.addLayout(numbers_box)

        self.draw_summary = QLabel("等待数据")
        self.draw_summary.setObjectName("DrawTags")
        # Kept as a compatibility attribute for older callers; combination
        # details are intentionally not part of the home card.
        self.draw_summary.setVisible(False)
        draw_layout.addStretch(1)
        draw_title = QLabel("最新开奖")
        draw_title.setObjectName("SectionTitle")
        draw_title.setStyleSheet("font-size: 14px;")
        draw_layout.insertWidget(0, draw_title)
        self.next_panel = QFrame()
        self.next_panel.setObjectName("NextDrawPanel")
        next_box = QVBoxLayout(self.next_panel)
        next_box.setContentsMargins(12, 6, 12, 6)
        next_box.setSpacing(2)
        next_header = QHBoxLayout()
        next_caption = QLabel("下一期开奖")
        next_caption.setObjectName("BarCaption")
        next_header.addWidget(next_caption)
        next_header.addStretch()
        next_realtime = QLabel("实时")
        next_realtime.setObjectName("NextRealtime")
        next_realtime.setStyleSheet("font-size: 12px; padding: 2px 6px;")
        next_header.addWidget(next_realtime)
        next_box.addLayout(next_header)
        self.next_issue = QLabel("—")
        self.next_issue.setObjectName("NextIssue")
        self.next_issue.setStyleSheet("font-size: 14px;")
        self.next_status = QLabel("等待数据")
        self.next_status.setObjectName("NextCountdown")
        self.next_status.setStyleSheet("font-size: 22px;")
        next_box.addWidget(self.next_issue)
        next_box.addWidget(self.next_status)
        self.next_time = QLabel("预计开奖时间 —")
        self.next_time.setObjectName("NextDrawTime")
        self.next_time.setStyleSheet("font-size: 12px;")
        next_box.addWidget(self.next_time)
        next_box.addStretch(1)

        vip_panel = QFrame()
        vip_panel.setObjectName("VipStatusPanel")
        self.vip_panel = vip_panel
        vip_layout = QVBoxLayout(vip_panel)
        vip_layout.setContentsMargins(12, 6, 12, 6)
        vip_layout.setSpacing(2)
        vip_header = QHBoxLayout()
        vip_title = QLabel("数据状态")
        self.vip_title_label = vip_title
        vip_title.setObjectName("VipPanelTitle")
        vip_title.setStyleSheet("font-size: 14px;")
        vip_header.addWidget(vip_title)
        vip_header.addStretch()
        self.vip_status_label = QLabel("正常")
        self.vip_status_label.setObjectName("StatusOnline")
        self.vip_status_label.setStyleSheet("font-size: 12px; padding: 2px 7px;")
        vip_header.addWidget(self.vip_status_label)
        vip_layout.addLayout(vip_header)
        vip_state_caption = QLabel("数据状态")
        vip_state_caption.setObjectName("VipPanelMeta")
        vip_state_caption.setStyleSheet("font-size: 12px;")
        vip_layout.addWidget(vip_state_caption)
        vip_state_row = QHBoxLayout()
        self.vip_count_label = QLabel("正常运行")
        self.vip_count_label.setObjectName("VipCountValue")
        self.vip_count_label.setStyleSheet("font-size: 22px;")
        vip_state_row.addWidget(self.vip_count_label)
        vip_total = QLabel("")
        vip_total.setObjectName("VipCountTotal")
        vip_total.setVisible(False)
        vip_state_row.addWidget(vip_total)
        vip_state_row.addStretch()
        vip_layout.addLayout(vip_state_row)
        self.vip_issue_label = QLabel("最新开奖：—")
        self.vip_issue_label.setObjectName("VipPanelNumber")
        self.data_vip_label = QLabel("VIP100：—")
        self.data_vip_label.setObjectName("VipPanelNumber")
        self.data_updated_label = QLabel("数据缺口：—")
        self.data_updated_label.setObjectName("VipPanelNumber")
        details_row = QHBoxLayout()
        details_row.setSpacing(8)
        for label in (self.vip_issue_label, self.data_vip_label, self.data_updated_label):
            label.setAlignment(Qt.AlignCenter)
            label.setMinimumWidth(0)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            label.setStyleSheet("font-size: 12px;")
            details_row.addWidget(label, 1)
        # Keep legacy labels populated for compatibility callers, but do not
        # surface repeated issue/VIP/gap details on the final home card.
        details_host = QWidget()
        details_host.setLayout(details_row)
        details_host.setVisible(False)
        vip_layout.addWidget(details_host)
        self.vip_hash_state_label = QLabel("状态：HASH_OK")
        self.vip_hash_state_label.setObjectName("VipPanelMeta")
        # HASH remains available to the detailed VIP100 page, not the home
        # dashboard card.
        self.vip_hash_state_label.setVisible(False)
        self.vip_hash_label = self.vip_hash_state_label
        vip_grid = QGridLayout()
        vip_grid.setSpacing(6)
        self.vip_group_labels: dict[str, QLabel] = {}
        for index, key in enumerate(("大单", "大双", "小单", "小双")):
            cell = QFrame()
            cell.setObjectName("VipGroupCellBig" if key.startswith("大") else "VipGroupCellSmall")
            cell_layout = QVBoxLayout(cell)
            cell_layout.setContentsMargins(8, 6, 8, 6)
            caption = QLabel(key)
            caption.setObjectName("VipGroupTitleBig" if key.startswith("大") else "VipGroupTitleSmall")
            value = QLabel("—")
            value.setObjectName("VipGroupValueBig" if key.startswith("大") else "VipGroupValueSmall")
            cell_layout.addWidget(caption)
            cell_layout.addWidget(value)
            self.vip_group_labels[key] = value
            vip_grid.addWidget(cell, index // 2, index % 2)
        vip_grid_host = QWidget()
        vip_grid_host.setLayout(vip_grid)
        vip_grid_host.setVisible(False)
        vip_layout.addWidget(vip_grid_host)

        for panel in (draw_panel, self.next_panel, vip_panel):
            panel.setFixedHeight(110)
            panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        hero_row = QHBoxLayout()
        hero_row.setSpacing(8)
        hero_row.addWidget(draw_panel, 4)
        hero_row.addWidget(self.next_panel, 3)
        hero_row.addWidget(vip_panel, 3)
        for panel in (draw_panel, self.next_panel, vip_panel):
            panel.setVisible(False)
        root.addLayout(hero_row)
        # Product dashboard sections stay compact and visible below the
        # three primary cards; legacy technical strips remain hidden.
        # The top-right data-health card is the only visible health summary.
        # Keep this legacy panel detached so it cannot introduce blank space.

        status_panel = QFrame(self)
        self.status_panel = status_panel
        status_panel.setObjectName("EngineStatusLine")
        status_layout = QHBoxLayout(status_panel)
        status_layout.setContentsMargins(10, 5, 10, 5)
        status_layout.setSpacing(12)
        self.status_tokens: dict[str, QLabel] = {}
        for key in ("yu28", "vip", "hash", "strategy", "health"):
            token = QLabel("—")
            token.setObjectName("StatusToken")
            self.status_tokens[key] = token
            status_layout.addWidget(token)
        status_layout.addStretch()
        self.status_update = QLabel("更新时间 —")
        self.status_update.setObjectName("UpdateTime")
        status_layout.addWidget(self.status_update)
        status_panel.setVisible(False)
        self.status_panel = status_panel

        # Keep the legacy status cards and status strip populated for callers,
        # but use the compact dashboard metrics above for the visible home UI.
        self.status_cards: dict[str, StatCard] = {}
        for key in ("yu28", "vip", "strategy", "health"):
            card = StatCard(key, compact=True, parent=self)
            card.setVisible(False)
            self.status_cards[key] = card

        strategy_panel = Card("智能选法摘要", "当前研究结果与观察状态", self)
        self.strategy_panel = strategy_panel
        strategy_grid = QGridLayout()
        strategy_grid.setHorizontalSpacing(16)
        strategy_grid.setVerticalSpacing(8)
        self.strategy_values: dict[str, QLabel] = {}
        for index, (key, caption) in enumerate((
            ("top", "当前前列策略"),
            ("validation", "验证表现"),
            ("recent", "最近表现"),
            ("latest", "最近回测"),
            ("observed", "观察策略数量"),
        )):
            metric = self._dashboard_metric(caption)
            self.strategy_values[key] = metric.value_label
            strategy_grid.addWidget(metric, index // 3, index % 3)
        strategy_panel.layout_body.addLayout(strategy_grid)
        strategy_panel.setVisible(False)

        quick_panel = Card("快速入口", "常用功能")
        self.quick_panel = quick_panel
        quick_panel.setParent(self)
        quick_layout = QHBoxLayout()
        quick_layout.setSpacing(10)
        for label, target in (
            ("VIP100", "VIP100"),
            ("智能选法", "智能选法"),
            ("模拟测试", "模拟测试"),
        ):
            button = QPushButton(label, self)
            button.setObjectName("HomeQuickButton")
            button.clicked.connect(lambda _checked=False, name=target: self.navigate_requested.emit(name))
            quick_layout.addWidget(button, 1)
        quick_panel.layout_body.addLayout(quick_layout)
        quick_panel.setVisible(False)

        # Legacy panels stay instantiated and refreshed for the layout editor
        # and older callers, but complex tables are no longer shown on home.
        recent_panel = QFrame()
        self.recent_panel = recent_panel
        recent_panel.setObjectName("WorkPanel")
        recent_panel.setMinimumHeight(300)
        recent_panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        recent_layout = QVBoxLayout(recent_panel)
        recent_layout.setContentsMargins(12, 10, 12, 10)
        recent_layout.setSpacing(7)
        recent_header = QHBoxLayout()
        recent_title = QLabel("最近开奖")
        recent_title.setObjectName("SectionTitle")
        recent_header.addWidget(recent_title)
        recent_header.addStretch()
        recent_header.addWidget(QLabel("最近 100 期"), 0, Qt.AlignRight)
        recent_layout.addLayout(recent_header)
        self.recent_table = QTableWidget(0, 6)
        self.recent_table.setObjectName("RecentDrawTable")
        self.recent_table.setHorizontalHeaderLabels(("期号", "开奖", "和值", "组合", "时间", "状态"))
        self.recent_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.recent_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.recent_table.setSelectionMode(QTableWidget.SingleSelection)
        self.recent_table.setAlternatingRowColors(True)
        self.recent_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.recent_table.setWordWrap(False)
        self.recent_table.setTextElideMode(Qt.ElideRight)
        self.recent_table.verticalHeader().setVisible(False)
        self.recent_table.verticalHeader().setDefaultSectionSize(36)
        header = self.recent_table.horizontalHeader()
        for column in range(self.recent_table.columnCount()):
            header.setSectionResizeMode(column, QHeaderView.Fixed)
        for column, width in ((0, 92), (2, 56), (3, 64), (5, 68)):
            header.resizeSection(column, width)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        polish_table(self.recent_table, 300)
        self.recent_table.setMinimumHeight(240)
        self.recent_table.setMaximumHeight(16777215)
        self.recent_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        recent_layout.addWidget(self.recent_table, 1)
        recent_panel.setVisible(False)
        root.addWidget(recent_panel, 1)
        self.home_page_scroll = QScrollArea()
        self.home_page_scroll.setObjectName("HomePageScroll")
        self.home_page_scroll.setWidgetResizable(True)
        self.home_page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.home_page_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.home_page_content = QWidget()
        self.home_page_content.setObjectName("HomePageScrollContent")
        # The compact history replacement is shorter than the former
        # prediction workspace; keep the scroll surface free of an artificial
        # blank tail.
        self.home_page_content.setMinimumHeight(900)
        confirmed_root = QVBoxLayout(self.home_page_content)
        self.home_page_scroll.setWidget(self.home_page_content)
        root.addWidget(self.home_page_scroll, 1)
        self._build_confirmed_home(confirmed_root)

        self.summary_panel = QFrame(self)
        summary_column = QVBoxLayout(self.summary_panel)
        summary_column.setSpacing(8)
        self.vip_summary = self._summary_panel("VIP100 当前期", "等待数据")
        self.omission_summary = self._summary_panel("当前遗漏", "由正式遗漏页面提供")
        summary_column.addWidget(self.vip_summary)
        summary_column.addWidget(self.omission_summary)
        summary_column.addStretch()
        self.summary_panel.setVisible(False)

        # Compatibility shortcuts retained for older callers. The visible
        # quick-entry cards above are the primary home actions.
        for label, target in (("遗漏统计", "遗漏统计"), ("开奖走势", "开奖走势")):
            button = QPushButton(label, self)
            button.setVisible(False)
            button.clicked.connect(lambda _checked=False, name=target: self.navigate_requested.emit(name))

    @staticmethod
    def _dashboard_metric(title: str) -> QFrame:
        metric = QFrame()
        metric.setObjectName("HomeMetric")
        layout = QVBoxLayout(metric)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(3)
        caption = QLabel(title)
        caption.setObjectName("HomeMetricTitle")
        value = QLabel("—")
        value.setObjectName("HomeMetricValue")
        value.setWordWrap(True)
        layout.addWidget(caption)
        layout.addWidget(value)
        metric.value_label = value  # type: ignore[attr-defined]
        return metric

    def _build_confirmed_home(self, root: QVBoxLayout) -> None:
        """Build the four fixed home regions over the existing read-only data layer."""
        self.confirmed_home_layout = root
        root.setContentsMargins(
            PAGE_SIDE_MARGIN,
            PAGE_TOP_MARGIN,
            PAGE_SIDE_MARGIN,
            PAGE_BOTTOM_MARGIN,
        )
        root.setSpacing(8)
        self.setStyleSheet(
            """
            QWidget#HomePage { background: #FFFFFF; }
            QWidget#HomePage QLabel, QWidget#HomePage QCheckBox { background: transparent; }
            QFrame#HomeDrawCard, QFrame#HomeDetail {
                background: #FFFFFF; border: 1px solid #DCE5EE; border-radius: 6px;
            }
            QWidget#HomeResultContent { background: #FFFFFF; }
            QFrame#HomeCountdownCard { background: #FFFFFF; border: 1px solid #DCE5EE; border-radius: 6px; }
            QFrame#HomeControls, QFrame#HomePlans { background: #FFFFFF; border: 0; border-radius: 0; }
            QLabel#HomeIssueTime { color: #172033; font-size: 13px; }
            QLabel#HomeExpression { color: #111827; font-size: 22px; font-weight: 700; }
            QWidget#HomePage QLabel#HomeTotal { background: #3478F6; color: #FFFFFF; border: 0; border-radius: 22px; font-size: 22px; font-weight: 750; }
            QLabel#HomeCountdownCaption, QLabel#HomeControlLabel, QLabel#HomeMuted {
                color: #70839B; font-size: 12px;
            }
            QLabel#HomeCountdown { color: #1F5EFF; font-size: 30px; font-weight: 750; }
            QLabel#HomeScratchHint { color: #70839B; font-size: 12px; }
            QPushButton#HomeScratchButton { background: #1F5EFF; color: #FFFFFF; border: 1px solid #1F5EFF; border-radius: 5px; padding: 5px 12px; min-height: 28px; font-weight: 600; }
            QPushButton#HomeScratchButton:hover:enabled { background: #174BC5; border-color: #174BC5; }
            QPushButton#HomeScratchButton:disabled { background: #F6F8FB; color: #A0ACBB; border-color: #DCE5EE; }
            QWidget#HomeScratchOverlay { background: transparent; border: 0; }
            QProgressBar#HomeCountdownProgress { background: #E6EDF5; border: 0; border-radius: 5px; min-height: 10px; max-height: 10px; }
            QProgressBar#HomeCountdownProgress::chunk { background: #1F5EFF; border-radius: 5px; }
            QLabel#HomeSectionTitle { color: #20354F; font-size: 16px; font-weight: 700; }
            QWidget#HomePage QLabel#HomeTagRed { background: #F23B3B; color: #FFFFFF; border: 1px solid #F23B3B; border-radius: 3px; padding: 2px 6px; font-weight: normal; }
            QWidget#HomePage QLabel#HomeTagBlue { background: #1F5EFF; color: #FFFFFF; border: 1px solid #1F5EFF; border-radius: 3px; padding: 2px 6px; font-weight: normal; }
            QFrame#HomeRecentItem { background: #F6F7F9; border: 0; border-radius: 8px; }
            QLabel#HomeRecentIssue { color: #70839B; font-size: 12px; }
            QLabel#HomeRecentTotal { color: #20354F; font-size: 15px; font-weight: 700; }
            QPushButton#HomeModeButton { background: #FFFFFF; color: #526176; border: 1px solid #DCE5EE; border-radius: 4px; padding: 4px 14px; min-height: 24px; font-weight: normal; }
            QPushButton#HomeModeButton:checked { background: #F3F6FF; color: #1F5EFF; border-color: #1F5EFF; font-weight: normal; }
            QPushButton#HomeAddRule { background: #F3F5F7; color: #20354F; border: 0; border-radius: 2px; padding: 5px 14px; min-height: 22px; text-align: left; }
            QPushButton#HomeAddRule:hover { background: #E9EDF2; }
            QPushButton#HomeRuleDelete { background: #FDE9E9; color: #F23B3B; border: 0; border-radius: 2px; padding: 4px 12px; min-height: 24px; }
            QPushButton#HomeRuleDelete:hover { background: #FBDADA; color: #F23B3B; }
            QFrame#HomeRuleRow { background: #FFFFFF; border: 0; }
            QFrame#HomeRuleRow QComboBox, QFrame#HomeRuleRow QDoubleSpinBox { background: #F3F5F7; border: 0; border-radius: 2px; min-height: 32px; padding: 0 10px; }
            QFrame#HomePlanCard { background: #FFFFFF; border: 1px solid #DCE5EE; border-radius: 5px; }
            QFrame#HomePlanCard:hover { border-color: #9FC2F4; background: #FAFCFF; }
            QLabel#HomePlanTitle { background: transparent; color: #20354F; font-size: 13px; font-weight: 700; }
            QLabel#HomePlanMetric { background: transparent; color: #526176; font-size: 11px; }
            QLabel#HomePlanAccuracy { background: transparent; color: #20354F; font-size: 17px; font-weight: 700; }
            QWidget#HomePage QLabel#HomePlanCount { background: #F3F5F7; color: #1F5EFF; border: 0; border-radius: 10px; padding: 2px 8px; font-size: 11px; font-weight: 700; }
            QWidget#HomePage QLabel#HomePlanSummary { background: #F6F7F9; color: #526176; border: 0; padding: 9px 12px; font-size: 12px; }
            QLabel#HomeDetailStats { background: transparent; color: #70839B; font-size: 12px; padding: 2px 0 4px 0; }
            QScrollArea#HomePageScroll { background: #FFFFFF; border: 0; }
            QWidget#HomePageScrollContent { background: #FFFFFF; }
            QScrollArea#HomePlanScroll { background: #FFFFFF; border: 0; }
            QScrollArea#HomePlanScroll > QWidget > QWidget { background: #FFFFFF; }
            QTableWidget#HomePlanHistory { background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 3px; gridline-color: #E9EDF2; font-size: 13px; }
            QTableWidget#HomePlanHistory::item { background: #FFFFFF; color: #20354F; border-bottom: 1px solid #E9EDF2; }
            QTableWidget#HomePlanHistory QHeaderView::section { background: #F3F5F7; color: #536B84; border: 0; border-bottom: 1px solid #DCE5EE; padding: 5px; font-size: 13px; font-weight: 500; }
            QWidget#HomeTableCell { background: #FFFFFF; }
            QLabel#HomeDrawExpression, QLabel#HomeDrawTotal { color: #20354F; font-size: 13px; }
            QLabel#HomeDrawTotal { font-weight: 700; }
            QWidget#HomePage QLabel#HomeDrawTotalBadge { background: #2F6BFF; color: #FFFFFF; border: 0; border-radius: 15px; font-size: 13px; font-weight: 700; }
            """
        )

        # 1. Current draw and recent five draws.
        self.home_draw_card = QFrame()
        self.home_draw_card.setObjectName("HomeDrawCard")
        draw_card_layout = QVBoxLayout(self.home_draw_card)
        self.home_draw_card.setFixedHeight(178)
        draw_card_layout.setContentsMargins(20, 18, 20, 14)
        draw_card_layout.setSpacing(9)
        draw_main = QHBoxLayout()
        draw_main.setSpacing(12)
        draw_left = QVBoxLayout()
        draw_left.setSpacing(0)
        issue_header = QHBoxLayout()
        issue_header.setSpacing(10)
        self.home_issue_time = QLabel("第 — 期    —")
        self.home_issue_time.setObjectName("HomeIssueTime")
        issue_header.addWidget(self.home_issue_time)
        issue_header.addStretch(1)
        self.scratch_button = QPushButton("◉ 显示", self)
        self.scratch_button.setObjectName("HomeScratchButton")
        self.scratch_button.setEnabled(False)
        self.scratch_button.setVisible(False)
        self.scratch_button.clicked.connect(self._toggle_scratch_mode)
        draw_left.addLayout(issue_header)
        result_host = QWidget()
        result_stack = QStackedLayout(result_host)
        result_stack.setStackingMode(QStackedLayout.StackingMode.StackAll)
        result_content = QWidget()
        result_content.setObjectName("HomeResultContent")
        result_row = QHBoxLayout(result_content)
        result_row.setSpacing(8)
        self.home_expression = QLabel("—")
        self.home_expression.setObjectName("HomeExpression")
        self.home_expression.setFixedHeight(44)
        self.home_expression.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.home_total = QLabel("—")
        self.home_total.setObjectName("HomeTotal")
        self.home_total.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.home_total.setFixedSize(44, 44)
        self.home_size_tag = self._result_tag("—")
        self.home_parity_tag = self._result_tag("—")
        result_row.addWidget(self.home_expression, 0, Qt.AlignmentFlag.AlignVCenter)
        result_row.addWidget(self.home_total, 0, Qt.AlignmentFlag.AlignVCenter)
        result_row.addSpacing(6)
        result_row.addWidget(self.home_size_tag, 0, Qt.AlignmentFlag.AlignVCenter)
        result_row.addWidget(self.home_parity_tag, 0, Qt.AlignmentFlag.AlignVCenter)
        result_row.addStretch(1)
        result_stack.addWidget(result_content)
        self.scratch_overlay = _ScratchOverlay(result_host)
        self.scratch_overlay.revealed.connect(self._on_scratch_revealed)
        result_stack.addWidget(self.scratch_overlay)
        result_stack.setAlignment(
            self.scratch_overlay,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        )
        self.home_result_host = result_host
        draw_left.addWidget(result_host)
        draw_main.addLayout(draw_left, 1)
        draw_card_layout.addLayout(draw_main)
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet("background: #E5E9EF; border: 0;")
        draw_card_layout.addWidget(divider)
        recent_row = QHBoxLayout()
        recent_row.setSpacing(8)
        recent_title = QLabel("最近5期")
        recent_title.setObjectName("HomeMuted")
        recent_title.setFixedWidth(58)
        recent_row.addWidget(recent_title)
        self.home_recent_items: list[dict[str, QLabel]] = []
        for _ in range(5):
            item = QFrame()
            item.setObjectName("HomeRecentItem")
            item.setFixedHeight(34)
            item_layout = QHBoxLayout(item)
            item_layout.setContentsMargins(10, 5, 10, 5)
            item_layout.setSpacing(5)
            issue_label = QLabel("—")
            issue_label.setObjectName("HomeRecentIssue")
            total_label = QLabel("—")
            total_label.setObjectName("HomeRecentTotal")
            size_tag = self._result_tag("—", compact=True)
            parity_tag = self._result_tag("—", compact=True)
            item_layout.addWidget(issue_label)
            item_layout.addWidget(total_label)
            item_layout.addWidget(size_tag)
            item_layout.addWidget(parity_tag)
            item_layout.addStretch(1)
            recent_row.addWidget(item, 1)
            self.home_recent_items.append(
                {"host": item, "issue": issue_label, "total": total_label, "size": size_tag, "parity": parity_tag}
            )
        draw_card_layout.addLayout(recent_row)
        countdown_card = QFrame()
        countdown_card.setObjectName("HomeCountdownCard")
        countdown_card.setFixedHeight(178)
        countdown_layout = QVBoxLayout(countdown_card)
        countdown_layout.setContentsMargins(20, 18, 20, 18)
        countdown_layout.setSpacing(8)
        countdown_header = QHBoxLayout()
        countdown_caption = QLabel("下一期开奖倒计时")
        self.countdown_caption = countdown_caption
        countdown_caption.setObjectName("HomeCountdownCaption")
        countdown_header.addWidget(countdown_caption)
        countdown_header.addStretch(1)
        self.next_issue_card = QLabel("第 — 期")
        self.next_issue_card.setObjectName("HomeCountdownCaption")
        countdown_header.addWidget(self.next_issue_card)
        countdown_layout.addLayout(countdown_header)
        self.home_countdown = QLabel("等待开奖")
        self.home_countdown.setObjectName("HomeCountdown")
        self.home_countdown.setAlignment(Qt.AlignmentFlag.AlignCenter)
        countdown_layout.addWidget(self.home_countdown)

        countdown_meta = QHBoxLayout()
        self.countdown_eta_label = QLabel("预计开奖 —")
        self.countdown_eta_label.setObjectName("HomeScratchHint")
        countdown_meta.addWidget(self.countdown_eta_label)
        countdown_meta.addStretch(1)
        self.countdown_cycle_hint = QLabel("约 3.5 分钟一期")
        countdown_meta.addWidget(self.countdown_cycle_hint)
        countdown_layout.addLayout(countdown_meta)
        self.home_countdown_progress = QProgressBar()
        self.home_countdown_progress.setObjectName("HomeCountdownProgress")
        self.home_countdown_progress.setRange(0, 210)
        self.home_countdown_progress.setValue(0)
        self.home_countdown_progress.setTextVisible(False)
        countdown_layout.addWidget(self.home_countdown_progress)
        top_draw_row = QHBoxLayout()
        top_draw_row.setSpacing(12)
        top_draw_row.addWidget(countdown_card, 1)
        top_draw_row.addWidget(self.home_draw_card, 1)
        root.addLayout(top_draw_row)

        # The former prediction workspace is intentionally not constructed on
        # the live homepage. Replace that entire section with one compact,
        # real-data history view and stop building the obsolete widgets below.
        self._legacy_prediction_ui_removed = True
        self._install_embedded_history(root)
        return

        # 2. Plan controls and ordered marking rules.
        self.home_controls = QFrame()
        self.home_controls.setObjectName("HomeControls")
        controls_layout = QVBoxLayout(self.home_controls)
        controls_layout.setContentsMargins(0, 8, 0, 12)
        controls_layout.setSpacing(8)
        mode_row = QHBoxLayout()
        mode_row.setSpacing(10)
        mode_label = QLabel("预测分类")
        mode_label.setObjectName("HomeControlLabel")
        mode_row.addWidget(mode_label)
        self.plan_mode_group = QButtonGroup(self)
        self.plan_mode_group.setExclusive(True)
        self.plan_mode_buttons: dict[str, QPushButton] = {}
        combination_button = QPushButton("组合")
        combination_button.setObjectName("HomeModeButton")
        combination_button.setCheckable(True)
        combination_button.setChecked(True)
        combination_button.clicked.connect(self._set_plan_mode)
        self.plan_mode_group.addButton(combination_button)
        self.plan_mode_buttons["组合"] = combination_button
        mode_row.addWidget(combination_button)
        mode_row.addStretch(1)
        controls_layout.addLayout(mode_row)
        display_label = QLabel("卡片显示")
        display_label.setObjectName("HomeControlLabel")
        controls_layout.addWidget(display_label)
        display_row = QHBoxLayout()
        display_row.setSpacing(18)
        self.plan_display_checks: dict[str, QCheckBox] = {}
        for key, caption in (
            ("prediction", "当前预测"),
            ("accuracy", "准确率"),
            ("result", "正确错误期数"),
            ("streak", "当前连中连错"),
        ):
            checkbox = QCheckBox(caption)
            checkbox.setChecked(True)
            checkbox.setIcon(_plan_check_icon(True))
            checkbox.setIconSize(QSize(14, 14))
            checkbox.setStyleSheet(
                "QCheckBox {spacing: 8px;}"
                "QCheckBox::indicator {width: 0; height: 0;}"
            )
            checkbox.toggled.connect(
                lambda checked, control=checkbox: control.setIcon(
                    _plan_check_icon(checked)
                )
            )
            checkbox.toggled.connect(self._apply_card_visibility)
            self.plan_display_checks[key] = checkbox
            display_row.addWidget(checkbox)
        display_row.addStretch(1)
        controls_layout.addLayout(display_row)
        rule_label = QLabel("标记规则")
        rule_label.setObjectName("HomeControlLabel")
        controls_layout.addWidget(rule_label)
        self.rule_rows_layout = QVBoxLayout()
        self.rule_rows_layout.setSpacing(8)
        controls_layout.addLayout(self.rule_rows_layout)
        add_rule = QPushButton("+ 新增标记规则")
        add_rule.setObjectName("HomeAddRule")
        add_rule.clicked.connect(self._add_rule)
        controls_layout.addWidget(add_rule, 0, Qt.AlignmentFlag.AlignLeft)
        rule_note = QLabel("命中规则的计划卡片将以对应颜色标记；多条规则自上而下优先匹配。指标单位为期。")
        rule_note.setObjectName("HomeMuted")
        controls_layout.addWidget(rule_note)
        root.addWidget(self.home_controls)
        self._add_rule()

        # 3. The 100 plans in an independent responsive scroll area.
        self.home_plans = QFrame()
        self.home_plans.setObjectName("HomePlans")
        self.home_plans.setFixedHeight(346)
        plans_layout = QVBoxLayout(self.home_plans)
        plans_layout.setContentsMargins(0, 4, 0, 8)
        plans_layout.setSpacing(7)
        plans_header = QHBoxLayout()
        plans_title = QLabel("无忧计划")
        plans_title.setObjectName("HomeSectionTitle")
        plans_header.addWidget(plans_title)
        self.plan_count_label = QLabel("100")
        self.plan_count_label.setObjectName("HomePlanCount")
        plans_header.addWidget(self.plan_count_label)
        plans_header.addStretch(1)
        plans_layout.addLayout(plans_header)
        self.plan_summary = QLabel("符合标记 0    大单0   大双0   小单0   小双0")
        self.plan_summary.setObjectName("HomePlanSummary")
        plans_layout.addWidget(self.plan_summary)
        self.plan_scroll = QScrollArea()
        self.plan_scroll.setObjectName("HomePlanScroll")
        self.plan_scroll.setWidgetResizable(True)
        self.plan_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.plan_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.plan_scroll.setFixedHeight(262)
        self.plan_grid_host = QWidget()
        self.plan_grid_host.setStyleSheet("background: #FFFFFF;")
        self.plan_grid = QGridLayout(self.plan_grid_host)
        self.plan_grid.setContentsMargins(0, 0, 0, 0)
        self.plan_grid.setHorizontalSpacing(10)
        self.plan_grid.setVerticalSpacing(10)
        self.plan_scroll.setWidget(self.plan_grid_host)
        plans_layout.addWidget(self.plan_scroll, 1)
        root.addWidget(self.home_plans, 1)
        for position in range(1, 101):
            card = _PlanCard(position, self.plan_grid_host)
            card.clicked.connect(self._select_plan)
            self._plan_cards[position] = card
        self._relayout_plan_cards()

        # 4. Selected plan's latest 20 prediction results.
        self.home_detail = QFrame()
        self.home_detail.setObjectName("HomeDetail")
        self.home_detail.setMinimumHeight(180)
        detail_layout = QVBoxLayout(self.home_detail)
        self.plan_detail_layout = detail_layout
        detail_layout.setContentsMargins(12, 8, 12, 10)
        detail_layout.setSpacing(5)
        detail_header = QHBoxLayout()
        self.plan_detail_title = QLabel("无忧计划1 最近20期开奖历史")
        self.plan_detail_title.setObjectName("HomeSectionTitle")
        detail_header.addWidget(self.plan_detail_title)
        detail_header.addStretch(1)
        detail_layout.addLayout(detail_header)
        self.plan_detail_stats = QLabel("准确率 —    正确期数 —    错误期数 —    当前状态 —")
        self.plan_detail_stats.setObjectName("HomeDetailStats")
        self.plan_detail_stats.setAlignment(Qt.AlignmentFlag.AlignCenter)
        detail_layout.addWidget(self.plan_detail_stats)
        self.plan_history_table = _HomePlanHistoryTable(0, 5)
        self.plan_history_table.setObjectName("HomePlanHistory")
        self.plan_history_table.wheel_target = self.home_page_scroll
        self.plan_history_table.setHorizontalHeaderLabels(
            ("期号", "开奖时间", "预测", "和值", "对错")
        )
        self.plan_history_table.verticalHeader().setVisible(False)
        self.plan_history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.plan_history_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.plan_history_table.setWordWrap(False)
        self.plan_history_table.setShowGrid(False)
        self.plan_history_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.plan_history_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        detail_vertical_header = self.plan_history_table.verticalHeader()
        detail_vertical_header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        detail_vertical_header.setMinimumSectionSize(45)
        detail_vertical_header.setDefaultSectionSize(45)
        detail_header_view = self.plan_history_table.horizontalHeader()
        detail_header_view.setFixedHeight(38)
        detail_header_view.setMinimumSectionSize(96)
        for column in range(5):
            detail_header_view.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
            header_item = self.plan_history_table.horizontalHeaderItem(column)
            if header_item is not None:
                header_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        detail_layout.addWidget(self.plan_history_table, 1)
        root.addWidget(self.home_detail)
        self._fit_plan_history_height()

    def _install_embedded_history(self, root: QVBoxLayout) -> None:
        self._build_prediction_summary(root)
        self.home_history_page = HistoryPage(
            self.database,
            parent=self.home_page_content,
            gateway=self.gateway,
            compact=True,
            defer_initial_refresh=self._startup_lightweight,
        )
        self.home_history_page.setObjectName("HomeEmbeddedHistory")
        root.addWidget(self.home_history_page)

    def _build_prediction_summary(self, root: QVBoxLayout) -> None:
        """Show the next issue and its four prediction counts in one centered row."""
        panel = QFrame(self.home_page_content)
        panel.setObjectName("HomePredictionSummary")
        panel.setStyleSheet(
            "QFrame#HomePredictionSummary{background:#F7F9FC;border:1px solid #E1E8F0;"
            "border-radius:6px;} QLabel{color:#536B84;font-size:12px;}"
            "QLabel#PredictionCount{color:#172033;font-size:15px;font-weight:700;}"
            "QLabel#PredictionIssue{color:#172033;font-size:15px;font-weight:700;}"
        )
        layout = QGridLayout(panel)
        layout.setContentsMargins(18, 9, 18, 9)
        layout.setHorizontalSpacing(12)
        layout.setVerticalSpacing(2)
        layout.setColumnStretch(0, 1)
        for column in range(1, 5):
            layout.setColumnStretch(column, 1)

        issue_caption = QLabel("下一期")
        issue_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        issue_caption.setStyleSheet("font-weight:600;color:#263B59;")
        self.next_prediction_issue = QLabel("—")
        self.next_prediction_issue.setObjectName("PredictionIssue")
        self.next_prediction_issue.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(issue_caption, 0, 0)
        layout.addWidget(self.next_prediction_issue, 1, 0)

        self.next_prediction_counts = {}
        for column, group in enumerate(("大单", "大双", "小单", "小双"), 1):
            caption = QLabel(group)
            caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
            value = QLabel("—")
            value.setObjectName("PredictionCount")
            value.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(caption, 0, column)
            layout.addWidget(value, 1, column)
            self.next_prediction_counts[group] = value
        # Compatibility-only hooks for older callers. They are intentionally
        # detached from the visible layout; result fields were removed from
        # the homepage UI.
        self.next_result_value = QLabel("—", self)
        self.next_result_value.setVisible(False)
        self.next_result_input = QLineEdit(self)
        self.next_result_input.setVisible(False)
        self.next_result_summary = QLabel("正确 —  ·  错误 —", self)
        self.next_result_summary.setVisible(False)
        root.addWidget(panel)

    def _result_tag(self, text: str, *, compact: bool = False) -> QLabel:
        label = QLabel(text)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setMinimumWidth(28 if compact else 34)
        label.setFixedHeight(22 if compact else 28)
        self._set_result_tag(label, text)
        return label

    @staticmethod
    def _set_result_tag(label: QLabel, text: str) -> None:
        value = str(text or "—")
        label.setText(value)
        label.setObjectName(
            "HomeTagRed" if value in {"大", "双", "对"} else "HomeTagBlue"
        )
        label.style().unpolish(label)
        label.style().polish(label)

    def _add_rule(self) -> None:
        row = _MarkRuleRow(len(self._rule_rows), self.home_controls)
        row.changed.connect(self._render_plan_cards)
        row.remove_requested.connect(self._remove_rule)
        self._rule_rows.append(row)
        self.rule_rows_layout.addWidget(row)
        self._render_plan_cards()

    def _remove_rule(self, row: _MarkRuleRow) -> None:
        if row not in self._rule_rows:
            return
        self._rule_rows.remove(row)
        self.rule_rows_layout.removeWidget(row)
        row.deleteLater()
        self._render_plan_cards()

    def _set_plan_mode(self, _checked: bool = True) -> None:
        self._plan_mode = "组合"
        self._render_plan_cards()
        self._render_plan_detail()

    def _apply_card_visibility(self, *_args) -> None:
        values = {
            key: checkbox.isChecked()
            for key, checkbox in self.plan_display_checks.items()
        }
        for card in self._plan_cards.values():
            card.prediction_row.setVisible(values["prediction"])
            card.accuracy_label.setVisible(values["accuracy"])
            card.result_label.setVisible(values["result"])
            card.streak_label.setVisible(values["streak"])

    def _select_plan(self, position: int) -> None:
        self._selected_plan = max(1, min(int(position), 100))
        self._render_plan_cards()
        self._render_plan_detail()

    def _relayout_plan_cards(self) -> None:
        if not hasattr(self, "plan_grid"):
            return
        width = self.plan_scroll.viewport().width() if self.plan_scroll.viewport() else self.width()
        columns = max(1, min(6, max(1, width // 190)))
        while self.plan_grid.count():
            self.plan_grid.takeAt(0)
        for index, position in enumerate(range(1, 101)):
            self.plan_grid.addWidget(self._plan_cards[position], index // columns, index % columns)
        for column in range(columns):
            self.plan_grid.setColumnStretch(column, 1)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "plan_grid"):
            QTimer.singleShot(0, self._relayout_plan_cards)

    @staticmethod
    def _plan_metrics(
        stats: _PlanStats, mode: str
    ) -> tuple[float | None, int, int, str, int]:
        if mode == "杀组":
            return (
                stats.kill_accuracy,
                stats.kill_correct,
                stats.kill_wrong,
                stats.kill_streak_type,
                stats.kill_streak_count,
            )
        return (
            stats.accuracy,
            stats.correct,
            stats.wrong,
            stats.streak_type,
            stats.streak_count,
        )

    def _rule_color(self, stats: _PlanStats, mode: str) -> str | None:
        accuracy, correct, wrong, streak_type, streak_count = self._plan_metrics(
            stats, mode
        )
        values = {
            "准确率": accuracy,
            "正确": float(correct),
            "错误": float(wrong),
            "当前连中": float(streak_count if streak_type == "HIT" else 0),
            "当前连错": float(streak_count if streak_type == "MISS" else 0),
        }
        operators = {
            ">": lambda left, right: left > right,
            "<": lambda left, right: left < right,
            ">=": lambda left, right: left >= right,
            "<=": lambda left, right: left <= right,
            "=": lambda left, right: left == right,
        }
        for row in self._rule_rows:
            value = values.get(row.field.currentText())
            compare = operators.get(row.operator.currentText())
            if value is not None and compare is not None and compare(float(value), row.value.value()):
                return row.color
        return None

    def _render_plan_cards(self, *_args) -> None:
        if getattr(self, "_legacy_prediction_ui_removed", False):
            return
        if not hasattr(self, "_plan_cards"):
            return
        counts = Counter()
        marked = 0
        mode = "组合"
        for position, card in self._plan_cards.items():
            stats = self._plan_stats.get(position)
            combination = stats.combination if stats is not None else ""
            if combination:
                for bought in normalize_buy_groups(combination):
                    counts[bought] += 1
            labels = _plan_display_labels(combination, "组合")
            primary = labels[0] if labels else "—"
            secondary = labels[1] if len(labels) > 1 else ""
            card.size_tag.setFixedWidth(40)
            self._set_result_tag(card.size_tag, primary)
            card.parity_tag.setVisible(bool(secondary))
            if secondary:
                card.parity_tag.setFixedWidth(40)
                self._set_result_tag(card.parity_tag, secondary)
            if stats is None:
                card.accuracy_label.setText("—")
                card.result_label.setText(
                    "<span style='color:#F23B3B'>— 对</span>&nbsp;&nbsp;"
                    "<span style='color:#1F5EFF'>— 错</span>"
                )
                card.streak_label.setText("暂无有效结果")
                mark_color = None
            else:
                accuracy, correct, wrong, streak_type, streak_count = (
                    self._plan_metrics(stats, mode)
                )
                card.accuracy_label.setText(
                    "—" if accuracy is None else f"{accuracy:.1f}%"
                )
                card.result_label.setText(
                    f"<span style='color:#F23B3B'>{correct} 对</span>&nbsp;&nbsp;"
                    f"<span style='color:#1F5EFF'>{wrong} 错</span>"
                )
                if streak_type == "HIT":
                    card.streak_label.setText(f"连中 {streak_count}")
                elif streak_type == "MISS":
                    card.streak_label.setText(f"连错 {streak_count}")
                else:
                    card.streak_label.setText("暂无有效结果")
                mark_color = self._rule_color(stats, mode)
            if mark_color:
                marked += 1
            selected = position == self._selected_plan
            if mark_color:
                border_color = mark_color
                border_width = 2 if selected else 1
                background = _soft_card_fill(mark_color)
                hover_background = _soft_card_fill(mark_color, 0.24)
            else:
                border_color = "#F23B3B"
                border_width = 2 if selected else 1
                background = "#FFF0F0"
                hover_background = "#FFE7E7"
            card.setStyleSheet(
                "QFrame#HomePlanCard {"
                f"background: {background}; border: {border_width}px solid {border_color}; "
                "border-radius: 8px;}"
                f"QFrame#HomePlanCard:hover {{background: {hover_background};}}"
                "QLabel#HomePlanTitle, QLabel#HomePlanMetric, QLabel#HomePlanAccuracy, QWidget#HomePredictionRow {"
                "background: transparent; border: 0;}"
                "QLabel#HomePlanAccuracy {color: #F23B3B; font-size: 17px; font-weight: 700;}"
                "QLabel#HomeTagRed {background: #F23B3B; color: #FFFFFF; border: 1px solid #F23B3B; "
                "border-radius: 3px; padding: 2px 6px; font-weight: normal;}"
                "QLabel#HomeTagBlue {background: #1F5EFF; color: #FFFFFF; border: 1px solid #1F5EFF; "
                "border-radius: 3px; padding: 2px 6px; font-weight: normal;}"
            )
        if hasattr(self, "plan_summary"):
            self.plan_summary.setText(
                f"符合标记 {marked}    大单{counts['大单']}   "
                f"大双{counts['大双']}   小单{counts['小单']}   "
                f"小双{counts['小双']}"
            )
            self.plan_count_label.setText(str(len(self._plan_stats) or 100))
        self._apply_card_visibility()

    def _fit_plan_history_height(self) -> None:
        if getattr(self, "_legacy_prediction_ui_removed", False):
            return
        table = self.plan_history_table
        content_height = (
            table.horizontalHeader().height()
            + table.verticalHeader().length()
            + table.frameWidth() * 2
        )
        table.setFixedHeight(max(34, content_height))
        table.verticalScrollBar().setValue(0)
        self.plan_detail_layout.activate()
        self.home_detail.setFixedHeight(
            max(180, self.plan_detail_layout.sizeHint().height())
        )
        self.confirmed_home_layout.activate()
        self.home_page_content.setMinimumHeight(
            max(1120, self.confirmed_home_layout.sizeHint().height())
        )

    def _render_plan_detail(self) -> None:
        if getattr(self, "_legacy_prediction_ui_removed", False):
            return
        if not hasattr(self, "plan_history_table"):
            return
        position = self._selected_plan
        stats = self._plan_stats.get(position)
        self.plan_detail_title.setText(f"无忧计划{position} 最近20期开奖历史")
        if stats is None:
            self.plan_detail_stats.setText(
                "准确率&nbsp; <span style='color:#172033; font-size:16px; font-weight:700'>—</span>"
                "&nbsp;&nbsp;&nbsp;&nbsp;正确期数&nbsp; <span style='color:#F23B3B; font-size:16px; font-weight:700'>—</span>&nbsp;期"
                "&nbsp;&nbsp;&nbsp;&nbsp;错误期数&nbsp; <span style='color:#1F5EFF; font-size:16px; font-weight:700'>—</span>&nbsp;期"
                "&nbsp;&nbsp;&nbsp;&nbsp;当前状态&nbsp; <span style='color:#172033; font-size:16px; font-weight:700'>—</span>"
            )
            self.plan_history_table.setRowCount(0)
            self._fit_plan_history_height()
            return
        mode = "组合"
        accuracy_value, correct, wrong, streak_type, streak_count = (
            self._plan_metrics(stats, mode)
        )
        streak_label = "当前状态"
        streak_value = "暂无有效结果"
        streak_color = "#172033"
        if streak_type == "HIT":
            streak_label = "当前连中"
            streak_value = str(streak_count)
            streak_color = "#F23B3B"
        elif streak_type == "MISS":
            streak_label = "当前连错"
            streak_value = str(streak_count)
            streak_color = "#1F5EFF"
        accuracy = "—" if accuracy_value is None else f"{accuracy_value:.1f}%"
        self.plan_detail_stats.setText(
            f"准确率&nbsp; <span style='color:#172033; font-size:16px; font-weight:700'>{accuracy}</span>"
            f"&nbsp;&nbsp;&nbsp;&nbsp;正确期数&nbsp; <span style='color:#F23B3B; font-size:16px; font-weight:700'>{correct}</span>&nbsp;期"
            f"&nbsp;&nbsp;&nbsp;&nbsp;错误期数&nbsp; <span style='color:#1F5EFF; font-size:16px; font-weight:700'>{wrong}</span>&nbsp;期"
            f"&nbsp;&nbsp;&nbsp;&nbsp;{streak_label}&nbsp; <span style='color:{streak_color}; font-size:16px; font-weight:700'>{streak_value}</span>"
            + ("&nbsp;期" if streak_type in {"HIT", "MISS"} else "")
        )
        rows = list(stats.history[:20])
        self.plan_history_table.setRowCount(len(rows))
        for row_index, record in enumerate(rows):
            values = (
                record.issue,
                _format_home_datetime(record.draw_time),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.plan_history_table.setItem(row_index, column, item)

            _numbers, parsed_total = _parse_draw(record.draw_number)
            total = record.total if record.total is not None else parsed_total
            total_host = QWidget()
            total_host.setObjectName("HomeTableCell")
            total_layout = QHBoxLayout(total_host)
            # Keep the circular total clear of the lower row boundary.  The
            # asymmetric margins move it up by two pixels without changing
            # the row height or any neighbouring column.
            total_layout.setContentsMargins(4, 0, 4, 4)
            total_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if total is None:
                total_label = QLabel("—")
                total_label.setObjectName("HomeMuted")
            else:
                total_label = QLabel(f"{total:02d}")
                total_label.setObjectName("HomeDrawTotalBadge")
                total_label.setFixedSize(30, 30)
            total_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            total_layout.addWidget(total_label)
            self.plan_history_table.setCellWidget(row_index, 3, total_host)

            prediction_host = QWidget()
            prediction_host.setObjectName("HomeTableCell")
            prediction_layout = QHBoxLayout(prediction_host)
            prediction_layout.setContentsMargins(4, 2, 4, 2)
            prediction_layout.setSpacing(8)
            prediction_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
            labels = _plan_display_labels(record.combination, "组合")
            prediction_tokens: list[str] = []
            for label in labels:
                size, parity = _split_combination(label)
                prediction_tokens.extend(token for token in (size, parity) if token)
            if prediction_tokens:
                for token in prediction_tokens:
                    prediction_layout.addWidget(self._result_tag(token, compact=True))
            else:
                pending_prediction = QLabel("—")
                pending_prediction.setObjectName("HomeMuted")
                prediction_layout.addWidget(pending_prediction)
            self.plan_history_table.setCellWidget(row_index, 2, prediction_host)
            result_host = QWidget()
            result_host.setObjectName("HomeTableCell")
            result_layout = QHBoxLayout(result_host)
            result_layout.setContentsMargins(4, 2, 4, 2)
            result_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
            display_hit = record.hit
            if display_hit is not None:
                result_layout.addWidget(
                    self._result_tag("对" if display_hit else "错", compact=True)
                )
            else:
                pending = QLabel("待开奖")
                pending.setObjectName("HomeMuted")
                result_layout.addWidget(pending)
            self.plan_history_table.setCellWidget(row_index, 4, result_host)
        self._fit_plan_history_height()

    def attach_layout_editor(self, model):
        """Reparent existing live controls; the gateway and renderers stay intact."""
        from .formal_ui_diy import HomeLayoutCanvas
        root = self.layout()

        def detach_layout(layout):
            while layout.count():
                item = layout.takeAt(0)
                if item.widget():
                    item.widget().hide()
                elif item.layout():
                    detach_layout(item.layout())
                    item.layout().deleteLater()

        while root.count():
            item = root.takeAt(0)
            if item.widget():
                item.widget().hide()
            elif item.layout():
                detach_layout(item.layout())
                item.layout().deleteLater()
        self.edit_toolbar = QFrame()
        row = QHBoxLayout(self.edit_toolbar)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel('首页 · 布局编辑模式 · 8 像素网格'))
        row.addStretch()
        root.addWidget(self.edit_toolbar)
        self.edit_toolbar.hide()
        self.layout_body = QHBoxLayout()
        self.layout_scroll = QScrollArea()
        self.layout_scroll.setWidgetResizable(True)
        self.layout_canvas = HomeLayoutCanvas(model, {
            'current': self.draw_panel, 'next': self.next_panel,
            'vip': self.vip_panel, 'history': self.recent_panel, 'status': self.status_panel,
        })
        self.layout_scroll.setWidget(self.layout_canvas)
        self.layout_body.addWidget(self.layout_scroll, 1)
        root.addLayout(self.layout_body, 1)
        self.setFocusPolicy(Qt.StrongFocus)
        return self.layout_canvas

    @staticmethod
    def _summary_panel(title: str, value: str) -> QFrame:
        panel = Card()
        panel.setObjectName("SummaryPanel")
        layout = panel.layout_body
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(3)
        caption = QLabel(title)
        caption.setObjectName("SummaryCaption")
        value_label = QLabel(value)
        value_label.setObjectName("SummaryValue")
        value_label.setWordWrap(True)
        layout.addWidget(caption)
        layout.addWidget(value_label)
        panel.value_label = value_label  # type: ignore[attr-defined]
        return panel

    def refresh(self, *, force: bool = False) -> None:
        if self._closed:
            return
        self._deferred_loaded = True
        if self._home_payload is not None and not force:
            self._apply_background_payload(self._home_payload)
            return
        if self._startup_lightweight:
            if force:
                self._home_payload = None
                self._background_load_started = False
            self.refresh_from_source()
            return
        if self._startup_lightweight and self._background_loading and not force:
            return
        try:
            health = dict(self.gateway.health() or {})
            latest = self.gateway.draws.latest()
            snapshot = self.gateway.data_center.snapshot(recent_limit=100)
            try:
                recent_draws = _ordered_by_issue(self.gateway.draws.recent(100))
            except Exception:
                recent_draws = ()
            try:
                vip_batches = _load_vip_batches(self.gateway, 100)
                repository_latest = self.gateway.vip100.latest()
                batch_candidates = _ordered_by_issue((repository_latest, *vip_batches))
                vip_batch = batch_candidates[0] if batch_candidates else None
            except Exception:
                vip_batch = None
                vip_batches = ()
            latest_candidates = _ordered_by_issue((latest, *recent_draws))
            latest = latest_candidates[0] if latest_candidates else None
            self._recent_draws = _ordered_by_issue(recent_draws)
            self._draw_records = {str(item.issue): item for item in recent_draws}
        except Exception as exc:
            self._show_error(f"首页读取失败：{type(exc).__name__}: {exc}")
            self._render_empty()
            return
        self._clear_error()
        self._render_draw(latest)
        self._render_recent_five(self._recent_draws)
        self._render_status(health, snapshot)
        self._render_recent(snapshot.get("recent", ()))
        self._render_summaries(
            health,
            vip_batch=vip_batch,
            vip_batches=vip_batches,
            omission_draws=self._recent_draws,
        )
        self._render_updated(latest)
        self._refresh_embedded_history()

    def refresh_lightweight(self) -> None:
        """Compatibility entry point for callers requesting a light refresh."""
        if self._closed:
            return
        if self._startup_lightweight:
            self._render_quick_startup_state()
            # Full cards/statistics remain authoritative and are loaded once
            # in the existing worker.  They never block the GUI thread.
            QTimer.singleShot(0, self._start_background_load)
            return
        try:
            health = dict(self.gateway.health() or {})
            latest = self.gateway.draws.latest()
        except Exception as exc:
            self._show_error(f"首页读取失败：{type(exc).__name__}: {exc}")
            self._render_empty()
            return
        self._clear_error()
        self._render_draw(latest)
        self._render_status(health)
        self._render_updated(latest)

    def _render_quick_startup_state(self) -> None:
        """Paint the latest local draw before the full dashboard snapshot."""
        if self._closed or self._quick_startup_rendered:
            return
        try:
            health = dict(self.gateway.health() or {})
            latest = self.gateway.draws.latest()
        except Exception as exc:
            logger.info("quick homepage startup read deferred: %s: %s", type(exc).__name__, exc)
            return
        self._quick_startup_rendered = True
        self._clear_error()
        self._render_draw(latest)
        self._render_status(health)
        self._render_updated(latest)

    def refresh_from_source(self) -> None:
        """Reload the home snapshot after the official draw issue advances."""
        self._home_payload = None
        if self._background_loading:
            # Invalidate the in-flight result immediately. Its completion will
            # start one coalesced replacement instead of briefly repainting
            # stale data before the newer snapshot arrives.
            self._background_request_id += 1
            self._source_refresh_pending = True
            return
        self._source_refresh_pending = False
        self._background_load_started = False
        self._start_background_load()

    def request_manual_refresh(self) -> bool:
        """Start one visible refresh request and coalesce repeated clicks."""
        if self._closed:
            return False
        if self._manual_refresh_pending:
            logger.info("homepage manual refresh coalesced: request already active")
            return False
        self._manual_refresh_pending = True
        logger.info("homepage manual refresh started")
        self.refresh_started.emit()
        self.start_prediction_sync()
        self.refresh_from_source()
        if not self._background_loading and self._background_task is None:
            self._finish_manual_refresh(
                False, "首页刷新任务暂不可用，请稍后重试"
            )
            return False
        return True

    def _finish_manual_refresh(self, success: bool, message: str) -> None:
        if not self._manual_refresh_pending:
            return
        self._manual_refresh_pending = False
        if success:
            logger.info("homepage manual refresh completed: %s", message)
            self.refresh_completed.emit(message)
        else:
            logger.error("homepage manual refresh failed: %s", message)
            self.refresh_failed.emit(message)

    def start_prediction_sync(
        self,
        issue: str | None = None,
        trace: dict[str, Any] | None = None,
    ) -> bool:
        """Start a targeted normal sync; omit issue only for gap recovery."""
        if self._closed:
            return False
        service = self._prediction_sync
        if service is None:
            return False
        if self._prediction_sync_running:
            if issue:
                requested_issue = str(issue)
                active_issue = str(
                    getattr(self._prediction_sync_task, "issue", "") or ""
                )
                if requested_issue != active_issue:
                    self._prediction_sync_pending = (
                        requested_issue,
                        dict(trace or {}),
                    )
            return False
        self._prediction_sync_running = True
        task = _HomeSyncTask(service, issue=issue, trace=trace)
        self._prediction_sync_task = task
        _ACTIVE_HOME_SYNC_TASKS.add(task)
        task_token = id(task)
        _ACTIVE_HOME_TASKS.add(task_token)
        task.signals.finished.connect(self._on_prediction_sync_finished)
        task.signals.finished.connect(lambda _value, token=task_token: _ACTIVE_HOME_TASKS.discard(token))
        _HOME_SYNC_POOL.start(task)
        QTimer.singleShot(10, lambda item=task: _release_home_sync_task_when_done(item))
        return True

    def force_sync(self) -> bool:
        """Manual refresh entry point: sync all pending data, then reload UI."""
        started = self.start_prediction_sync()
        if not started and not self._prediction_sync_running:
            self.refresh(force=True)
        return started

    @Slot(object)
    def _on_prediction_sync_finished(self, result: dict[str, Any]) -> None:
        task = self._prediction_sync_task
        self._prediction_sync_running = False
        self._prediction_sync_task = None
        if task is not None:
            QTimer.singleShot(0, lambda item=task: _release_home_sync_task_when_done(item))
        if self._closed:
            return
        trace = dict(result.get("_stage4_timing") or {}) if isinstance(result, dict) else {}
        status = str(result.get("status", "ERROR")) if isinstance(result, dict) else "ERROR"
        retryable = bool(result.get("retryable")) if isinstance(result, dict) else False
        if status in {"ERROR", "WAITING_REMOTE", "WAITING_LOCAL"}:
            log = logger.info if status in {"WAITING_REMOTE", "WAITING_LOCAL"} else logger.warning
            log("official prediction sync did not complete: %s", result)
            retry_issue = str(result.get("target_issue") or "") if isinstance(result, dict) else ""
            if retryable and retry_issue.isdigit():
                attempt = self._prediction_sync_retries.get(retry_issue, 0) + 1
                self._prediction_sync_retries[retry_issue] = attempt
                if attempt <= 8:
                    delay_ms = min(4000, 250 * (2 ** (attempt - 1)))
                    logger.info(
                        "official prediction sync retry scheduled issue=%s status=%s "
                        "error_type=%s attempt=%s delay_ms=%s",
                        retry_issue,
                        status,
                        result.get("error_type"),
                        attempt,
                        delay_ms,
                    )
                    QTimer.singleShot(
                        delay_ms,
                        lambda issue=retry_issue, value=trace: self.start_prediction_sync(
                            issue, trace=value
                        ),
                    )
                else:
                    logger.warning(
                        "official prediction sync retries exhausted issue=%s "
                        "status=%s error_type=%s attempts=%s",
                        retry_issue,
                        status,
                        result.get("error_type"),
                        attempt - 1,
                    )
        elif status == "SUCCESS":
            if trace:
                self._stage4_trace_pending = trace
            completed_issue = str(result.get("target_issue") or "") if isinstance(result, dict) else ""
            if completed_issue:
                self._prediction_sync_retries.pop(completed_issue, None)
        # A successful sync may have filled gaps or changed the next-issue
        # batch, so refresh the full homepage snapshot. On ERROR, keep the
        # current display: reloading the same 5,000-draw / 500,000-prediction
        # snapshot after every failed remote request needlessly repeats heavy
        # GUI rendering and can amplify visible pauses while retries are queued.
        if status == "SUCCESS":
            self._home_payload = None
            self._background_load_started = False
            self.refresh_from_source()
        pending = self._prediction_sync_pending
        self._prediction_sync_pending = None
        if pending is not None:
            QTimer.singleShot(
                0,
                lambda value=pending: self.start_prediction_sync(
                    value[0], trace=value[1]
                ),
            )

    def _set_loading_state(self) -> None:
        self.alert.setText("正在加载首页数据…")
        # Loading is already represented inside the three core cards. Keep
        # the alert available for failures without reserving a large banner
        # above the dashboard during normal startup.
        self.alert.setVisible(False)
        self.draw_issue.setText("加载中…")
        self.draw_numbers.setText("—")
        self.draw_sum.setText("—")
        self.draw_summary.setText("加载中…")
        self.next_issue.setText("加载中…")
        self.next_status.setText("等待数据")
        self.countdown_service.clear()
        self.next_time.setText("预计开奖时间 —")
        self._clear_next_prediction_counts()
        if hasattr(self, "home_issue_time"):
            self.home_issue_time.setText("第 — 期    正在加载")
            self.home_expression.setText("—")
            self.home_total.setText("—")
            self.home_countdown.setText("—")
        self.vip_status_label.setText("加载中…")
        self.vip_count_label.setText("加载中…")
        self.vip_issue_label.setText("最新开奖：加载中…")
        self.data_vip_label.setText("VIP100：加载中…")
        self.data_updated_label.setText("数据缺口：加载中…")
        self.vip_hash_state_label.setText("状态：加载中…")

    def closeEvent(self, event) -> None:
        self._closed = True
        self.countdown_service.stop()
        self._prediction_sync_pending = None
        self._background_request_id += 1
        self._source_refresh_pending = False
        self._manual_refresh_pending = False
        task = self._background_task
        if task is not None:
            QTimer.singleShot(10, lambda item=task: _release_home_task_when_done(item))
        sync_task = self._prediction_sync_task
        if sync_task is not None:
            QTimer.singleShot(10, lambda item=sync_task: _release_home_sync_task_when_done(item))
        super().closeEvent(event)

    def _start_background_load(self) -> None:
        if self._closed or self._background_load_started:
            return
        global _HOME_DATA_ACTIVE
        with _HOME_DATA_STATE_LOCK:
            for old_task in tuple(_ACTIVE_HOME_DATA_TASKS):
                if old_task._done.is_set():
                    _ACTIVE_HOME_DATA_TASKS.discard(old_task)
            if _HOME_DATA_ACTIVE:
                # A second window cannot be opened in the formal runtime, but
                # DEV/test previews can overlap. Do not queue another large
                # snapshot behind the single-flight worker.
                self._background_load_started = True
                self._background_loading = False
                return
            _HOME_DATA_ACTIVE = True
        self._background_load_started = True
        self._background_loading = True
        self._background_request_id += 1
        request_id = self._background_request_id
        task = _HomeDataTask(self.gateway, request_id=request_id, database=self.database)
        self._background_task = task
        with _HOME_DATA_STATE_LOCK:
            _ACTIVE_HOME_DATA_TASKS.add(task)
        task.signals.finished.connect(self._on_background_load_finished)
        task.signals.failed.connect(self._on_background_load_failed)
        _HOME_DATA_POOL.start(task)
        QTimer.singleShot(10, lambda item=task: _release_home_task_when_done(item))

    @Slot(object)
    def _on_background_load_finished(self, payload: dict[str, Any]) -> None:
        task = self._background_task
        self._background_loading = False
        self._background_task = None
        if task is not None:
            QTimer.singleShot(0, lambda item=task: _release_home_task_when_done(item))
        request_id = int(payload.get("_request_id", 0))
        is_current = not self._closed and request_id == self._background_request_id
        if is_current:
            self._deferred_loaded = True
            self._home_payload = payload
            apply_ok = self._apply_background_payload(payload)
            trace = self._stage4_trace_pending
            if trace:
                trace["t10"] = time.perf_counter()
                self.last_prediction_timing = self._timing_metrics(trace)
                logger.info("instant prediction timing=%s", self.last_prediction_timing)
                self._stage4_trace_pending = None
            if self._manual_refresh_pending:
                self._finish_manual_refresh(
                    apply_ok,
                    "首页数据刷新完成"
                    if apply_ok
                    else "首页数据已读取，但界面更新失败",
                )
        if self._source_refresh_pending and not self._closed:
            self._source_refresh_pending = False
            self._background_load_started = False
            QTimer.singleShot(0, self._start_background_load)

    @staticmethod
    def _timing_metrics(trace: dict[str, Any]) -> dict[str, Any]:
        def duration(start: str, end: str):
            left, right = trace.get(start), trace.get(end)
            if left is None or right is None:
                return "NOT_AVAILABLE"
            return round(max(0.0, float(right) - float(left)) * 1000, 3)

        return {
            "DRAW_TO_TRIGGER": duration("t2", "t3"),
            "ENGINE_DURATION": duration("t4", "t5"),
            "DB_WRITE_DURATION": duration("t5", "t6"),
            "SERVER_READY_DURATION": duration("t6", "t7"),
            "CLIENT_DISCOVERY_DELAY": duration("t7", "t8"),
            "CLIENT_SYNC_DURATION": duration("t8", "t9"),
            "GUI_REFRESH_DELAY": duration("t9", "t10"),
            "TOTAL_DRAW_TO_DISPLAY": duration("t1", "t10"),
        }

    def _apply_background_payload(self, payload: dict[str, Any]) -> bool:
        apply_started_at = time.perf_counter()
        summaries_ms = 0.0
        stages = {}
        def render(name, callback, *args, **kwargs):
            started = time.perf_counter()
            try:
                return callback(*args, **kwargs)
            finally:
                stages[name] = round((time.perf_counter()-started)*1000.0, 3)
        success = True
        try:
            health = payload["health"]
            latest = payload["latest"]
            snapshot = payload["snapshot"]
            recent_draws = _ordered_by_issue(payload["recent_draws"])
            latest_candidates = _ordered_by_issue((latest, *recent_draws))
            latest = latest_candidates[0] if latest_candidates else None
            self._recent_draws = recent_draws
            self._draw_records = {str(item.issue): item for item in recent_draws}
            self._clear_error()
            scratch = payload.get("scratch_enabled")
            if "scratch_enabled" in payload and scratch is None:
                scratch = self._scratch_enabled
            render("draw_ms", self._render_draw, latest, scratch_enabled=scratch)
            render("recent_five_ms", self._render_recent_five, self._recent_draws)
            render("status_ms", self._render_status, health, snapshot)
            render("recent_table_ms", self._render_recent, snapshot.get("recent", ()))
            summaries_started_at = time.perf_counter()
            self._render_summaries(
                health,
                vip_batch=payload.get("vip_batch"),
                vip_batches=payload.get("vip_batches"),
                strategy_status=payload.get("strategy_status"),
                strategies=payload.get("strategies"),
                omission_draws=recent_draws,
                plan_stats=payload.get("plan_stats"),
            )
            summaries_ms = (time.perf_counter() - summaries_started_at) * 1000.0
            render("updated_ms", self._render_updated, latest)
        except Exception as exc:
            success = False
            self._show_error(f"首页详细数据读取失败：{type(exc).__name__}: {exc}")
        history_started_at = time.perf_counter()
        self._refresh_embedded_history()
        applied_at = time.perf_counter()
        self.last_apply_timing = {
            **stages,
            "render_summaries_ms": round(summaries_ms, 3),
            "refresh_embedded_history_ms": round(
                max(0.0, applied_at - history_started_at) * 1000.0, 3
            ),
            "gui_apply_ms": round(
                max(0.0, applied_at - apply_started_at) * 1000.0, 3
            ),
        }
        logger.info("home GUI apply timing=%s", self.last_apply_timing)
        return success

    def _refresh_embedded_history(self) -> None:
        page = getattr(self, "home_history_page", None)
        refresh = getattr(page, "refresh_chunked", None)
        if not callable(refresh):
            refresh = getattr(page, "refresh", None)
        if callable(refresh):
            try:
                refresh()
            except Exception as exc:
                logger.warning(
                    "embedded history refresh failed: %s: %s",
                    type(exc).__name__,
                    exc,
                )

    @Slot(str)
    def _on_background_load_failed(self, message: str) -> None:
        task = self._background_task
        request_id = task.request_id if task is not None else -1
        self._background_loading = False
        self._background_task = None
        if task is not None:
            QTimer.singleShot(0, lambda item=task: _release_home_task_when_done(item))
        if not self._closed and request_id == self._background_request_id:
            self._show_error(f"首页读取失败：{message}")
            self.draw_issue.setText("读取失败")
            self.draw_summary.setText("数据暂不可用")
            self.countdown_service.clear()
            self.next_status.setText("等待数据")
            self._finish_manual_refresh(False, f"首页刷新失败：{message}")
        if self._source_refresh_pending and not self._closed:
            self._source_refresh_pending = False
            self._background_load_started = False
            QTimer.singleShot(0, self._start_background_load)

    def _render_draw(self, record, *, scratch_enabled=None) -> None:
        if scratch_enabled is None:
            self._sync_scratch_setting()
        else:
            self._scratch_enabled = bool(scratch_enabled)
        self._current_draw = record
        self._scratch_revealed = False
        if record is None:
            self.draw_issue.setText("—")
            self.draw_numbers.setText("—")
            self.draw_sum.setText("—")
            self.draw_summary.setText("等待数据")
            self.next_issue.setText("加载中…")
            self.next_status.setText("等待数据")
            self.countdown_service.clear()
            self.next_time.setText("预计开奖时间 —")
            self.scratch_button.setEnabled(False)
            self.scratch_button.setVisible(False)
            self.scratch_button.setText("🎴 等待开奖")
            self.next_issue_card.setText("第 — 期")
            if hasattr(self, "final_status_tokens"):
                self.final_status_tokens["当前期数"].setText("当前期数    —")
                self.final_status_tokens["最新开奖数据"].setText("最新开奖数据    —")
            if hasattr(self, "home_issue_time"):
                self.home_issue_time.setText(
                    "<span style='color:#111827; font-weight:700'>第 — 期</span>"
                    "&nbsp;&nbsp;<span style='color:#70839B'>—</span>"
                )
                self.home_expression.setText("—")
                self.home_total.setText("—")
                self._set_result_tag(self.home_size_tag, "—")
                self._set_result_tag(self.home_parity_tag, "—")
            for block in self.number_blocks:
                block.setText("—")
            return
        numbers, total = _parse_draw(str(getattr(record, "number", "")))
        issue = str(getattr(record, "issue", "—"))
        combination = str(getattr(record, "combination", ""))
        big_small, odd_even = _split_combination(combination)
        self.draw_issue.setText(issue)
        self.scratch_button.setEnabled(bool(issue and issue != "—"))
        self.scratch_button.setText("◉ 显示")
        self.next_issue_card.setText(f"第 {int(issue) + 1} 期" if issue.isdigit() else "第 — 期")
        if hasattr(self, "home_issue_time"):
            draw_time = _format_home_datetime(str(getattr(record, "draw_time", "")))
            self.home_issue_time.setText(
                f"<span style='color:#111827; font-weight:700'>第 {issue} 期</span>"
                f"&nbsp;&nbsp;<span style='color:#70839B'>{draw_time or '—'}</span>"
            )
            expression = "+".join(numbers)
            self.home_expression.setText(f"{expression}=" if expression else "—")
            self.home_total.setText(str(total if total is not None else "—"))
            self._set_result_tag(self.home_size_tag, big_small or "—")
            self._set_result_tag(self.home_parity_tag, odd_even or "—")
        if hasattr(self, "final_status_tokens"):
            self.final_status_tokens["当前期数"].setText(f"当前期数    {issue}")
            result = " + ".join(numbers) or "—"
            if total is not None:
                result += f" = {total}"
            suffix = " · ".join(value for value in (big_small, odd_even) if value)
            if suffix:
                result += f" · {suffix}"
            self.final_status_tokens["最新开奖数据"].setText(f"最新开奖数据    {result}")
        self.draw_numbers.setText(" + ".join(numbers))
        self.draw_sum.setText(str(total if total is not None else "—"))
        # Preserve the legacy value for non-visual callers; it is hidden from
        # the homepage to keep the card focused on numbers and sum.
        self.draw_summary.setText(" · ".join(value for value in (big_small, odd_even, combination) if value) or "—")
        for block, value in zip(self.number_blocks, numbers):
            block.setText(value)
        for block in self.number_blocks[len(numbers):]:
            block.setText("—")
        try:
            self.next_issue.setText(f"{int(issue) + 1}期")
        except (TypeError, ValueError):
            self.next_issue.setText("加载中…")
        self.countdown_service.set_draw(record)
        self._apply_scratch_display()

    def _scratch_mode_enabled(self) -> bool:
        return self._scratch_enabled

    def _sync_scratch_setting(self) -> None:
        getter = getattr(self.database, "get_setting", None)
        if callable(getter):
            try:
                self._scratch_enabled = str(getter("scratch_enabled", "1")) == "1"
            except Exception:
                pass

    def _apply_scratch_display(self) -> None:
        record = self._current_draw
        enabled = self._scratch_mode_enabled()
        issue = str(getattr(record, "issue", "") or "") if record is not None else ""
        numbers, total = _parse_draw(str(getattr(record, "number", "") or ""))
        has_result = bool(
            issue
            and issue != "—"
            and len(numbers) == 3
            and all(part.isdigit() for part in numbers)
            and total is not None
        )
        # The classic interaction is direct scratching on the result area;
        # it never exposes a separate "显示" button.
        self.scratch_button.setVisible(False)
        self.scratch_button.setEnabled(False)
        self.scratch_button.setText("◉ 显示")
        if hasattr(self, "scratch_overlay"):
            should_cover = bool(enabled and has_result and not self._scratch_revealed)
            self.scratch_overlay.setVisible(should_cover)
            if should_cover:
                self.scratch_overlay.setFixedWidth(
                    max(1, round(self.home_result_host.width() * 0.4))
                )
                self.scratch_overlay.reset()
                self.scratch_overlay.raise_()
                self.scratch_overlay.show()
                def align_scratch_bar() -> None:
                    if self._closed:
                        return
                    self.scratch_overlay.setFixedWidth(
                        max(1, round(self.home_result_host.width() * 0.4))
                    )
                    self.scratch_overlay.raise_()
                QTimer.singleShot(0, self, align_scratch_bar)
        if not has_result:
            return
        if enabled and not self._scratch_revealed:
            return
        combination = str(getattr(record, "combination", ""))
        big_small, odd_even = _split_combination(combination)
        expression = "+".join(numbers)
        self.home_expression.setText(f"{expression}=" if expression else "—")
        self.home_total.setText(str(total if total is not None else "—"))
        self._set_result_tag(self.home_size_tag, big_small or "—")
        self._set_result_tag(self.home_parity_tag, odd_even or "—")

    @Slot()
    def _on_scratch_revealed(self) -> None:
        self._scratch_revealed = True
        self._apply_scratch_display()

    @Slot()
    def _toggle_scratch_mode(self) -> None:
        self._scratch_enabled = not self._scratch_enabled
        self._scratch_revealed = not self._scratch_enabled
        self._apply_scratch_display()

    def _render_status(self, health: dict[str, Any], snapshot: dict[str, Any] | None = None) -> None:
        draw = str(health.get("DRAW_SOURCE_STATUS", "OFFLINE"))
        count = int(health.get("VIP100_PREDICTION_COUNT") or 0)
        vip = str(health.get("VIP100_STATUS", "OFFLINE"))
        hash_status = str(health.get("VIP100_HASH_STATUS", "—"))
        strategy = str(health.get("STRATEGY_ENGINE_STATUS", "OFFLINE"))
        freshness = str(health.get("DATA_FRESHNESS", "OFFLINE"))
        values = {
            "yu28": f"● 数据源 {display_status(draw)}",
            "vip": f"VIP100 {count}/100",
            "hash": display_status(hash_status),
            "strategy": f"● 策略引擎 {display_status(strategy)}",
            "health": f"数据健康 {display_status(freshness)}",
        }
        raw_statuses = {
            "yu28": draw,
            "vip": f"{count}/100",
            "hash": hash_status,
            "strategy": strategy,
            "health": freshness,
        }
        for key, value in values.items():
            self.status_tokens[key].setText(value)
            _style_status(self.status_tokens[key], raw_statuses[key])
        self.health_values["state"].setText(display_status(freshness))
        self.health_values["issue"].setText(str(health.get("DRAW_LATEST_ISSUE") or "—"))
        self.health_values["vip"].setText(display_status(vip))
        self.health_values["algorithms"].setText(f"{count}/100")
        data_status = "正常" if freshness in GOOD_STATES else display_status(freshness)
        if hasattr(self, "final_metrics"):
            self.final_metrics["vip"].setText("5000期")
            self.final_metrics["status"].setText(data_status)
            self.final_metrics["source"].setText("VIP100_HISTORY")
            self.final_metrics["health"].setText("已通过" if data_status == "正常" else data_status)
            self.final_metrics["mode"].setText("策略模式")
        self.vip_count_label.setText("正常运行" if data_status == "正常" else data_status)
        self.vip_hash_state_label.setText(f"状态：{hash_status}")
        self.vip_status_label.setText("正常运行" if data_status == "正常" else data_status)
        latest_issue = health.get("DRAW_LATEST_ISSUE") or "—"
        self.vip_issue_label.setText(f"最新开奖：{latest_issue}期" if latest_issue != "—" else "最新开奖：—")
        self.data_vip_label.setText(f"VIP100：{count}/100")
        self.data_updated_label.setText(f"数据缺口：{_snapshot_gap_count(snapshot)}")
        for key, value in zip(
            ("大单", "大双", "小单", "小双"),
            (health.get("VIP100_BIG_SINGLE"), health.get("VIP100_BIG_DOUBLE"), health.get("VIP100_SMALL_SINGLE"), health.get("VIP100_SMALL_DOUBLE")),
        ):
            self.vip_group_labels[key].setText("—" if value is None else str(value))
        self.status_cards["yu28"].set_value(display_status(draw))
        self.status_cards["vip"].set_value(f"{count}/100")
        self.status_cards["vip"].set_subtitle(display_status(hash_status))
        self.status_cards["strategy"].set_value(display_status(strategy))
        self.status_cards["health"].set_value(display_status(freshness))

    def _on_countdown_changed(self, text: str, expected_time: str) -> None:
        drawing = str(text).strip() == "00:00"
        self.next_status.setText(text)
        self.next_time.setText(f"预计开奖时间 {expected_time}")
        if hasattr(self, "final_status_tokens"):
            self.final_status_tokens["距离下期开奖"].setText(f"距离下期开奖    {text}")
        if hasattr(self, "home_countdown"):
            if drawing:
                self.countdown_caption.setText("正在开奖")
                self.home_countdown.setText("等待开奖结果...")
                self.home_countdown.setStyleSheet(
                    "color:#20354F;font-size:15px;font-weight:700;"
                )
                self.countdown_eta_label.setText("新期开奖后自动更新")
                self.countdown_cycle_hint.setVisible(False)
                self.home_countdown_progress.setValue(210)
            else:
                self.countdown_caption.setText("下一期开奖倒计时")
                self.home_countdown.setText(text)
                self.home_countdown.setStyleSheet("")
                self.countdown_eta_label.setText(f"预计开奖 {expected_time}")
                self.countdown_cycle_hint.setVisible(True)
                self.home_countdown_progress.setValue(self._countdown_progress_value(text))

    @staticmethod
    def _countdown_progress_value(text: str) -> int:
        """Map the real countdown text to the 0..210 visual progress range."""
        raw = str(text).strip()
        colon = re.fullmatch(r"(\d+):(\d{2})", raw)
        if colon:
            remaining = int(colon.group(1)) * 60 + int(colon.group(2))
            return max(0, min(210, 210 - remaining))
        match = re.search(r"(?:(\d+)分)?\s*(?:(\d+)秒)?", raw)
        if not match or not any(match.groups()):
            return 0
        minutes = int(match.group(1) or 0)
        seconds = int(match.group(2) or 0)
        return max(0, min(210, 210 - minutes * 60 - seconds))

    def _open_scratch_card(self) -> None:
        """Reveal the currently loaded real draw; never synthesise a result."""
        record = self._current_draw
        if record is None:
            return
        issue = str(getattr(record, "issue", "—"))
        numbers, total = _parse_draw(str(getattr(record, "number", "")))
        if issue == "—" or not numbers:
            return
        combination = str(getattr(record, "combination", "") or "—")
        dialog = QDialog(self)
        dialog.setWindowTitle("🎴 眯牌 · 真实开奖结果")
        dialog.setModal(True)
        dialog.setMinimumWidth(390)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        title = QLabel("🎴 眯牌")
        title.setStyleSheet("color:#20354F;font-size:20px;font-weight:700;")
        layout.addWidget(title)
        hint = QLabel(f"第 {issue} 期 · 真实开奖数据")
        hint.setStyleSheet("color:#70839B;font-size:12px;")
        layout.addWidget(hint)
        reveal = QLabel("刮开看结果")
        reveal.setAlignment(Qt.AlignmentFlag.AlignCenter)
        reveal.setMinimumHeight(96)
        reveal.setStyleSheet("background:#EAF3FF;color:#1F5EFF;border:1px solid #CFE3FA;border-radius:8px;font-size:22px;font-weight:700;")
        layout.addWidget(reveal)
        details = QLabel("")
        details.setAlignment(Qt.AlignmentFlag.AlignCenter)
        details.setStyleSheet("color:#20354F;font-size:15px;")
        layout.addWidget(details)
        close = QPushButton("关闭")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)

        def reveal_result() -> None:
            self._scratch_revealed = True
            self._apply_scratch_display()
            reveal.setText(" + ".join(numbers))
            details.setText(f"和值 {total if total is not None else '—'}  ·  {combination}")

        reveal_button = QPushButton("刮开看结果")
        reveal_button.clicked.connect(lambda: (reveal_result(), reveal_button.setVisible(False)))
        layout.addWidget(reveal_button, 0, Qt.AlignmentFlag.AlignCenter)
        dialog.exec()

    def _tick_countdown(self) -> None:
        """Compatibility hook for callers; the service owns the clock."""
        self.countdown_service.tick()

    def _render_summaries(
        self,
        health: dict[str, Any],
        *,
        vip_batch=None,
        vip_batches=None,
        strategy_status: dict[str, Any] | None = None,
        strategies=None,
        omission_draws=None,
        plan_stats: dict[int, _PlanStats] | None = None,
    ) -> None:
        if vip_batch is None and strategy_status is None and strategies is None:
            try:
                vip_batch = self.gateway.vip100.latest()
            except Exception:
                vip_batch = None
        if vip_batch is not None:
            self.vip_summary.value_label.setText(
                f"{vip_batch.issue}期   {vip_batch.prediction_count}/100\n"
                f"{vip_batch.algorithm_hash or '哈希值暂不可用'}"
            )
            counts = Counter(prediction.combination for prediction in vip_batch.predictions)
            for key, label in self.vip_group_labels.items():
                label.setText(str(counts.get(key, 0)))
        else:
            self.vip_summary.value_label.setText(f"{health.get('VIP100_LATEST_ISSUE') or '—'}期   {health.get('VIP100_PREDICTION_COUNT', 0)}/100")
        self._render_next_prediction_counts(vip_batch, tuple(vip_batches or ()))
        self._set_plan_data(
            vip_batch,
            tuple(vip_batches or ()),
            plan_stats=plan_stats,
        )
        self._render_strategy_summary(strategy_status, strategies)
        try:
            from ..integration.omission_analysis_v1 import analyze_draws
            omission = analyze_draws(
                omission_draws
                if omission_draws is not None
                else self.gateway.draws.recent(30),
                30,
            )
            gaps = omission.get("data_gap_count", 0)
            records = omission.get("records", [])
            hottest = max(records, key=lambda item: int(item.get("current_omission", 0)), default=None)
            text = f"最近30期 · 数据缺口 {gaps}"
            if hottest:
                text += f"\n号码 {hottest.get('number')} 当前遗漏 {hottest.get('current_omission')}"
            self.omission_summary.value_label.setText(text)
        except Exception:
            self.omission_summary.value_label.setText("正式数据待刷新 · 详见遗漏分析")

    def _clear_next_prediction_counts(self) -> None:
        self._next_prediction_batch = None
        if hasattr(self, "next_prediction_issue"):
            self.next_prediction_issue.setText("—")
        for label in getattr(self, "next_prediction_counts", {}).values():
            label.setText("—")
        if hasattr(self, "next_result_value"):
            self.next_result_value.setText("—")
        if hasattr(self, "next_result_summary"):
            self.next_result_summary.setText("正确 —  ·  错误 —")

    def _render_next_prediction_counts(self, latest_batch, batches: tuple[Any, ...]) -> None:
        labels = getattr(self, "next_prediction_counts", None)
        if not labels:
            return
        self._clear_next_prediction_counts()
        candidates = _ordered_by_issue((latest_batch, *tuple(batches or ())))
        guard = prediction_display_guard(
            getattr(self._current_draw, "issue", ""), candidates
        )
        selected = guard["selected"]
        target_issue = guard["expected_issue"]
        if target_issue is not None:
            self.next_prediction_issue.setText(f"{target_issue}期")
        if selected is None:
            for label in labels.values():
                label.setText("等待预测")
            return
        self._next_prediction_batch = selected
        prediction_rows = tuple(getattr(selected, "predictions", ()) or ())
        if len(prediction_rows) == 0:
            for label in labels.values():
                label.setText("等待预测")
            return
        if len(prediction_rows) != 100:
            for label in labels.values():
                label.setText("数据不完整")
            return
        self.next_prediction_issue.setText(f"{getattr(selected, 'issue', '—')}期")
        counts = Counter()
        for prediction in prediction_rows:
            groups = prediction_buy_groups(prediction)
            if not groups:
                combination = normalize_result(getattr(prediction, "combination", ""))
                groups = (combination,) if combination else ()
            for group in groups:
                normalized = normalize_result(group)
                if normalized in labels:
                    counts[normalized] += 1
        if sum(counts.values()) != 100:
            for label in labels.values():
                label.setText("数据不完整")
            return
        for group, label in labels.items():
            label.setText(str(counts.get(group, 0)))

    def _calculate_next_prediction_result(self) -> None:
        """Keep the legacy result hook functional without rendering it."""
        summary = getattr(self, "next_result_summary", None)
        if summary is None:
            return
        batch = getattr(self, "_next_prediction_batch", None)
        selected = self.next_result_input.text().strip() or (
            getattr(batch, "actual_result", "") if batch is not None else ""
        )
        if not selected:
            draw = self._draw_records.get(str(getattr(batch, "issue", ""))) if batch is not None else None
            selected = getattr(draw, "number", "") if draw is not None else ""
        _numbers, total = _parse_draw(str(selected or ""))
        actual = normalize_result(total if total is not None else selected)
        if hasattr(self, "next_result_value"):
            self.next_result_value.setText("—" if total is None else str(total))
        predictions = tuple(getattr(batch, "predictions", ())) if batch is not None else ()
        if actual is None or not predictions:
            summary.setText("正确 —  ·  错误 —")
            return
        correct = sum(1 for prediction in predictions if actual in prediction_buy_groups(prediction))
        wrong = max(0, len(predictions) - correct)
        summary.setText(f"正确 {correct}  ·  错误 {wrong}")

    def _set_plan_data(
        self,
        latest_batch,
        batches: tuple[Any, ...],
        *,
        plan_stats: dict[int, _PlanStats] | None = None,
    ) -> None:
        if getattr(self, "_legacy_prediction_ui_removed", False):
            self._vip_batch = latest_batch
            self._vip_batches = _ordered_by_issue(
                (latest_batch, *tuple(batches or ()))
            )
            return
        values = _ordered_by_issue((latest_batch, *tuple(batches or ())))
        latest_batch = values[0] if values else None
        self._vip_batch = latest_batch
        self._vip_batches = values
        if latest_batch is None or len(getattr(latest_batch, "predictions", ())) != 100:
            self._plan_stats = {}
            self._render_plan_cards()
            self._render_plan_detail()
            return
        # The GUI path only consumes the worker's immutable result. Missing
        # statistics are rendered as unavailable rather than recomputed here.
        self._plan_stats = dict(plan_stats or {})
        self._render_plan_cards()
        self._render_plan_detail()

    def _render_strategy_summary(
        self,
        status: dict[str, Any] | None = None,
        strategies=None,
    ) -> None:
        """Render a compact strategy snapshot without changing the read API."""
        if status is None:
            try:
                status = dict(self.gateway.strategies.status() or {})
            except Exception:
                status = {}
        else:
            status = dict(status)
        lifecycle = status.get("lifecycle_counts") or {}
        observed = sum(
            int(lifecycle.get(key, 0) or 0)
            for key in ("RESEARCH_ONLY", "CANDIDATE", "FORWARD_TEST")
        )
        if not observed:
            observed = int(status.get("candidate_strategies", 0) or 0)
        top = None
        try:
            if strategies is None:
                loader = getattr(self.gateway.strategies, "list_strategies", None)
                strategies = list(loader(200) or ()) if callable(loader) else []
            else:
                strategies = list(strategies)
            eligible = [
                candidate for candidate in strategies
                if getattr(candidate, "sample_warning", None) is None
            ]
            top = max(
                eligible,
                key=lambda candidate: (
                    _rate_number(getattr(candidate, "validation_accuracy", None)),
                    _rate_number(getattr(candidate, "recent_50_accuracy", None)),
                    int(getattr(candidate, "validation_samples", 0) or 0),
                ),
                default=None,
            )
        except Exception:
            top = None
        if top is None:
            self.strategy_values["top"].setText("暂无前列策略")
            self.strategy_values["validation"].setText("暂无验证结果")
            self.strategy_values["recent"].setText("暂无近期表现")
        else:
            name = str(getattr(top, "strategy_name", "") or getattr(top, "strategy_id", "—"))
            self.strategy_values["top"].setText(name)
            self.strategy_values["validation"].setText(_format_rate(getattr(top, "validation_accuracy", None)))
            self.strategy_values["recent"].setText(_format_rate(getattr(top, "recent_50_accuracy", None)))
        latest_run = status.get("latest_research_at") or status.get("updated_at")
        self.strategy_values["latest"].setText(_format_time(str(latest_run or "")) or "暂无记录")
        self.strategy_values["observed"].setText(str(observed))

    def _render_recent_five(self, draws) -> None:
        if not hasattr(self, "home_recent_items"):
            return
        rows = list(_ordered_by_issue(draws))[:5]
        for index, labels in enumerate(self.home_recent_items):
            if index >= len(rows):
                labels["issue"].setText("—")
                labels["total"].setText("—")
                self._set_result_tag(labels["size"], "—")
                self._set_result_tag(labels["parity"], "—")
                continue
            draw = rows[index]
            _numbers, total = _parse_draw(str(getattr(draw, "number", "")))
            big_small, odd_even = _split_combination(str(getattr(draw, "combination", "")))
            issue = str(getattr(draw, "issue", "—"))
            labels["issue"].setText(f"{issue[-3:]}期")
            labels["issue"].setToolTip(f"第 {issue} 期")
            labels["total"].setText("—" if total is None else f"{total:02d}")
            self._set_result_tag(labels["size"], big_small or "—")
            self._set_result_tag(labels["parity"], odd_even or "—")

    def _render_recent(self, records) -> None:
        rows = list(_ordered_by_issue(records))[:100]
        self.recent_table.setRowCount(len(rows))
        update_legacy_final = (
            hasattr(self, "final_experiment_table")
            and self.final_experiment_table is not None
            and self.final_experiment_table is not getattr(self, "plan_history_table", None)
        )
        if update_legacy_final:
            self.final_experiment_table.setRowCount(len(rows))
        for row, record in enumerate(rows):
            issue = str(record.get("issue", "—"))
            draw = self._draw_records.get(issue)
            numbers, total = _parse_draw(str(getattr(draw, "number", ""))) if draw else ([], None)
            combination = str(getattr(draw, "combination", "") if draw else "")
            big_small, odd_even = _split_combination(combination)
            draw_status = record.get("draw_status", "—")
            values = (
                issue,
                "   ".join(numbers) or "—",
                total if total is not None else "—",
                combination or "—",
                _format_time(record.get("data_time", "")) or record.get("data_time", "—"),
                display_status(draw_status),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if column in (3, 5):
                    status_value = draw_status if column == 5 else value
                    item.setForeground(QColor(_status_color(str(status_value))))
                self.recent_table.setItem(row, column, item)
            final_values = (
                issue,
                _format_time(record.get("data_time", "")) or record.get("data_time", "—"),
                (" + ".join(numbers) + (f" = {total}" if total is not None else "")) if numbers else "—",
                total if total is not None else "—",
                big_small or "—",
                odd_even or "—",
            )
            if update_legacy_final:
                for column, value in enumerate(final_values):
                    item = QTableWidgetItem(str(value))
                    if column in (4, 5):
                        item.setForeground(QColor("#1F5EFF"))
                    self.final_experiment_table.setItem(row, column, item)

    def _render_updated(self, latest) -> None:
        text = _format_time(getattr(latest, "draw_time", "") if latest is not None else "") or "—"
        self.updated_label.setText(f"最近更新 {text}")
        self.status_update.setText(f"更新时间 {text}")
        self.health_values["updated"].setText(text)

    def _render_empty(self) -> None:
        self._render_draw(None)
        self._render_status({})
        self._render_summaries({})
        self.recent_table.setRowCount(0)
        if hasattr(self, "final_experiment_table"):
            self.final_experiment_table.setRowCount(0)
        self.updated_label.setText("最近更新 —")
        self.status_update.setText("更新时间 —")
        self.data_updated_label.setText("数据缺口：—")

    def _show_error(self, message: str) -> None:
        self.alert.setText(message)
        self.alert.setVisible(True)

    def _clear_error(self) -> None:
        self.alert.clear()
        self.alert.setVisible(False)


def _parse_draw(value: str) -> tuple[list[str], int | None]:
    left, _, right = value.partition("=")
    numbers = [part.strip() for part in left.split("+") if part.strip()]
    try:
        total = int(right.strip()) if right.strip() else sum(int(part) for part in numbers)
    except ValueError:
        total = None
    return numbers, total


def _split_combination(combination: str) -> tuple[str, str]:
    if not combination:
        return "", ""
    return ("大" if "大" in combination else "小" if "小" in combination else "", "单" if "单" in combination else "双" if "双" in combination else "")


def _plan_display_labels(combination: str, mode: str) -> tuple[str, ...]:
    """Return complete buy/kill labels without changing the underlying plan."""
    if mode == "杀组":
        killed = normalize_result(combination)
        return (f"杀{killed}",) if killed else ()
    return normalize_buy_groups(combination)


def _snapshot_gap_count(snapshot: dict[str, Any] | None) -> int | str:
    """Summarize known integrity gaps from the already-loaded snapshot."""
    if snapshot is None:
        return "—"
    total = 0
    for check in snapshot.get("integrity", ()) or ():
        name = str(check.get("name", ""))
        if not any(token in name for token in ("缺失", "未回填")):
            continue
        match = re.search(r"(?:缺失|未回填)\s*(\d+)", str(check.get("detail", "")))
        if match:
            total += int(match.group(1))
    return total


def _vip_count(record: dict) -> str:
    value = record.get("vip100_count", record.get("vip_count", 0))
    try:
        return f"{int(value)}/100"
    except (TypeError, ValueError):
        return str(value)


def _rate_number(value: object) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return -1.0
    return number if number > 1.0 else number * 100.0


def _format_rate(value: object) -> str:
    if value is None:
        return "—"
    number = _rate_number(value)
    return "—" if number < 0 else f"{number:.1f}%"


def _vip_runtime_status(value: object) -> str:
    status = str(value or "OFFLINE").upper()
    if status in {"RUNNING", "ONLINE", "HEALTHY", "HASH_OK"}:
        return "正常运行"
    return display_status(status)


def _format_time(value: str) -> str:
    if not value:
        return ""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).strftime("%H:%M:%S")
    except ValueError:
        return str(value)


def _format_home_datetime(value: str) -> str:
    if not value:
        return ""
    text = str(value).strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).strftime("%m-%d %H:%M")
    except ValueError:
        normalized = text.replace("T", " ")
        return normalized[5:16] if len(normalized) >= 16 else normalized


def _status_color(status: str) -> str:
    if status in GOOD_STATES or status.startswith("100/"):
        return "#16834B"
    if status in WAIT_STATES:
        return "#C26A00"
    if status in {"ERROR", "OFFLINE", "HASH_MISMATCH", "MISSING_OUTCOME"}:
        return "#B43B3B"
    return "#667085"


def _style_status(label: QLabel, status: str) -> None:
    label.setStyleSheet(f"color: {_status_color(status)}; font-weight: 600;")
