from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QObject, QRunnable, QThreadPool, QTimer, Qt, Signal, Slot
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
from .storage import StrategyLabStorage
from .data_adapter import StrategyLabReadOnlyAdapter
from .models import StrategyCondition
from .services import StatisticsService
from .sortable import configure_sortable_table, set_sort_value
from .rules import STRATEGY_HIT_RULE_VERSION, normalize_condition_type, normalize_prediction
from .lifecycle import STATUS_LABELS, display_status
from .recommendation import recommend_condition
from .ui_tokens import (
    PAGE_MARGIN, PAGE_TOP, PAGE_BOTTOM, CARD_SPACING, TABLE_ROW_HEIGHT,
    format_participation, format_hit, format_miss, format_accuracy,
    format_win_streak, format_loss_streak,
)


_LIBRARY_LOAD_POOL = QThreadPool()
_LIBRARY_LOAD_POOL.setMaxThreadCount(1)


def _has_current_prediction(item: dict, target_issue: str) -> bool:
    """Return whether a saved condition has a usable prediction for target."""
    if not target_issue or str(item.get("last_prediction_issue") or "") != str(target_issue):
        return False
    if str(item.get("last_prediction_status") or "").upper() in {"INVALID", "UNVERIFIED"}:
        return False
    params = dict(item.get("condition_params") or {})
    kind = normalize_condition_type(params.get("condition_type"))
    # A rule's static parameter is not evidence that it produced a prediction
    # for this target.  Require the persisted target prediction itself.
    value = item.get("last_prediction")
    if value in (None, "", "[]", ()):
        return False
    if isinstance(value, str) and value[:1] in {"[", '"'}:
        import json
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            pass
    selected = value
    return bool(normalize_prediction(kind, selected))


class _LibraryLoadSignals(QObject):
    completed = Signal(object)
    failed = Signal(object)


class _LibraryLoadTask(QRunnable):
    """Read condition rows and cached metrics without blocking navigation."""

    def __init__(self, storage, data_adapter, request_id: int, period: str):
        super().__init__()
        self.storage = storage
        self.data_adapter = data_adapter
        self.request_id = int(request_id)
        self.period = str(period or "最近100期")
        self.signals = _LibraryLoadSignals()

    def run(self) -> None:
        try:
            self.storage.deduplicate_generated_conditions()
            all_stored = list(self.storage.list_generated_conditions(limit=10000) or ())
            current_prediction_issue = ""
            source = getattr(self.data_adapter, "history_source", None)
            if source is not None:
                try:
                    latest_issue = str((source.data_status() or {}).get("latest_issue") or "")
                    if latest_issue.isdigit():
                        current_prediction_issue = str(int(latest_issue) + 1).zfill(len(latest_issue))
                except (OSError, TypeError, ValueError):
                    current_prediction_issue = ""

            # This page is the live next-issue projection.  Do not load or
            # recalculate the full condition archive here; archived conditions
            # remain in SQLite and are shown again automatically when they
            # receive a prediction for a later target issue.
            stored = [
                item for item in all_stored
                if _has_current_prediction(item, current_prediction_issue)
            ]
            retired = self.storage.retired_condition_ids()
            stored = [item for item in stored if item["condition_id"] not in retired]
            eligible = [
                item for item in stored
                if normalize_condition_type((item.get("condition_params") or {}).get("condition_type"))
                and int((item.get("condition_params") or {}).get("rule_version") or 0)
                == STRATEGY_HIT_RULE_VERSION
            ]
            metrics_warning = ""
            metrics = {}
            if eligible and source is not None:
                # Persisted observations can describe a different period or an
                # older settlement rule. Calculate this small live projection
                # as one shared batch, including its current streaks, from the
                # same target-issue window used by condition details.
                conditions = [
                    StrategyCondition(str(item["condition_id"]),
                                      str(item.get("condition_name") or item["condition_id"]),
                                      dict(item.get("condition_params") or {}))
                    for item in eligible
                ]
                try:
                    metrics = StatisticsService(
                        self.data_adapter, source=source, storage=self.storage
                    ).calculate_many(conditions, source.backtest_records(), period=self.period)
                except Exception as exc:
                    metrics_warning = f"部分条件的统计暂不可用：{type(exc).__name__}: {exc}"
            elif eligible:
                metrics = StatisticsService(self.data_adapter).persisted_many(
                    self.storage, [{**item, "test_period": self.period} for item in eligible]
                )

            self.signals.completed.emit({
                "request_id": self.request_id,
                "stored": stored,
                "metrics": metrics,
                "metrics_warning": metrics_warning,
                "current_prediction_issue": current_prediction_issue,
                "period": self.period,
            })
        except Exception as exc:
            self.signals.failed.emit({
                "request_id": self.request_id,
                "message": f"{type(exc).__name__}: {exc}",
            })


