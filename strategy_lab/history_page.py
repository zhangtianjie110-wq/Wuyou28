from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.ui.widgets import PageHeader, polish_table
from app.stats import issue_sort_key
from .rules import evaluate_prediction, normalize_condition_type, normalize_prediction

from .storage import StrategyLabStorage
from .v2 import ExperimentAuditStore, ExperimentReportService, V2ExperimentRunner
from .v2.snapshot import SnapshotBuilder
from .vip100_history import Vip100HistoryDataSource
from .table_cells import centered_cell, table_action_button


ACCENT_BLUE = "#1F5EFF"
ACCENT_RED = "#F23B3B"
ACCENT_GREEN = "#16B447"


class _ExperimentStatusCard(QFrame):
    clicked = Signal()

    def __init__(self, title: str, tone: str, parent=None):
        super().__init__(parent)
        self._text = f"{title}\n—"
        self.setObjectName("ExperimentStatusCard")
        self.setProperty("tone", tone)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(96)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 14, 18, 14)
        layout.setSpacing(16)
        accent = QFrame()
        accent.setObjectName("ExperimentStatusAccent")
        accent.setProperty("tone", tone)
        accent.setFixedSize(5, 62)
        layout.addWidget(accent)

        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(2)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("ExperimentStatusTitle")
        self.value_label = QLabel("—")
        self.value_label.setObjectName("ExperimentStatusValue")
        text_layout.addWidget(self.title_label)
        text_layout.addWidget(self.value_label)
        layout.addLayout(text_layout, 1)

    def setText(self, text: str) -> None:
        self._text = str(text)
        title, _, value = self._text.partition("\n")
        self.title_label.setText(title)
        self.value_label.setText(value or "—")

    def text(self) -> str:
        return self._text

    def setChecked(self, checked: bool) -> None:
        self.setProperty("selected", bool(checked))
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class ExperimentHistoryPage(QWidget):
    """Read-only history over the existing strategy-lab persistence."""

    HEADERS = (
        "RUN ID",
        "实验类型",
        "创建时间",
        "状态",
        "数据范围",
        "可用样本",
        "搜索数量",
        "候选策略数",
        "筛选后策略数",
        "训练命中率",
        "验证命中率",
        "测试命中率",
        "操作",
    )

    def __init__(
        self,
        parent=None,
        *,
        storage: StrategyLabStorage | None = None,
        audit_store: ExperimentAuditStore | None = None,
        history_source: Vip100HistoryDataSource | None = None,
        draw_source=None,
    ):
        super().__init__(parent)
        self.storage = storage or StrategyLabStorage()
        self.audit_store = audit_store or ExperimentAuditStore(self.storage.path)
        self.report_service = ExperimentReportService(audit_store=self.audit_store)
        self.history_source = history_source or Vip100HistoryDataSource()
        self.draw_source = draw_source
        self.records: list[dict[str, Any]] = []
        self.filtered_records: list[dict[str, Any]] = []
        self._current_record_id = ""
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 20, 28, 24)
        root.setSpacing(12)
        self.header = PageHeader("实验历史", "查看历史实验、运行状态、策略数量与复现结果。")
        root.addWidget(self.header)

        stats = QHBoxLayout()
        stats.setSpacing(14)
        self.status_buttons: dict[str, _ExperimentStatusCard] = {}
        for key, title, tone in (
            ("ALL", "全部", "blue"),
            ("RUNNING", "运行中", "blue"),
            ("COMPLETED", "已完成", "green"),
            ("FAILED", "失败", "red"),
            ("NEW", "待处理", "orange"),
        ):
            card = _ExperimentStatusCard(title, tone)
            card.clicked.connect(lambda value=key: self._select_status(value))
            self.status_buttons[key] = card
            stats.addWidget(card, 1)
        self.status_buttons["ALL"].setChecked(True)
        root.addLayout(stats)

        filters = QHBoxLayout()
        filters.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索 RUN ID 或实验关键词…")
        self.status_filter = QComboBox()
        for label, value in (
            ("状态  全部", "ALL"),
            ("状态  运行中", "RUNNING"),
            ("状态  已完成", "COMPLETED"),
            ("状态  失败", "FAILED"),
            ("状态  待处理", "NEW"),
        ):
            self.status_filter.addItem(label, value)
        self.type_filter = QComboBox()
        self.type_filter.addItem("实验类型  全部", "ALL")
        self.type_filter.addItem("实验类型  基础回测 v1", "v1")
        self.type_filter.addItem("实验类型  可复现实验 v2", "v2")
        self.type_filter.addItem("实验类型  稳定性实验 v2.1", "v21")
        self.time_filter = QComboBox()
        self.time_filter.addItem("时间  全部", 0)
        self.time_filter.addItem("时间  今天", 1)
        self.time_filter.addItem("时间  最近7天", 7)
        self.time_filter.addItem("时间  最近30天", 30)
        refresh_button = QPushButton("刷新")
        refresh_button.setObjectName("PrimaryAction")
        filters.addWidget(self.search, 2)
        filters.addWidget(self.status_filter)
        filters.addWidget(self.type_filter)
        filters.addWidget(self.time_filter)
        filters.addWidget(refresh_button)
        root.addLayout(filters)

        self.notice = QLabel("")
        self.notice.setObjectName("Muted")
        self.notice.setVisible(False)
        root.addWidget(self.notice)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setObjectName("ExperimentHistoryTable")
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.table.setAlternatingRowColors(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        widths = (210, 112, 176, 76, 110, 74, 74, 86, 94, 90, 90, 90, 210)
        for column, width in enumerate(widths):
            self.table.setColumnWidth(column, width)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        polish_table(self.table, 238)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        for column, width in enumerate(widths):
            header.setSectionResizeMode(column, QHeaderView.Fixed)
            header.resizeSection(column, width)
        header.resizeSection(12, 180)
        root.addWidget(self.table)

        self.detail_panel = QFrame()
        self.detail_panel.setObjectName("ExperimentDetailPanel")
        detail_layout = QVBoxLayout(self.detail_panel)
        detail_layout.setContentsMargins(14, 10, 14, 12)
        detail_layout.setSpacing(8)
        detail_top = QHBoxLayout()
        detail_top.setSpacing(14)
        self.detail_title = QLabel("当前选择：—")
        self.detail_title.setObjectName("ExperimentDetailTitle")
        detail_top.addWidget(self.detail_title, 1)
        self.detail_accuracy = QLabel("历史准确率 —")
        self.detail_hits = QLabel("正确 —期")
        self.detail_misses = QLabel("错误 —期")
        self.detail_streak = QLabel("当前连续 —")
        for label in (
            self.detail_accuracy,
            self.detail_hits,
            self.detail_misses,
            self.detail_streak,
        ):
            label.setObjectName("ExperimentDetailMetric")
            detail_top.addWidget(label)
        detail_layout.addLayout(detail_top)

        recent_title = QLabel("最近20期开奖历史")
        recent_title.setObjectName("ExperimentDetailSubtitle")
        detail_layout.addWidget(recent_title)
        self.detail_table = QTableWidget(0, 4)
        self.detail_table.setObjectName("ExperimentPeriodTable")
        self.detail_table.setHorizontalHeaderLabels(("期号", "预测", "实际开奖", "结果"))
        self.detail_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.detail_table.setSelectionMode(QTableWidget.NoSelection)
        self.detail_table.setAlternatingRowColors(False)
        self.detail_table.setWordWrap(False)
        self.detail_table.verticalHeader().setVisible(False)
        self.detail_table.verticalHeader().setDefaultSectionSize(32)
        detail_header = self.detail_table.horizontalHeader()
        detail_header.setSectionResizeMode(QHeaderView.Stretch)
        detail_header.setSectionResizeMode(0, QHeaderView.Fixed)
        detail_header.resizeSection(0, 150)
        self.detail_table.setFixedHeight(236)
        self.detail_table.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.detail_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        detail_layout.addWidget(self.detail_table)
        root.addWidget(self.detail_panel)

        self.search.textChanged.connect(self._apply_filters)
        self.status_filter.currentIndexChanged.connect(self._apply_filters)
        self.type_filter.currentIndexChanged.connect(self._apply_filters)
        self.time_filter.currentIndexChanged.connect(self._apply_filters)
        refresh_button.clicked.connect(self.refresh)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.setStyleSheet(
            "QLabel#PageHeaderTitle,QLabel#PageHeaderSubtitle{background:#FFFFFF;}"
            "QFrame#ExperimentStatusCard{background:#FFFFFF;border:1px solid #DEE6F0;"
            "border-radius:7px;}"
            "QFrame#ExperimentStatusCard:hover{border-color:#C6D5E8;}"
            "QFrame#ExperimentStatusAccent{border:0;border-radius:2px;background:#8CB8FF;}"
            "QFrame#ExperimentStatusAccent[tone='green']{background:#8CE6AE;}"
            "QFrame#ExperimentStatusAccent[tone='orange']{background:#FFD187;}"
            "QFrame#ExperimentStatusAccent[tone='red']{background:#FFA4B0;}"
            "QLabel#ExperimentStatusTitle{background:transparent;color:#526176;font-size:13px;}"
            "QLabel#ExperimentStatusValue{background:transparent;color:#0B1933;"
            "font-size:22px;font-weight:700;}"
            "QLabel#ExperimentStatusTag{border-radius:3px;padding:2px 7px;font-weight:400;}"
            "QPushButton#ExperimentRowAction{background:transparent;color:#1F5EFF;border:0;"
            "padding:2px 4px;min-height:24px;font-weight:400;}"
            "QTableWidget#ExperimentHistoryTable::item:selected{background:#EEF4FF;color:#263B59;"
            "border-top:1px solid #1F5EFF;border-bottom:1px solid #1F5EFF;}"
            "QFrame#ExperimentDetailPanel{background:#FFFFFF;border:1px solid #E2E8F0;"
            "border-radius:4px;}"
            "QLabel#ExperimentDetailTitle{background:#FFFFFF;color:#172B4D;font-size:13px;font-weight:600;}"
            "QLabel#ExperimentDetailSubtitle{background:#FFFFFF;color:#263B59;font-size:12px;font-weight:600;}"
            "QLabel#ExperimentDetailMetric{background:#FFFFFF;color:#526176;font-size:12px;font-weight:400;}"
            "QTableWidget#ExperimentPeriodTable{background:#FFFFFF;border:1px solid #E2E8F0;"
            "gridline-color:#E8EDF3;}"
            "QTableWidget#ExperimentPeriodTable::item{background:#FFFFFF;color:#263B59;}"
            "QLabel#ExperimentResultTag{border-radius:3px;padding:2px 6px;font-weight:400;}"
        )

    @staticmethod
    def _json(value: Any, fallback: Any = None) -> Any:
        if isinstance(value, (dict, list)):
            return value
        try:
            return json.loads(value or "")
        except (TypeError, ValueError):
            return fallback

    @staticmethod
    def _status(value: object) -> str:
        status = str(value or "NEW").upper()
        return {
            "PASS": "COMPLETED",
            "SUCCESS": "COMPLETED",
            "FAIL": "FAILED",
            "ERROR": "FAILED",
            "FROZEN": "FROZEN",
        }.get(status, status)

    @staticmethod
    def _rate(value: Any) -> str:
        return "—" if not isinstance(value, (int, float)) else f"{float(value):.1f}%"

    @staticmethod
    def _format_time(value: object) -> str:
        text = str(value or "").strip().replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(text).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            return text.replace("T", " ")[:19] or "—"

    @staticmethod
    def _format_period_time(value: object) -> str:
        text = str(value or "").strip().replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(text).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            clean = text.replace("T", " ")
            return clean[:19] if clean else "—"

    @staticmethod
    def _number(value: Any) -> int | None:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (int, float)):
            return int(value)
        return None

    @staticmethod
    def _prediction_values(value: Any) -> list[str]:
        if isinstance(value, (list, tuple, set)):
            return [str(item).strip() for item in value if str(item).strip()]
        text = str(value or "").strip()
        if not text or text in {"N/A", "—", "None"}:
            return []
        for separator in ("，", ",", "/", "|"):
            text = text.replace(separator, "、")
        return [item.strip() for item in text.split("、") if item.strip()]

    @staticmethod
    def _persisted_metrics(overall: dict[str, Any]) -> dict[str, Any]:
        hits = overall.get("hits", overall.get("hit_count"))
        valid = overall.get("valid_samples", overall.get("trigger_count"))
        misses = overall.get("misses")
        if not isinstance(misses, (int, float)) and isinstance(valid, (int, float)) and isinstance(hits, (int, float)):
            misses = max(0, int(valid) - int(hits))
        return {
            "hit_rate": overall.get("hit_rate"),
            "hits": hits,
            "misses": misses,
            "current_state": overall.get("current_state"),
            "current_streak": overall.get("current_streak"),
        }

    def _detail_payload(self, row: dict[str, Any]) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
        if row["source"] == "audit":
            report = self.report_service.load(row["run_id"])
            return str(report.get("run_id") or row["run_id"]), self._persisted_metrics(report.get("overall") or {}), list(report.get("period_results") or [])

        detail = self.storage.get_experiment_detail(row["run_id"]) or {}
        candidate = detail.get("candidate") or {}
        overall = candidate.get("overall_result") or {}
        name = str(candidate.get("condition_name") or row["run_id"])
        return name, self._persisted_metrics(overall), list(overall.get("details") or [])

    def _history_by_issue(self) -> dict[str, dict[str, Any]]:
        history = {
            str(item.get("issue_no") or ""): dict(item)
            for item in self.history_source.backtest_records()
            if str(item.get("issue_no") or "")
        }
        if self.draw_source is None:
            return history
        try:
            draws = self.draw_source.recent(50000)
        except Exception:
            return history
        for draw in draws:
            issue = str(getattr(draw, "issue", "") or "")
            if not issue:
                continue
            history[issue] = {
                "issue_no": issue,
                "created_at": str(getattr(draw, "draw_time", "") or ""),
                "actual_result": str(getattr(draw, "number", "") or ""),
                "actual_combo": str(getattr(draw, "combination", "") or ""),
                "official_draw": True,
            }
        return history

    def _normalize_period_rows(
        self,
        period_rows: list[dict[str, Any]],
        history: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        by_issue: dict[str, dict[str, Any]] = {}
        for source in period_rows:
            issue = str(source.get("issue") or source.get("issue_no") or "").strip()
            if not issue or issue == "N/A":
                continue
            draw = history.get(issue, {})
            official = bool(draw.get("official_draw"))
            actual_combo = (
                draw.get("actual_combo")
                if official
                else source.get("actual_combo", source.get("actual_result"))
            )
            if actual_combo in (None, "", "N/A"):
                actual_combo = draw.get("actual_combo")
            prediction = source.get("prediction", source.get("selected"))
            source_params = source.get("params") if isinstance(source.get("params"), dict) else {}
            condition_type = normalize_condition_type(
                source.get("condition_type") or source_params.get("condition_type")
            )
            display_prediction = normalize_prediction(condition_type, prediction) if condition_type else None
            hit = source.get("hit")
            if official and actual_combo not in (None, "", "N/A") and prediction:
                hit = evaluate_prediction(
                    condition_type,
                    display_prediction,
                    actual_combo,
                )
            by_issue[issue] = {
                "issue": issue,
                "time": (
                    draw.get("created_at")
                    if official
                    else source.get("time") or source.get("draw_time") or source.get("created_at") or draw.get("created_at")
                ),
                "draw": (
                    draw.get("actual_result")
                    if official
                    else source.get("draw") or source.get("number") or draw.get("actual_result")
                ),
                "actual_combo": actual_combo,
                "prediction": display_prediction or "LEGACY_RULE",
                "hit": hit,
            }
        return sorted(by_issue.values(), key=lambda item: issue_sort_key(item["issue"]), reverse=True)

    @staticmethod
    def _metrics_from_periods(rows: list[dict[str, Any]], fallback: dict[str, Any]) -> dict[str, Any]:
        settled = [row for row in reversed(rows) if isinstance(row.get("hit"), bool)]
        if not settled:
            return fallback
        hits = sum(1 for row in settled if row["hit"])
        state = bool(settled[-1]["hit"])
        streak = 0
        for item in reversed(settled):
            if bool(item["hit"]) != state:
                break
            streak += 1
        return {
            "hit_rate": round(hits / len(settled) * 100, 1),
            "hits": hits,
            "misses": len(settled) - hits,
            "current_state": "HIT" if state else "MISS",
            "current_streak": streak,
        }

    @staticmethod
    def _metric_average(rows: list[dict[str, Any]], field: str) -> float | None:
        values: list[float] = []
        for row in rows:
            payload = ExperimentHistoryPage._json(row.get(field), {}) or {}
            rate = payload.get("hit_rate")
            if isinstance(rate, (int, float)):
                values.append(float(rate))
        return sum(values) / len(values) if values else None

    def _audit_records(self) -> list[dict[str, Any]]:
        output = []
        for run in self.audit_store.list_runs(limit=500):
            config = self._json(run.get("config_json"), {}) or {}
            metadata = config.get("run_metadata") or {}
            snapshot = self.audit_store.get_snapshot(str(run.get("snapshot_id") or "")) or {}
            validation = self.audit_store.list_validation(str(run["run_id"]))
            is_v21 = bool(config.get("validation"))
            output.append({
                "run_id": run["run_id"],
                "experiment_type": "稳定性实验 v2.1" if is_v21 else "可复现实验 v2",
                "type_key": "v21" if is_v21 else "v2",
                "created_at": run.get("started_at") or "",
                "status": self._status(run.get("status")),
                "data_range": metadata.get("data_range") or snapshot.get("data_range") or "全部",
                "sample_count": snapshot.get("sample_count") or "—",
                "search_count": config.get("max_candidates") or "—",
                "candidate_count": run.get("candidate_count") or 0,
                "selected_count": run.get("success_count") or 0,
                "train_hit_rate": self._metric_average(validation, "train_result"),
                "validation_hit_rate": self._metric_average(validation, "validation_result"),
                "test_hit_rate": self._metric_average(validation, "test_result"),
                "source": "audit",
                "raw": run,
            })
        return output

    def _legacy_records(self) -> list[dict[str, Any]]:
        return [
            {
                "run_id": row["experiment_id"],
                "experiment_type": "基础回测 v1",
                "type_key": "v1",
                "created_at": row.get("created_at") or "",
                "status": "COMPLETED",
                "data_range": "时序训练/验证",
                "sample_count": "—",
                "search_count": row.get("candidate_count") or 0,
                "candidate_count": row.get("candidate_count") or 0,
                "selected_count": row.get("selected_count") or 0,
                "train_hit_rate": row.get("train_hit_rate"),
                "validation_hit_rate": row.get("validation_hit_rate"),
                "test_hit_rate": None,
                "source": "legacy",
                "raw": row,
            }
            for row in self.storage.list_experiments(limit=500)
        ]

    def refresh(self) -> None:
        self.records = sorted(
            self._audit_records() + self._legacy_records(),
            key=lambda row: str(row.get("created_at") or ""),
            reverse=True,
        )
        counts = {key: 0 for key in ("RUNNING", "COMPLETED", "FAILED", "NEW")}
        for row in self.records:
            status = str(row["status"])
            if status in counts:
                counts[status] += 1
        titles = {"ALL": "全部", "RUNNING": "运行中", "COMPLETED": "已完成", "FAILED": "失败", "NEW": "待处理"}
        for key, button in self.status_buttons.items():
            value = len(self.records) if key == "ALL" else counts[key]
            button.setText(f"{titles[key]}\n{value:,}")
        self.header.set_status(f"总 RUN 数 {len(self.records):,}")
        self._apply_filters()

    def _select_status(self, status: str) -> None:
        index = self.status_filter.findData(status)
        if index >= 0:
            self.status_filter.setCurrentIndex(index)

    def _apply_filters(self, *_args) -> None:
        query = self.search.text().strip().lower()
        status = str(self.status_filter.currentData())
        type_key = str(self.type_filter.currentData())
        days = int(self.time_filter.currentData() or 0)
        cutoff = datetime.now().astimezone() - timedelta(days=days) if days else None
        rows = []
        for row in self.records:
            haystack = f"{row['run_id']} {row['experiment_type']} {row['data_range']}".lower()
            if query and query not in haystack:
                continue
            if status != "ALL" and row["status"] != status:
                continue
            if type_key != "ALL" and row["type_key"] != type_key:
                continue
            if cutoff is not None:
                try:
                    created = datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00"))
                    if created.tzinfo is None:
                        created = created.astimezone()
                    if created < cutoff:
                        continue
                except ValueError:
                    continue
            rows.append(row)
        self.filtered_records = rows
        for key, card in self.status_buttons.items():
            card.setChecked(key == status)
        self._render()

    def _render(self) -> None:
        previous_id = self._current_record_id
        self.table.blockSignals(True)
        self.table.clearContents()
        self.table.clearSpans()
        self.table.setRowCount(max(1, len(self.filtered_records)))
        if not self.filtered_records:
            self.table.setSpan(0, 0, 1, self.table.columnCount())
            text = "暂无实验历史，完成一次实验后将在这里显示。" if not self.records else "当前筛选条件下暂无记录。"
            item = QTableWidgetItem(text)
            item.setTextAlignment(Qt.AlignCenter)
            item.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(0, 0, item)
            self.table.blockSignals(False)
            self._current_record_id = ""
            self._clear_detail("暂无可查看的实验记录")
            return
        for index, row in enumerate(self.filtered_records):
            values = (
                row["run_id"],
                row["experiment_type"],
                self._format_time(row["created_at"]),
                row["status"],
                row["data_range"],
                row["sample_count"],
                row["search_count"],
                row["candidate_count"],
                row["selected_count"],
                self._rate(row["train_hit_rate"]),
                self._rate(row["validation_hit_rate"]),
                self._rate(row["test_hit_rate"]),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignCenter)
                item.setData(Qt.UserRole, row["run_id"])
                self.table.setItem(index, column, item)
            self.table.setCellWidget(index, 3, self._status_cell(str(row["status"])))
            self.table.setCellWidget(index, 12, self._action_cell(index, row))
        self.table.blockSignals(False)
        selected_index = next(
            (index for index, row in enumerate(self.filtered_records) if row["run_id"] == previous_id),
            0,
        )
        self.table.selectRow(selected_index)

    def _status_cell(self, status: str) -> QLabel:
        text = {"RUNNING": "运行中", "COMPLETED": "已完成", "FAILED": "失败", "NEW": "待处理", "FROZEN": "已冻结"}.get(status, status)
        label = QLabel(text)
        label.setObjectName("ExperimentStatusTag")
        label.setAlignment(Qt.AlignCenter)
        colors = {
            "RUNNING": ("#EAF1FF", ACCENT_BLUE),
            "COMPLETED": ("#EAF8F1", ACCENT_GREEN),
            "FAILED": ("#FFF0F0", ACCENT_RED),
            "NEW": ("#FFF7ED", "#EA580C"),
            "FROZEN": ("#EEF1F6", "#526176"),
        }
        background, foreground = colors.get(status, ("#F3F5F7", "#526176"))
        label.setStyleSheet(f"background:{background};color:{foreground};")
        return label

    def _action_cell(self, index: int, row: dict[str, Any]) -> QWidget:
        actions = (
            ("详情", self._show_details, True),
            ("复现", self._reproduce, row["source"] == "audit"),
            ("导出", self._export, row["source"] == "audit"),
            ("对比", self._compare, row["source"] == "audit"),
        )
        buttons = []
        for text, callback, enabled in actions:
            button = table_action_button(
                text, object_name="ExperimentRowAction", color="#1F5EFF"
            )
            button.setEnabled(enabled)
            button.clicked.connect(
                lambda _checked=False, row_index=index, action=callback: (
                    self.table.selectRow(row_index), action()
                )
            )
            buttons.append(button)
        return centered_cell(buttons, margins=(1, 0, 1, 0), spacing=0)

    def _selected(self) -> list[dict[str, Any]]:
        indexes = sorted({index.row() for index in self.table.selectedIndexes()})
        return [self.filtered_records[index] for index in indexes if index < len(self.filtered_records)]

    def _selection_changed(self) -> None:
        row_index = self.table.currentRow()
        if not 0 <= row_index < len(self.filtered_records):
            selected = self._selected()
            if not selected:
                return
            row = selected[0]
        else:
            row = self.filtered_records[row_index]
        self._current_record_id = str(row["run_id"])
        self._refresh_detail(row)

    def _clear_detail(self, message: str = "暂无逐期历史数据") -> None:
        self.detail_title.setText("当前选择：—")
        self.detail_accuracy.setText("历史准确率 —")
        self.detail_hits.setText("正确 —期")
        self.detail_misses.setText("错误 —期")
        self.detail_streak.setText("当前连续 —")
        self._render_period_rows([], message)

    def _refresh_detail(self, row: dict[str, Any]) -> None:
        self.notice.setVisible(False)
        try:
            name, fallback_metrics, persisted_rows = self._detail_payload(row)
            history = self._history_by_issue() if persisted_rows else {}
            period_rows = self._normalize_period_rows(persisted_rows, history)
            metrics = self._metrics_from_periods(period_rows, fallback_metrics)
        except Exception as exc:
            self.notice.setText(f"实验详情读取失败：{exc}")
            self.notice.setVisible(True)
            self._clear_detail("实验详情读取失败")
            return

        title = name if name == row["run_id"] else f"{name}  ·  {row['run_id']}"
        self.detail_title.setText(f"当前选择：{title}")
        rate = metrics.get("hit_rate")
        self.detail_accuracy.setText(
            f"历史准确率 {float(rate):.1f}%" if isinstance(rate, (int, float)) else "历史准确率 —"
        )
        hits = self._number(metrics.get("hits"))
        misses = self._number(metrics.get("misses"))
        self.detail_hits.setText(f"正确 {hits}期" if hits is not None else "正确 —期")
        self.detail_misses.setText(f"错误 {misses}期" if misses is not None else "错误 —期")
        state = str(metrics.get("current_state") or "").upper()
        streak = self._number(metrics.get("current_streak"))
        if state == "HIT" and streak is not None:
            self.detail_streak.setText(f"当前连中 {streak}期")
        elif state == "MISS" and streak is not None:
            self.detail_streak.setText(f"当前连错 {streak}期")
        else:
            self.detail_streak.setText("当前连续 —")
        self._render_period_rows(period_rows[:20])

    def _render_period_rows(self, rows: list[dict[str, Any]], empty_text: str = "暂无逐期历史数据") -> None:
        self.detail_table.clearContents()
        self.detail_table.clearSpans()
        self.detail_table.setRowCount(max(1, len(rows)))
        if not rows:
            self.detail_table.setSpan(0, 0, 1, self.detail_table.columnCount())
            item = QTableWidgetItem(empty_text)
            item.setTextAlignment(Qt.AlignCenter)
            item.setFlags(Qt.ItemIsEnabled)
            self.detail_table.setItem(0, 0, item)
            return
        for row_index, row in enumerate(rows):
            issue = QTableWidgetItem(str(row["issue"]))
            issue.setTextAlignment(Qt.AlignCenter)
            issue.setFlags(Qt.ItemIsEnabled)
            self.detail_table.setItem(row_index, 0, issue)
            self.detail_table.setCellWidget(row_index, 1, self._tag_cell(row.get("prediction")))
            self.detail_table.setCellWidget(row_index, 2, self._tag_cell(row.get("actual_combo")))
            self.detail_table.setCellWidget(row_index, 3, self._result_cell(row.get("hit")))

    @staticmethod
    def _tag_cell(value: Any) -> QWidget:
        host = QWidget()
        layout = QHBoxLayout(host)
        layout.setContentsMargins(3, 2, 3, 2)
        layout.setSpacing(3)
        tokens: list[str] = []
        for item in ExperimentHistoryPage._prediction_values(value):
            tokens.extend(list(item) if len(item) == 2 and all(char in "大小单双" for char in item) else [item])
        if not tokens:
            tokens = ["—"]
        layout.addStretch()
        for token in tokens:
            label = QLabel(token)
            label.setObjectName("ExperimentResultTag")
            label.setAlignment(Qt.AlignCenter)
            if token in {"大", "双"}:
                label.setStyleSheet(f"background:#FFF0F0;color:{ACCENT_RED};")
            elif token in {"小", "单"}:
                label.setStyleSheet(f"background:#EAF1FF;color:{ACCENT_BLUE};")
            else:
                label.setStyleSheet("background:#F3F5F7;color:#526176;")
            layout.addWidget(label)
        layout.addStretch()
        return host

    @staticmethod
    def _result_cell(value: Any) -> QWidget:
        host = QWidget()
        layout = QHBoxLayout(host)
        layout.setContentsMargins(6, 3, 6, 3)
        label = QLabel("对" if value is True else "错" if value is False else "待开奖")
        label.setObjectName("ExperimentResultTag")
        label.setAlignment(Qt.AlignCenter)
        if value is True:
            label.setStyleSheet(f"background:{ACCENT_GREEN};color:#FFFFFF;")
        elif value is False:
            label.setStyleSheet(f"background:{ACCENT_RED};color:#FFFFFF;")
        else:
            label.setStyleSheet("background:#F3F5F7;color:#6B7280;")
        layout.addStretch()
        layout.addWidget(label)
        layout.addStretch()
        return host

    def _show_details(self) -> None:
        selected = self._selected()
        if not selected:
            return
        row_index = self.filtered_records.index(selected[0])
        if self.table.currentRow() != row_index:
            self.table.selectRow(row_index)

    def _reproduce(self) -> None:
        selected = self._selected()
        if not selected or selected[0]["source"] != "audit":
            return
        try:
            result = V2ExperimentRunner(
                storage=self.storage,
                audit_store=self.audit_store,
                snapshot_builder=SnapshotBuilder(),
                data_source=self.history_source,
            ).reproduce(selected[0]["run_id"], self.history_source.backtest_records())
        except Exception as exc:
            self.notice.setText(f"复现失败：{exc}")
        else:
            self.notice.setText(f"复现验证{'通过' if result['reproducible'] else '失败'}：{selected[0]['run_id']}")
        self.notice.setVisible(True)
        self.refresh()

    def _export(self) -> None:
        selected = self._selected()
        if not selected or selected[0]["source"] != "audit":
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出实验", f"strategy_lab_{selected[0]['run_id']}.xlsx", "Excel (*.xlsx)"
        )
        if not path:
            return
        target = self.report_service.export_xlsx(selected[0]["run_id"], Path(path))
        self.notice.setText(f"已导出：{target}")
        self.notice.setVisible(True)

    def _compare(self) -> None:
        selected = [row for row in self._selected() if row["source"] == "audit"]
        if len(selected) < 2:
            self.notice.setText("请按住 Ctrl 选择至少两个可复现实验进行对比")
            self.notice.setVisible(True)
            return
        try:
            rows = self.report_service.compare([row["run_id"] for row in selected[:5]])
        except Exception as exc:
            self.notice.setText(f"实验对比失败：{exc}")
        else:
            self.notice.setText(f"已对比 {len(rows)} 个实验")
        self.notice.setVisible(True)


__all__ = ["ExperimentHistoryPage"]
