from __future__ import annotations

from collections import Counter
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..integration import IntegrationGateway
from .trend_page import TrendRow, _trend_row


SAMPLE_SIZE = 400
SUM_VALUES = tuple(range(28))


class _AnalysisLoadSignals(QObject):
    finished = Signal(int, object)
    failed = Signal(int, str)


class _AnalysisLoadTask(QRunnable):
    """Read and aggregate the hot/cold dataset away from the Qt GUI thread."""

    def __init__(self, gateway: IntegrationGateway, generation: int):
        super().__init__()
        self.setAutoDelete(False)
        self.gateway = gateway
        self.generation = int(generation)
        self.signals = _AnalysisLoadSignals()

    def run(self) -> None:
        try:
            draws = self.gateway.draws.history(500000)
            all_rows = DataAnalysisPage._valid_rows(draws)
            rows = all_rows[-SAMPLE_SIZE:]
            counts = Counter(row.total for row in rows if row.total is not None)
            maximum_count = max(counts.values(), default=0)

            sum_omissions: dict[int, int | None] = {value: None for value in SUM_VALUES}
            shape_omissions: dict[str, int | None] = {shape: None for shape in SHAPE_VALUES}
            remaining_sums = set(SUM_VALUES)
            remaining_shapes = set(SHAPE_VALUES)
            for distance, row in enumerate(reversed(all_rows)):
                if row.total in remaining_sums:
                    sum_omissions[row.total] = distance
                    remaining_sums.discard(row.total)
                for shape in DataAnalysisPage._shape_hits(row) & remaining_shapes:
                    shape_omissions[shape] = distance
                    remaining_shapes.discard(shape)
                if not remaining_sums and not remaining_shapes:
                    break

            maximum_sum_omission = max(
                (value for value in sum_omissions.values() if value is not None), default=0
            )
            maximum_shape_omission = max(
                (value for value in shape_omissions.values() if value is not None), default=0
            )
            all_counts = [(value, counts.get(value, 0)) for value in SUM_VALUES]
            hot = sorted(all_counts, key=lambda item: (-item[1], item[0]))[:10]
            cold = sorted(all_counts, key=lambda item: (item[1], item[0]))[:10]
            payload = {
                "all_rows": tuple(all_rows),
                "rows": tuple(rows),
                "counts": dict(counts),
                "maximum_count": maximum_count,
                "sum_omissions": sum_omissions,
                "shape_omissions": shape_omissions,
                "maximum_sum_omission": maximum_sum_omission,
                "maximum_shape_omission": maximum_shape_omission,
                "hot": tuple(hot),
                "cold": tuple(cold),
                "latest_issue": str(all_rows[-1].issue) if all_rows else "",
            }
            self.signals.finished.emit(self.generation, payload)
        except Exception as exc:
            try:
                self.signals.failed.emit(
                    self.generation, f"{type(exc).__name__}: {exc}"
                )
            except RuntimeError:
                return
SHAPE_VALUES = (
    "小",
    "大",
    "双",
    "单",
    "小双",
    "大单",
    "大双",
    "小单",
    "极大",
    "极小",
    "对子",
    "豹子",
)


class _AnalysisCell(QFrame):
    PALETTE = ("#F0F3FA", "#DCE5FB", "#AEC2F7", "#6D93F5", "#2463FF")

    def __init__(self, key: str, parent=None):
        super().__init__(parent)
        self.setObjectName("AnalysisCell")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(70)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 8, 4, 8)
        layout.setSpacing(3)
        self.key_label = QLabel(key)
        self.key_label.setObjectName("AnalysisCellKey")
        self.value_label = QLabel("—")
        self.value_label.setObjectName("AnalysisCellValue")
        for label in (self.key_label, self.value_label):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(label)

    def set_value(self, text: str, intensity: float) -> None:
        level = min(len(self.PALETTE) - 1, max(0, round(float(intensity) * 4)))
        background = self.PALETTE[level]
        foreground = "#FFFFFF" if level >= 3 else "#14213A"
        secondary = "#EEF4FF" if level >= 3 else "#526176"
        self.value_label.setText(text)
        self.setStyleSheet(
            "QFrame#AnalysisCell {"
            f"background: {background}; border: 0; border-radius: 8px;"
            "}"
            f"QLabel#AnalysisCellKey {{color: {secondary}; background: transparent; "
            "font-size: 13px; font-weight: normal;}"
            f"QLabel#AnalysisCellValue {{color: {foreground}; background: transparent; "
            "font-size: 13px; font-weight: 650;}"
        )


