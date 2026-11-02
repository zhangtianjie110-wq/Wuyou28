from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from ..integration import IntegrationGateway
from .widgets import PageHeader, polish_table


COMBINATIONS = ("大单", "大双", "小单", "小双")


class _FixedSummaryTable(QTableWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.history_table: QTableWidget | None = None

    def set_history_table(self, table: QTableWidget) -> None:
        self.history_table = table

    def wheelEvent(self, event) -> None:
        # The summary is a fixed viewport. Wheel input is handed to the
        # history table so scrolling remains useful without moving the header.
        if self.history_table is not None:
            delta = event.angleDelta().y() or event.pixelDelta().y()
            bar = self.history_table.verticalScrollBar()
            bar.setValue(bar.value() - delta)
        event.accept()

    def keyPressEvent(self, event) -> None:
        event.ignore()


@dataclass(frozen=True)
class TrendRow:
    issue: str
    raw: str = ""
    first: str = ""
    second: str = ""
    third: str = ""
    total: int | None = None
    big_small: str = ""
    odd_even: str = ""
    combination: str = ""
    data_gap: bool = False


class _TrendLabelDelegate(QStyledItemDelegate):
    """Paint category hits as compact red/blue rounded labels."""

    RED = QColor("#F23B3B")
    BLUE = QColor("#1F5EFF")

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        text = index.data(Qt.ItemDataRole.DisplayRole)
        if text in {"大", "双", "大双", "大单", "小", "单", "小双", "小单"}:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            color = self.RED if text in {"大", "双", "大双", "大单"} else self.BLUE
            pill_width = 50 if len(str(text)) > 1 else 38
            rect = option.rect.adjusted(0, 7, 0, -7)
            rect.setWidth(min(pill_width, option.rect.width() - 10))
            rect.moveLeft(option.rect.center().x() - rect.width() // 2)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(rect, 4, 4)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
            painter.restore()
            return
        super().paint(painter, option, index)


def _trend_row(draw: Any) -> TrendRow:
    if isinstance(draw, dict):
        raw = str(draw.get("number", "") or "")
        issue = str(draw.get("issue", draw.get("nbr", "")) or "")
    else:
        raw = str(getattr(draw, "number", "") or "")
        issue = str(getattr(draw, "issue", "") or "")
    parts = raw.split("=", 1)
    operands = parts[0].split("+") if parts else []
    total = int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else None
    first, second, third = (operands + ["", "", ""])[:3]
    if total is None or not 0 <= total <= 27:
        raise ValueError(f"invalid YU28 draw: {raw!r}")
    size = "大" if total >= 14 else "小"
    parity = "双" if total % 2 == 0 else "单"
    return TrendRow(
        issue=issue,
        raw=raw,
        first=first,
        second=second,
        third=third,
        total=total,
        big_small=size,
        odd_even=parity,
        combination=size + parity,
    )


def build_trend_rows(draws: Iterable[Any], limit: int) -> tuple[TrendRow, ...]:
    """Normalize recent draws and insert explicit rows for issue gaps."""
    normalized = sorted((_trend_row(draw) for draw in draws), key=lambda row: int(row.issue))
    if not normalized:
        return ()
    rows: list[TrendRow] = []
    for index, row in enumerate(normalized):
        if index:
            previous = int(normalized[index - 1].issue)
            current = int(row.issue)
            for missing in range(previous + 1, current):
                rows.append(TrendRow(issue=str(missing), data_gap=True))
        rows.append(row)
    # Limit applies to real draws; gap rows are retained between them.
    real_rows = [row for row in rows if not row.data_gap]
    if len(real_rows) > limit:
        keep = {row.issue for row in real_rows[-limit:]}
        first_issue = int(real_rows[-limit].issue)
        rows = [row for row in rows if int(row.issue) >= first_issue and (row.data_gap or row.issue in keep)]
    return tuple(rows)


class TrendPage(QWidget):
    # The trend page uses the default history window.  Period selection is
    # intentionally not exposed in this view.
    DEFAULT_RANGE = 50

    def __init__(self, gateway: IntegrationGateway | None = None, parent=None):
        super().__init__(parent)
        self.gateway = gateway or IntegrationGateway()
        self.rows: tuple[TrendRow, ...] = ()
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 20)
        root.setSpacing(2)

        self.page_header = PageHeader("开奖走势", "历史开奖走势")
        self.status_label = self.page_header.status_label
        root.addWidget(self.page_header)
        self.page_header.setVisible(False)

        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        self.latest_issue_label = self._metric_card(status_row, "最新期号")
        self.latest_draw_label = self._metric_card(status_row, "最新号码")
        self.trend_state_label = self._metric_card(status_row, "当前走势状态")
        for index in range(status_row.count()):
            widget = status_row.itemAt(index).widget()
            if widget:
                widget.setVisible(False)
        root.addLayout(status_row)

        self.summary_table = _FixedSummaryTable()
        self.summary_table.setColumnCount(10)
        self.summary_table.setRowCount(2)
        self.summary_table.setObjectName("TrendSummaryTable")
        self.summary_table.setHorizontalHeaderLabels(("期号", "开奖", "大", "小", "单", "双", "大双", "大单", "小双", "小单"))
        self._configure_table(self.summary_table, header_height=34, row_height=34)
        self.summary_table.setItemDelegate(_TrendLabelDelegate(self.summary_table))
        self.summary_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.summary_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.summary_table.setFixedHeight(108)
        root.addWidget(self.summary_table)

        self.draw_table = QTableWidget(0, 10)
        self.draw_table.setObjectName("DrawHistoryTable")
        self.draw_table.setHorizontalHeaderLabels(("期号", "开奖", "大", "小", "单", "双", "大双", "大单", "小双", "小单"))
        self._configure_table(self.draw_table, header_height=36, row_height=40)
        self.draw_table.setItemDelegate(_TrendLabelDelegate(self.draw_table))
        self.draw_table.horizontalHeader().setVisible(False)
        self.draw_table.setMinimumHeight(220)
        self.draw_table.setMaximumHeight(16777215)
        self.draw_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.draw_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.summary_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        root.addWidget(self.draw_table, 1)
        self.summary_table.set_history_table(self.draw_table)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(8)
        self.big_count_label = self._metric_card(stats_row, "大小 · 大", height=72)
        self.small_count_label = self._metric_card(stats_row, "大小 · 小", height=72)
        self.odd_count_label = self._metric_card(stats_row, "单双 · 单", height=72)
        self.even_count_label = self._metric_card(stats_row, "单双 · 双", height=72)
        for index in range(stats_row.count()):
            widget = stats_row.itemAt(index).widget()
            if widget:
                widget.setVisible(False)
        root.addLayout(stats_row)

        self.trend_table = QTableWidget(0, 29)
        self.trend_table.setHorizontalHeaderLabels(("期号",) + tuple(str(value) for value in range(28)))
        self.trend_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.trend_table.setAlternatingRowColors(True)
        self.trend_table.verticalHeader().setVisible(False)
        self.trend_table.verticalHeader().setDefaultSectionSize(40)
        self.trend_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.trend_table.setMinimumHeight(170)
        # Keep the legacy table populated for compatibility, but remove the
        # former secondary distribution card from the visible page.
        self.trend_table.setVisible(False)

        # Retain the legacy category table for callers that still inspect it;
        # the dense history table above is the only visible category view.
        self.category_table = QTableWidget(0, 6)
        self.category_table.setHorizontalHeaderLabels(("期号", "大", "小", "单", "双", "四组合"))
        self.category_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.category_table.setAlternatingRowColors(True)
        self.category_table.setVisible(False)
        self.refresh()
        QTimer.singleShot(0, self, self._fit_summary_table)

    @staticmethod
    def _configure_table(table: QTableWidget, *, header_height: int, row_height: int) -> None:
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(False)
        table.setSortingEnabled(False)
        table.setShowGrid(True)
        table.setGridStyle(Qt.PenStyle.SolidLine)
        table.setWordWrap(False)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(row_height)
        table.horizontalHeader().setFixedHeight(header_height)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        polish_table(table, 500)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # The page receives its resize before the stacked-content layout has
        # assigned the table's final viewport width. Recalculate once after
        # layout negotiation so the table always fills the available area.
        QTimer.singleShot(0, self, self._resize_trend_columns)

    def _resize_trend_columns(self) -> None:
        if not hasattr(self, "draw_table") or not hasattr(self, "summary_table"):
            return
        width = max(300, self.draw_table.viewport().width())
        issue = int(width * 0.15)
        draw = int(width * 0.10)
        category = max(32, (width - issue - draw) // 8)
        for table in (self.summary_table, self.draw_table):
            table.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
            for column, size in enumerate((issue, draw) + (category,) * 8):
                table.setColumnWidth(column, size)

    def _fit_summary_table(self) -> None:
        header_height = self.summary_table.horizontalHeader().height()
        row_height = self.summary_table.verticalHeader().defaultSectionSize()
        frame = self.summary_table.frameWidth()
        self.summary_table.setFixedHeight(header_height + row_height * 2 + frame * 2 + 2)

    @staticmethod
    def _metric_card(layout: QHBoxLayout, title: str, height: int = 110) -> QLabel:
        card = QFrame()
        card.setObjectName("TrendMetricCard")
        card.setFixedHeight(height)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 8, 12, 8)
        card_layout.setSpacing(2)
        title_label = QLabel(title)
        title_label.setObjectName("TrendMetricTitle")
        title_label.setStyleSheet("font-size: 14px;")
        value_label = QLabel("0")
        value_label.setObjectName("TrendMetricValue")
        value_label.setStyleSheet("font-size: 20px;")
        card_layout.addWidget(title_label)
        card_layout.addWidget(value_label)
        layout.addWidget(card, 1)
        return value_label

    def refresh(self) -> None:
        limit = self.DEFAULT_RANGE
        try:
            draws = self.gateway.draws.recent(limit)
            self.rows = build_trend_rows(draws, limit)
        except Exception as exc:
            self.rows = ()
            self.page_header.set_status(f"ERROR · {exc}")
            self._render()
            return
        gaps = sum(1 for row in self.rows if row.data_gap)
        self.page_header.set_status(f"{'DATA_GAP' if gaps else 'COMPLETE'} · {gaps} 个缺口")
        latest = next((row for row in reversed(self.rows) if not row.data_gap), None)
        self.latest_issue_label.setText(latest.issue if latest else "—")
        self.latest_draw_label.setText(latest.raw if latest else "—")
        self.trend_state_label.setText("有数据缺口" if gaps else ("数据完整" if latest else "暂无数据"))
        self._render()

    def _render(self) -> None:
        self.draw_table.setRowCount(len(self.rows))
        self.trend_table.setRowCount(len(self.rows))
        self.category_table.setRowCount(len(self.rows))
        display_rows = tuple(reversed(self.rows))
        self._render_sequences_and_counts()
        self._render_summary()
        self.draw_table.setRowCount(len(display_rows))
        for index, row in enumerate(display_rows):
            self._render_draw_history_row(index, row)
        for index, row in enumerate(self.rows):
            if row.data_gap:
                category_values = (f"DATA_GAP · {row.issue}", "", "", "", "", "")
            else:
                category_values = (row.issue, row.big_small if row.big_small == "大" else "", row.big_small if row.big_small == "小" else "", row.odd_even if row.odd_even == "单" else "", row.odd_even if row.odd_even == "双" else "", row.combination)
            for column, value in enumerate(category_values):
                item = QTableWidgetItem(str(value))
                if row.data_gap:
                    item.setForeground(QColor("#B43B3B"))
                self.category_table.setItem(index, column, item)
            for column in range(29):
                value = f"DATA_GAP" if row.data_gap and column == 0 else (row.issue if column == 0 else "")
                if not row.data_gap and column == row.total + 1:
                    value = "●"
                item = QTableWidgetItem(value)
                if row.data_gap:
                    item.setForeground(QColor("#B43B3B"))
                self.trend_table.setItem(index, column, item)

    def _render_draw_history_row(self, index: int, row: TrendRow) -> None:
        if row.data_gap:
            values = (f"数据缺口 · {row.issue}", "", "", "", "", "", "", "", "", "")
        else:
            values = (
                row.issue,
                f"{row.total:02d}",
                "大" if row.big_small == "大" else "",
                "小" if row.big_small == "小" else "",
                "单" if row.odd_even == "单" else "",
                "双" if row.odd_even == "双" else "",
                "大双" if row.combination == "大双" else "",
                "大单" if row.combination == "大单" else "",
                "小双" if row.combination == "小双" else "",
                "小单" if row.combination == "小单" else "",
            )
        for column, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            item.setTextAlignment(Qt.AlignCenter)
            if row.data_gap:
                item.setForeground(QColor("#B43B3B"))
            elif column in (2, 5, 6, 7):
                item.setForeground(QColor("#F23B3B"))
            elif column in (3, 4, 8, 9):
                item.setForeground(QColor("#1F5EFF"))
            if column == 1 and not row.data_gap:
                item.setForeground(QColor("#172033"))
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            self.draw_table.setItem(index, column, item)

    def _render_summary(self) -> None:
        valid_rows = tuple(row for row in self.rows if not row.data_gap)
        categories = ("大", "小", "单", "双", "大双", "大单", "小双", "小单")
        latest_first = tuple(reversed(valid_rows))
        values = {
            category: sum(category in (row.big_small, row.odd_even, row.combination) for row in valid_rows)
            for category in categories
        }
        intervals = {
            category: next(
                (index for index, row in enumerate(latest_first) if category in (row.big_small, row.odd_even, row.combination)),
                "—",
            )
            for category in categories
        }
        for row_index, label in enumerate(("当前次数", "当前间隔")):
            self.summary_table.setSpan(row_index, 0, 1, 2)
            item = QTableWidgetItem(label)
            item.setTextAlignment(Qt.AlignCenter)
            self.summary_table.setItem(row_index, 0, item)
        for column, category in enumerate(categories, start=2):
            for row_index, value in enumerate((values[category], intervals[category])):
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignCenter)
                item.setForeground(QColor("#F23B3B" if category in ("大", "双", "大双", "大单") else "#1F5EFF"))
                self.summary_table.setItem(row_index, column, item)

    def _render_sequences_and_counts(self) -> None:
        valid_rows = tuple(row for row in self.rows if not row.data_gap)
        self.big_count_label.setText(str(sum(row.big_small == "大" for row in valid_rows)))
        self.small_count_label.setText(str(sum(row.big_small == "小" for row in valid_rows)))
        self.odd_count_label.setText(str(sum(row.odd_even == "单" for row in valid_rows)))
        self.even_count_label.setText(str(sum(row.odd_even == "双" for row in valid_rows)))

    def visible_draw_count(self) -> int:
        return sum(1 for row in self.rows if not row.data_gap)

    def data_gap_count(self) -> int:
        return sum(1 for row in self.rows if row.data_gap)