class StrategyLabConditionLibraryPage(QWidget):
    """Library projection for conditions persisted by the real workflow."""

    back_requested = Signal()
    detail_requested = Signal(str)

    PERIODS = ("最近20期", "最近50期", "最近100期", "最近1000期", "全部历史")
    SORTS = ("最近保存", "最近更新", "准确率")

    def __init__(self, parent=None, storage=None, data_adapter=None, defer_initial_refresh=False):
        super().__init__(parent)
        self.setObjectName("StrategyLabConditionLibraryPage")
        self.storage = storage or StrategyLabStorage()
        self.data_adapter = data_adapter or StrategyLabReadOnlyAdapter(
            lab_storage_path=self.storage.path
        )
        self.statistics = StatisticsService(self.data_adapter)
        self._load_task = None
        self._load_request_id = 0
        self._load_pending = False
        self._stored_cache = []
        self._metrics_cache = {}
        self._current_prediction_issue = ""
        self._selected_period = "最近100期"
        self._visible_rows: list[dict] = []
        self._build_ui()
        # Apply the existing style before the page is shown.  Deferring this
        # pass caused a visible second layout on the first navigation.
        self._apply_style()
        if not defer_initial_refresh:
            self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(PAGE_MARGIN, PAGE_TOP, PAGE_MARGIN, PAGE_BOTTOM)
        root.setSpacing(CARD_SPACING)

        header_row = QHBoxLayout()
        header_row.addWidget(
            PageHeader("条件预测", "只显示当前下一期已有真实预测的条件"), 1
        )
        root.addLayout(header_row)

        root.addWidget(self._build_toolbar_card())
        root.addWidget(self._build_table_card(), 1)

    def _build_toolbar_card(self) -> QFrame:
        card = Card("条件筛选", "仅用于查看和排序，不改变条件内容")
        card.setObjectName("StrategyLabLibraryCard")
        layout = card.layout_body
        controls = QHBoxLayout()
        controls.setSpacing(10)

        self.search_input = QLineEdit()
        self.search_input.setObjectName("StrategyLabSearch")
        self.search_input.setPlaceholderText("搜索条件编号")
        self.search_input.setMinimumWidth(260)
        self.search_input.textChanged.connect(self._apply_filters)
        controls.addWidget(self.search_input)

        period_label = QLabel("回测周期")
        period_label.setObjectName("StrategyLabFieldLabel")
        controls.addWidget(period_label)
        self.period_selector = QComboBox()
        self.period_selector.setObjectName("StrategyLabControl")
        self.period_selector.addItems(self.PERIODS)
        self.period_selector.setCurrentText(self._selected_period)
        self.period_selector.setMinimumWidth(126)
        self.period_selector.currentIndexChanged.connect(self._period_changed)
        controls.addWidget(self.period_selector)

        sort_label = QLabel("排序")
        sort_label.setObjectName("StrategyLabFieldLabel")
        controls.addWidget(sort_label)
        self.sort_selector = QComboBox()
        self.sort_selector.setObjectName("StrategyLabControl")
        self.sort_selector.addItems(self.SORTS)
        self.sort_selector.setMinimumWidth(110)
        self.sort_selector.currentIndexChanged.connect(self._apply_filters)
        controls.addWidget(self.sort_selector)
        controls.addStretch()

        self.result_hint = QLabel("已保存 5 条条件")
        self.result_hint.setObjectName("StrategyLabHelper")
        controls.addWidget(self.result_hint)
        layout.addLayout(controls)
        return card

    def _build_table_card(self) -> QFrame:
        card = Card()
        card.setObjectName("StrategyLabLibraryCard")
        layout = card.layout_body
        heading = QHBoxLayout()
        title = QLabel("条件预测")
        title.setObjectName("StrategyLabLibrarySectionTitle")
        heading.addWidget(title)
        heading.addStretch()
        self.detail_button = QPushButton("查看详情")
        secondary_button(self.detail_button)
        self.detail_button.setObjectName("StrategyLabSecondary")
        self.detail_button.setEnabled(False)
        self.detail_button.clicked.connect(self._show_selected_detail)
        heading.addWidget(self.detail_button)
        # Retain a non-visual diagnostic target for background-load failures.
        self.table_notice = QLabel()
        self.table_notice.hide()
        layout.addLayout(heading)

        self.prediction_summary = QLabel("本期预测分布：暂无预测")
        self.prediction_summary.setObjectName("StrategyLabHelper")
        self.prediction_summary.setWordWrap(True)
        layout.addWidget(self.prediction_summary)

        self.condition_table = QTableWidget(0, 10)
        self.condition_table.setObjectName("StrategyLabLibraryTable")
        self.condition_table.setHorizontalHeaderLabels(
            (
                "预测期号",
                "条件编号",
                "状态",
                "当前周期准确率",
                "参与次数",
                "命中",
                "错误",
                "当前连中",
                "当前连错",
                "预测内容",
            )
        )
        self.condition_table.setColumnHidden(2, True)
        self.condition_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.condition_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.condition_table.setSelectionMode(QTableWidget.SingleSelection)
        self.condition_table.verticalHeader().setVisible(False)
        self.condition_table.setAlternatingRowColors(True)
        self.condition_table.setMinimumHeight(300)
        self.condition_table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        header = self.condition_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignCenter)
        header.setMinimumSectionSize(88)
        header.setSectionResizeMode(QHeaderView.Stretch)
        for column, width in (
            (0, 112), (1, 88), (9, 190),
        ):
            header.setSectionResizeMode(column, QHeaderView.Fixed)
            header.resizeSection(column, width)
        self.condition_sort = configure_sortable_table(
            self.condition_table,
            range(10),
            identity_column=1,
        )
        self.condition_table.itemSelectionChanged.connect(
            self._update_action_button_state
        )
        layout.addWidget(self.condition_table, 1)
        return card

    def refresh(self, *_args) -> None:
        """Schedule the storage read in a worker; navigation stays responsive."""
        if self._load_task is not None:
            self._load_pending = True
            return
        self._load_request_id += 1
        task = _LibraryLoadTask(
            self.storage,
            self.data_adapter,
            self._load_request_id,
            self._selected_period,
        )
        self._load_task = task
        self.table_notice.setText("正在后台读取条件库…")
        task.signals.completed.connect(self._load_completed)
        task.signals.failed.connect(self._load_failed)
        _LIBRARY_LOAD_POOL.start(task)

    @Slot(object)
    def _load_completed(self, payload: dict) -> None:
        if int(payload.get("request_id") or -1) != self._load_request_id:
            return
        self._load_task = None
        self._stored_cache = list(payload.get("stored") or ())
        self._metrics_cache = dict(payload.get("metrics") or {})
        self._selected_period = str(payload.get("period") or self._selected_period)
        self._current_prediction_issue = str(
            payload.get("current_prediction_issue") or ""
        )
        warning = str(payload.get("metrics_warning") or "")
        self.table_notice.setText(
            warning
            or "条件库已加载；准确率使用当前历史版本对应的回测统计"
        )
        self._apply_filters()
        if self._load_pending:
            self._load_pending = False
            QTimer.singleShot(0, self.refresh)

    @Slot(object)
    def _load_failed(self, payload: dict) -> None:
        if int(payload.get("request_id") or -1) != self._load_request_id:
            return
        self._load_task = None
        self.table_notice.setText(
            f"条件库读取失败：{payload.get('message') or '未知错误'}；保留已有列表"
        )
        if self._load_pending:
            self._load_pending = False
            QTimer.singleShot(0, self.refresh)

    @Slot()
    def _apply_filters(self, *_args) -> None:
        selected_id = self._selected_condition_id()
        stored = self._stored_cache
        stored_metrics = self._metrics_cache
        source_conditions = [
            self._stored_condition_row(
                item,
                stored_metrics.get(item["condition_id"]),
                current_prediction_issue=self._current_prediction_issue,
            )
            for item in stored
        ]
        # The prediction page is a live projection, not the condition archive.
        # Keep saved conditions and their history in SQLite, but only show a
        # row while it has a real prediction for the current next issue.  When
        # a new draw advances the target issue, old rows therefore disappear
        # until the corresponding prediction is persisted; no historical data
        # is deleted.
        available_conditions = [
            item
            for item in source_conditions
            if (
                bool(self._current_prediction_issue)
                and str(item.get("prediction_issue") or "")
                == self._current_prediction_issue
                and str(item.get("prediction") or "")
                not in {"", "—", "未触发", "待预测", "LEGACY_RULE"}
            )
        ]
        query = self.search_input.text().strip().lower()
        rows = [
            item
            for item in available_conditions
            if (
                not query
                or query in item["id"].lower()
                or query in item["display_id"].lower()
                or query in item["name"].lower()
            )
        ]
        sort_text = self.sort_selector.currentText()
        if sort_text == "准确率":
            rows.sort(key=lambda item: float(item["accuracy"].rstrip("%")) if str(item["accuracy"]).endswith("%") else -1, reverse=True)
        elif sort_text == "最近更新":
            rows.sort(key=lambda item: item.get("updated_at") or item.get("created_at") or "", reverse=True)
        else:
            rows.sort(key=lambda item: item["saved_at"], reverse=True)
        self._visible_rows = list(rows)

        # Remove cell widgets from the previous result set before resizing;
        # QTableWidget can otherwise leave embedded action widgets visible.
        # Suppress intermediate paints while replacing a large live result
        # set.  This changes no layout or data, but avoids one repaint per
        # cell when the prediction page is entered or refreshed.
        self.condition_table.setUpdatesEnabled(False)
        try:
            self.condition_sort.begin_refresh()
            self.condition_table.clearContents()
            self.condition_table.setRowCount(len(rows))
            for row, condition in enumerate(rows):
                self.condition_table.setRowHeight(row, TABLE_ROW_HEIGHT)
                values = (
                    condition["prediction_issue"] or "—",
                    condition["display_id"],
                    condition["recommendation"],
                    condition["accuracy"],
                    condition["runs"],
                    condition["hits"],
                    condition["errors"],
                    condition["current_hit_streak"],
                    condition["current_miss_streak"],
                )
                for column, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    if column == 1:
                        set_sort_value(item, str(value), identity=condition["id"])
                        item.setData(Qt.UserRole, condition["id"])
                    item.setTextAlignment(Qt.AlignCenter)
                    if column == 2:
                        item.setForeground(QBrush(QColor({
                            "跟随候选": "#16834B",
                            "反向候选": "#B35A00",
                        }.get(str(value), "#52647A"))))
                    self.condition_table.setItem(row, column, item)
                prediction = QLabel(condition["prediction"])
                prediction.setObjectName("StrategyLabLibraryPrediction")
                prediction.setAlignment(Qt.AlignCenter)
                self.condition_table.setCellWidget(row, 9, prediction)
            self.condition_sort.complete_refresh()
        finally:
            self.condition_table.setUpdatesEnabled(True)
            self.condition_table.viewport().update()
        target_row = 0 if rows else -1
        if selected_id:
            for row in range(self.condition_table.rowCount()):
                item = self.condition_table.item(row, 1)
                if item is not None and item.data(Qt.UserRole) == selected_id:
                    target_row = row
                    break
        if target_row >= 0:
            self.condition_table.selectRow(target_row)
        else:
            self.condition_table.clearSelection()
        self._update_action_button_state()
        self.result_hint.setText(f"当前下一期有预测 {len(rows)} 条条件")
        from collections import Counter
        counts = Counter(item["prediction"] for item in rows)
        labels = ("大", "小", "单", "双", "小单+大双", "小双+大单")
        self.prediction_summary.setText("本期预测分布：" + (
            " · ".join(f"{label} {counts[label]}条" for label in labels if counts[label]) or "暂无预测"))

    def _period_changed(self, *_args) -> None:
        self._selected_period = self.period_selector.currentText()
        self.table_notice.setText(f"正在读取{self._selected_period}回测统计…")
        self.refresh()

    def _selected_condition_id(self) -> str:
        row = self.condition_table.currentRow()
        item = self.condition_table.item(row, 1) if row >= 0 else None
        return str(item.data(Qt.UserRole) or "") if item is not None else ""

    def _update_action_button_state(self) -> None:
        enabled = bool(self._selected_condition_id())
        self.detail_button.setEnabled(enabled)

    def _show_selected_detail(self) -> None:
        condition_id = self._selected_condition_id()
        if condition_id:
            self.detail_requested.emit(condition_id)

    def _stored_condition_row(
        self,
        item: dict,
        metrics: dict | None = None,
        *,
        current_prediction_issue: str = "",
    ) -> dict:
        metrics = metrics or self.statistics.from_states(item["condition_id"], ())
        last_prediction_issue = str(item.get("last_prediction_issue") or "")
        prediction = self._prediction_from_params(
            item.get("condition_params") or {}, item.get("last_prediction")
        )
        if current_prediction_issue and last_prediction_issue != current_prediction_issue:
            prediction = "未触发"
        recommendation = recommend_condition(
            dict(item.get("condition_params") or {}),
            metrics.get("participation_count"),
            metrics.get("hit_count"),
        )
        return {
            "id": item["condition_id"],
            "display_id": str(item.get("display_id") or item["condition_id"]),
            "name": str(item.get("condition_name") or item["condition_id"]),
            "saved_at": item.get("updated_at") or item.get("created_at") or "—",
            "created_at": item.get("created_at") or "—",
            "updated_at": item.get("updated_at") or item.get("created_at") or "",
            "status": display_status(
                item.get("status"),
                has_observations=int(metrics.get("participation_count") or 0) > 0,
            ),
            "recommendation": recommendation.label,
            "recommendation_reason": recommendation.reason,
            "accuracy": format_accuracy(metrics.get("accuracy"), metrics.get("participation_count")),
            "runs": format_participation(metrics.get("participation_count")),
            "hits": format_hit(metrics.get("hit_count")),
            "errors": format_miss(metrics.get("miss_count")),
            "current_hit_streak": format_win_streak(
                metrics.get("current_hit_streak"), metrics.get("participation_count")
            ),
            "current_miss_streak": format_loss_streak(
                metrics.get("current_miss_streak"), metrics.get("participation_count")
            ),
            "prediction": prediction,
            "prediction_issue": last_prediction_issue,
            "favorite": bool(item.get("favorite")),
        }

    @staticmethod
    def _prediction_from_params(params: dict, persisted: object = None) -> str:
        kind = normalize_condition_type(params.get("condition_type"))
        value = persisted or params.get("prediction")
        if isinstance(value, str) and value[:1] in {"[", '"'}:
            import json
            try:
                value = json.loads(value)
            except (TypeError, ValueError):
                pass
        selected = value or params.get("selected_groups") or params.get("specified_groups")
        normalized = normalize_prediction(kind, selected)
        if normalized:
            return normalized
        if not kind or params.get("legacy_rule"):
            return "LEGACY_RULE"
        return "待预测"

    @staticmethod
    def _short_time(value: object) -> str:
        """Keep the table compact while retaining the time of day."""
        text = str(value or "—").replace("T", " ").rstrip("Z")
        parts = text.split()
        if parts and ":" in parts[-1]:
            return ":".join(parts[-1].split(":")[:2])
        return text

    def _set_favorite(self, condition_id: str, favorite: bool) -> None:
        try:
            self.storage.set_favorite(condition_id, favorite)
        except Exception as exc:
            self.result_hint.setText(f"取消收藏失败：{exc}")
            return
        if not favorite:
            self._stored_cache = [
                item
                for item in self._stored_cache
                if str(item.get("condition_id") or "") != condition_id
            ]
            self._metrics_cache.pop(condition_id, None)
            self._apply_filters()
        self.result_hint.setText(
            f"条件 {condition_id} 已{'收藏' if favorite else '取消收藏'}"
        )
        self.refresh()

    def _cancel_favorite(self, condition_id: str) -> None:
        self._set_favorite(condition_id, False)

    def cancel_pending_tasks(self) -> None:
        self._load_request_id += 1
        self._load_pending = False
        self._load_task = None

    def closeEvent(self, event) -> None:
        self.cancel_pending_tasks()
        super().closeEvent(event)

    def _apply_style(self) -> None:
        self.setStyleSheet(
            "QWidget#StrategyLabConditionLibraryPage{background:#FFFFFF;color:#172033;}"
            "QFrame#StrategyLabLibraryCard{background:#FFFFFF;border:1px solid #E3E8EF;border-radius:8px;}"
            "QLabel#PageHeaderTitle,QLabel#PageHeaderSubtitle{background:transparent;border:0;}"
            "QLabel#CardTitle,QLabel#CardSubtitle{background:transparent;border:0;}"
            "QLabel#StrategyLabLibrarySectionTitle{background:transparent;color:#172033;font-size:16px;font-weight:700;}"
            "QLabel#StrategyLabHelper{background:transparent;color:#7D8799;font-size:12px;}"
            "QLabel#StrategyLabFieldLabel{background:transparent;color:#526176;font-size:13px;font-weight:600;}"
            "QLineEdit#StrategyLabSearch{background:#FFFFFF;color:#172033;border:1px solid #CBD5E1;border-radius:6px;padding:0 10px;min-height:36px;}"
            "QLineEdit#StrategyLabSearch:focus{border:2px solid #1769C2;padding:0 9px;}"
            "QComboBox#StrategyLabControl{background:#FFFFFF;color:#172033;border:1px solid #CBD5E1;border-radius:6px;padding:0 10px;min-height:36px;}"
            "QComboBox#StrategyLabControl:hover{border-color:#1769C2;}"
            "QPushButton#StrategyLabSecondary{background:#FFFFFF;color:#526176;border:1px solid #CBD5E1;border-radius:6px;padding:0 12px;min-height:36px;}"
            "QPushButton#StrategyLabSecondary:hover{background:#F5F9FD;border-color:#1769C2;color:#1769C2;}"
            "QTableWidget#StrategyLabLibraryTable{background:#FFFFFF;color:#172033;border:1px solid #E3E8EF;border-radius:6px;gridline-color:#EEF2F6;}"
            "QTableWidget#StrategyLabLibraryTable QHeaderView::section{background:#F8FAFC;color:#526176;border:0;border-bottom:1px solid #CBD5E1;padding:8px 6px;font-size:12px;font-weight:600;}"
            "QTableWidget#StrategyLabLibraryTable::item{padding:7px 6px;border-bottom:1px solid #EEF2F6;}"
            "QTableWidget#StrategyLabLibraryTable::item:selected{background:#EEF6FF;color:#172033;}"
            "QLabel#StrategyLabLibraryPrediction{background:#E8F3FF;color:#1769C2;border:1px solid #C6E0FA;border-radius:4px;padding:4px 8px;font-size:12px;font-weight:600;}"
            "QPushButton#StrategyLabDetailButton{background:transparent;color:#1769C2;border:0;padding:4px 6px;font-weight:600;}"
            "QPushButton#StrategyLabDetailButton:hover{background:#EEF6FF;border-radius:4px;}"
        )


__all__ = ["StrategyLabConditionLibraryPage"]