class _ShapeCell(_AnalysisCell):
    def __init__(self, key: str, parent=None):
        super().__init__(key, parent)
        self.setFixedHeight(63)


class _RankRow(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("AnalysisRankRow")
        self.setFixedHeight(38)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setSpacing(8)
        self.rank_label = QLabel("—")
        self.rank_label.setObjectName("AnalysisRank")
        self.rank_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.rank_label.setFixedSize(20, 20)
        self.value_label = QLabel("—")
        self.value_label.setObjectName("AnalysisRankValue")
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.value_label.setFixedSize(30, 22)
        self.count_label = QLabel("—")
        self.count_label.setObjectName("AnalysisRankCount")
        self.count_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.rank_label)
        layout.addWidget(self.value_label)
        layout.addStretch(1)
        layout.addWidget(self.count_label)

    def set_value(self, rank: int, value: int, count: int) -> None:
        self.rank_label.setText(str(rank))
        self.value_label.setText(f"{value:02d}")
        self.count_label.setText(f"{count} 次")
        top = rank <= 3
        rank_background = "#2F6FED" if top else "#EDF1F5"
        rank_foreground = "#FFFFFF" if top else "#526176"
        self.rank_label.setStyleSheet(
            f"background: {rank_background}; color: {rank_foreground}; "
            "border: 0; border-radius: 5px; font-size: 11px; font-weight: 650;"
        )


class DataAnalysisPage(QWidget):
    """Read-only 400-period frequency, omission, and hot/cold analysis."""

    def __init__(self, gateway: IntegrationGateway | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("DataAnalysisPage")
        self.gateway = gateway or IntegrationGateway()
        self.rows: list[TrendRow] = []
        self.all_rows: list[TrendRow] = []
        self._load_task = None
        self._load_generation = 0
        self._refresh_pending = False
        self._analysis_payload: dict | None = None
        self._last_latest_issue = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.page_scroll = QScrollArea()
        self.page_scroll.setObjectName("DataAnalysisScroll")
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.page_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.content = QWidget()
        self.content.setObjectName("DataAnalysisContent")
        self.content.setMinimumHeight(1280)
        content_layout = QVBoxLayout(self.content)
        # _LazyPage applies the same outer gutter as the homepage.  Keeping a
        # second content margin here made this page visibly narrower.
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(16)
        self.page_scroll.setWidget(self.content)
        root.addWidget(self.page_scroll)

        self.heat_cells: list[_AnalysisCell] = []
        heat_panel, heat_layout = self._panel(
            "和值频次热力图",
            "统计最近 400 期中和值 0-27 的出现次数，颜色越深代表出现越频繁",
        )
        self.heatmap = QGridLayout()
        self.heatmap.setContentsMargins(0, 0, 0, 0)
        self.heatmap.setHorizontalSpacing(8)
        self.heatmap.setVerticalSpacing(8)
        for index in SUM_VALUES:
            cell = _AnalysisCell(str(index))
            self.heat_cells.append(cell)
            self.heatmap.addWidget(cell, index // 14, index % 14)
        for column in range(14):
            self.heatmap.setColumnStretch(column, 1)
        heat_layout.addLayout(self.heatmap)
        content_layout.addWidget(heat_panel)

        self.sum_omission_cells: list[_AnalysisCell] = []
        sum_panel, sum_layout = self._panel(
            "和值遗漏",
            "0-27 各和值距离上次开出的期数",
        )
        sum_grid = QGridLayout()
        sum_grid.setContentsMargins(0, 0, 0, 0)
        sum_grid.setHorizontalSpacing(8)
        sum_grid.setVerticalSpacing(8)
        for index in SUM_VALUES:
            cell = _AnalysisCell(str(index))
            self.sum_omission_cells.append(cell)
            sum_grid.addWidget(cell, index // 14, index % 14)
        for column in range(14):
            sum_grid.setColumnStretch(column, 1)
        sum_layout.addLayout(sum_grid)
        content_layout.addWidget(sum_panel)

        self.shape_omission_cells: list[_ShapeCell] = []
        shape_panel, shape_layout = self._panel(
            "形态遗漏",
            "大小单双等形态距离上次开出的期数",
        )
        shape_grid = QGridLayout()
        shape_grid.setContentsMargins(0, 0, 0, 0)
        shape_grid.setHorizontalSpacing(6)
        shape_grid.setVerticalSpacing(6)
        for index, shape in enumerate(SHAPE_VALUES):
            cell = _ShapeCell(shape)
            self.shape_omission_cells.append(cell)
            shape_grid.addWidget(cell, index // 6, index % 6)
        for column in range(6):
            shape_grid.setColumnStretch(column, 1)
        shape_layout.addLayout(shape_grid)
        content_layout.addWidget(shape_panel)

        ranking_row = QHBoxLayout()
        ranking_row.setContentsMargins(0, 0, 0, 0)
        ranking_row.setSpacing(16)
        hot_panel, hot_layout = self._panel("热号 TOP10", "仅统计最近 400 期")
        cold_panel, cold_layout = self._panel("冷号 TOP10", "仅统计最近 400 期")
        self.hot_rows = self._rank_rows(hot_layout)
        self.cold_rows = self._rank_rows(cold_layout)
        ranking_row.addWidget(hot_panel, 1)
        ranking_row.addWidget(cold_panel, 1)
        content_layout.addLayout(ranking_row)

        self.setStyleSheet(
            """
            QWidget#DataAnalysisPage, QWidget#DataAnalysisContent { background: #FFFFFF; }
            QScrollArea#DataAnalysisScroll { background: #FFFFFF; border: 0; }
            QFrame#AnalysisPanel {
                background: #FFFFFF; border: 1px solid #DCE3EC; border-radius: 8px;
            }
            QLabel#AnalysisPanelTitle {
                background: transparent; color: #101828; font-size: 16px; font-weight: 700;
            }
            QLabel#AnalysisPanelSubtitle {
                background: transparent; color: #70839B; font-size: 12px; font-weight: normal;
            }
            QFrame#AnalysisRankRow {
                background: #F5F7F9; border: 0; border-radius: 8px;
            }
            QLabel#AnalysisRankValue {
                background: #EAF2FF; color: #1F5EFF; border: 0; border-radius: 5px;
                font-size: 12px; font-weight: 650;
            }
            QLabel#AnalysisRankCount {
                background: transparent; color: #344A62; font-size: 12px; font-weight: normal;
            }
            """
        )
        self.refresh()

    def showEvent(self, event) -> None:
        """Keep the page scrollbar at the content edge after shared page styling."""
        super().showEvent(event)
        layout = self.layout()
        if layout is not None:
            layout.setContentsMargins(0, 0, 0, 0)

    @staticmethod
    def _panel(title: str, subtitle: str) -> tuple[QFrame, QVBoxLayout]:
        panel = QFrame()
        panel.setObjectName("AnalysisPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        title_label = QLabel(title)
        title_label.setObjectName("AnalysisPanelTitle")
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("AnalysisPanelSubtitle")
        layout.addWidget(title_label)
        layout.addWidget(subtitle_label)
        return panel, layout

    @staticmethod
    def _rank_rows(layout: QVBoxLayout) -> list[_RankRow]:
        layout.setSpacing(6)
        rows: list[_RankRow] = []
        for _index in range(10):
            row = _RankRow()
            rows.append(row)
            layout.addWidget(row)
        return rows

    @staticmethod
    def _valid_rows(draws) -> list[TrendRow]:
        rows: list[TrendRow] = []
        for draw in draws:
            try:
                rows.append(_trend_row(draw))
            except (TypeError, ValueError):
                continue
        return rows

    @staticmethod
    def _omission(
        rows: list[TrendRow], predicate: Callable[[TrendRow], bool]
    ) -> int | None:
        return next(
            (index for index, row in enumerate(reversed(rows)) if predicate(row)),
            None,
        )

    @staticmethod
    def _shape_hits(row: TrendRow) -> set[str]:
        hits = {row.big_small, row.odd_even, row.combination}
        if row.total is not None and row.total >= 22:
            hits.add("极大")
        if row.total is not None and row.total <= 5:
            hits.add("极小")
        unique = len({row.first, row.second, row.third})
        if unique == 1:
            hits.add("豹子")
        elif unique == 2:
            hits.add("对子")
        return hits

    @staticmethod
    def _intensity(value: int | None, maximum: int, *, inverse: bool = False) -> float:
        if value is None or maximum <= 0:
            return 0.0
        ratio = min(1.0, max(0.0, value / maximum))
        return 1.0 - ratio if inverse else ratio

    def refresh(self, force: bool = False) -> None:
        """Refresh hot/cold statistics without blocking page navigation."""
        if self._load_task is not None:
            self._refresh_pending = True
            return
        if self._analysis_payload is not None and not force:
            try:
                latest = self.gateway.draws.latest()
                latest_issue = str(
                    getattr(latest, "issue", "")
                    or (latest.get("issue", "") if isinstance(latest, dict) else "")
                )
            except Exception:
                latest_issue = ""
            if latest_issue and latest_issue == self._last_latest_issue:
                return

        self._load_generation += 1
        generation = self._load_generation
        task = _AnalysisLoadTask(self.gateway, generation)
        self._load_task = task
        if self._analysis_payload is None and self.heat_cells:
            self.heat_cells[0].set_value("加载中…", 0.0)
        task.signals.finished.connect(self._on_analysis_loaded)
        task.signals.failed.connect(self._on_analysis_failed)
        QThreadPool.globalInstance().start(task)

    @Slot(int, object)
    def _on_analysis_loaded(self, generation: int, payload: object) -> None:
        if generation != self._load_generation:
            return
        self._load_task = None
        self._analysis_payload = dict(payload) if isinstance(payload, dict) else {}
        self._last_latest_issue = str(self._analysis_payload.get("latest_issue") or "")
        self._apply_payload(self._analysis_payload)
        self._finish_pending_refresh()

    @Slot(int, str)
    def _on_analysis_failed(self, generation: int, message: str) -> None:
        if generation != self._load_generation:
            return
        self._load_task = None
        if self._analysis_payload is None and self.heat_cells:
            self.heat_cells[0].set_value("读取失败", 0.0)
            self.heat_cells[0].setToolTip(str(message))
        self._finish_pending_refresh()

    def _finish_pending_refresh(self) -> None:
        if not self._refresh_pending:
            return
        self._refresh_pending = False
        QTimer.singleShot(0, self.refresh)

    def _apply_payload(self, payload: dict) -> None:
        self.all_rows = list(payload.get("all_rows") or ())
        self.rows = list(payload.get("rows") or ())
        counts = payload.get("counts") or {}
        maximum_count = int(payload.get("maximum_count") or 0)
        for value, cell in zip(SUM_VALUES, self.heat_cells):
            count = int(counts.get(value, 0))
            cell.set_value(f"{count} 次", self._intensity(count, maximum_count))

        sum_omissions = payload.get("sum_omissions") or {}
        shape_omissions = payload.get("shape_omissions") or {}
        maximum_sum_omission = int(payload.get("maximum_sum_omission") or 0)
        for value, cell in zip(SUM_VALUES, self.sum_omission_cells):
            omission = sum_omissions.get(value)
            cell.set_value(
                "— 期" if omission is None else f"{omission} 期",
                self._intensity(omission, maximum_sum_omission, inverse=True),
            )

        maximum_shape_omission = int(payload.get("maximum_shape_omission") or 0)
        for shape, cell in zip(SHAPE_VALUES, self.shape_omission_cells):
            omission = shape_omissions.get(shape)
            cell.set_value(
                "— 期" if omission is None else f"{omission} 期",
                self._intensity(omission, maximum_shape_omission, inverse=True),
            )

        for index, (value, count) in enumerate(payload.get("hot") or ()):
            self.hot_rows[index].set_value(index + 1, value, count)
        for index, (value, count) in enumerate(payload.get("cold") or ()):
            self.cold_rows[index].set_value(index + 1, value, count)


__all__ = ["DataAnalysisPage"]
