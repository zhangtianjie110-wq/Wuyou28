from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from app.ui.widgets import Card, PageHeader, StatCard, secondary_button
from strategy_lab.data_adapter import StrategyLabReadOnlyAdapter
from strategy_lab.services import StatisticsService
from strategy_lab.ui_tokens import (
    format_participation, format_hit, format_miss, format_accuracy,
    format_win_streak, format_loss_streak,
)


class StrategyLabStatisticsResultPage(QWidget):
    """UI-only summary page for a completed backtest."""

    back_requested = Signal()
    detail_requested = Signal(str)
    workflow_requested = Signal(str)

    def __init__(self, parent=None, data_adapter=None, defer_initial_refresh=False):
        super().__init__(parent)
        self.setObjectName("StrategyLabStatisticsResultPage")
        self.data_adapter = data_adapter or StrategyLabReadOnlyAdapter()
        self.statistics = StatisticsService(self.data_adapter)
        self.stat_cards: dict[str, StatCard] = {}
        self._backtest_result = None
        self._persisted_result = None
        self._unavailable_message = ""
        self._detail_condition_id = "C-002"
        self._build_ui()
        self._apply_style()
        if not defer_initial_refresh:
            self.refresh_data()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 12, 28, 16)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.addWidget(PageHeader("统计结果", "查看已完成回测的汇总表现"), 1)
        root.addLayout(header)
        root.addWidget(self._build_summary_card())
        root.addWidget(self._build_actions_card())
        root.addStretch(1)

    def _build_steps(self) -> QFrame:
        card = Card("研究流程", "当前步骤：统计结果")
        card.setObjectName("StrategyLabStatisticsCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = QHBoxLayout()
        card.layout_body.addLayout(row)
        row.setSpacing(8)
        workflow = (
            ("自动生成条件", "generator"),
            ("回测中心", "backtest"),
            ("统计结果", "statistics"),
            ("条件详情", "detail"),
            ("保存条件", "detail"),
            ("条件预测", "library"),
        )
        for index, (title, target) in enumerate(workflow):
            step = QPushButton(f"{index + 1:02d}  {title}")
            step.setObjectName("StrategyLabWorkflowStep")
            if index == 2:
                step.setProperty("active", "true")
            step.setCursor(Qt.PointingHandCursor)
            step.clicked.connect(
                lambda _checked=False, destination=target: self.workflow_requested.emit(destination)
            )
            row.addWidget(step, 1)
            if index < 5:
                arrow = QLabel("→")
                arrow.setObjectName("StrategyLabWorkflowArrow")
                arrow.setAlignment(Qt.AlignCenter)
                row.addWidget(arrow)
        return card

    def _build_summary_card(self) -> QFrame:
        card = Card("回测汇总", "等待真实回测结果")
        card.setObjectName("StrategyLabStatisticsCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.summary_card = card
        row = QHBoxLayout()
        card.layout_body.addLayout(row)
        for key, title, value in (("runs", "参与次数", "0"), ("hits", "命中次数", "0"), ("errors", "错误次数", "0"), ("accuracy", "准确率", "—"), ("win", "最大连中", "—"), ("loss", "最大连错", "—")):
            stat = StatCard(title, value, compact=True)
            stat.setObjectName("StrategyLabStatisticsStat")
            stat.setFixedHeight(66)
            stat_layout = stat.layout()
            stat_layout.setContentsMargins(10, 4, 10, 4)
            stat_layout.setSpacing(2)
            row.addWidget(stat, 1)
            self.stat_cards[key] = stat
        return card

    def set_result(self, result) -> None:
        """Display a completed in-memory BacktestRun."""
        self._backtest_result = result
        self._persisted_result = None
        self._unavailable_message = ""
        if result is not None and result.experiment.candidates:
            self._detail_condition_id = result.experiment.candidates[0].condition.condition_id
        self.refresh_data()

    def set_persisted_result(self, detail: dict, gui_run: dict | None = None) -> None:
        """Display the selected saved experiment instead of unrelated live summary data."""
        self._backtest_result = None
        self._unavailable_message = ""
        self._persisted_result = {
            "detail": dict(detail or {}),
            "run": dict(gui_run or {}),
        }
        candidate = self._persisted_result["detail"].get("candidate") or {}
        self._detail_condition_id = str(
            candidate.get("condition_id") or candidate.get("condition_name") or "C-002"
        )
        self.refresh_data()

    def set_unavailable_result(self, message: str) -> None:
        """Show an explicit unavailable state without borrowing unrelated statistics."""
        self._backtest_result = None
        self._persisted_result = None
        self._unavailable_message = str(message or "该历史记录没有可用的回测结果。")
        self.refresh_data()

    def _open_current_detail(self) -> None:
        self.detail_requested.emit(self._detail_condition_id or "C-002")

    def refresh_data(self) -> None:
        subtitle = self.summary_card.layout_body.itemAt(1).widget()
        if self._unavailable_message:
            if subtitle is not None:
                subtitle.setText("历史回测 · 结果不可用 · 未使用其他实验数据代替")
            for stat in self.stat_cards.values():
                stat.set_value("—")
            self.action_hint.setText(self._unavailable_message)
            self.detail_button.setEnabled(False)
            return
        self.detail_button.setEnabled(True)
        has_specific_result = False
        if self._persisted_result is not None:
            detail = self._persisted_result["detail"]
            run = self._persisted_result["run"]
            candidate = detail.get("candidate") or {}
            overall = candidate.get("overall_result") or {}
            participation = int(overall.get("valid_samples") or 0)
            hits = int(overall.get("hit_count") or 0)
            metrics = {
                "participation_count": participation,
                "hit_count": hits,
                "miss_count": max(0, participation - hits),
                "accuracy": overall.get("hit_rate"),
                "max_hit_streak": int(overall.get("max_consecutive_hits") or 0),
                "max_miss_streak": int(overall.get("max_consecutive_misses") or 0),
            }
            experiment = detail.get("experiment") or {}
            summary = run.get("result_summary") or {}
            period = str(summary.get("period") or "—")
            condition_id = str(candidate.get("condition_id") or self._detail_condition_id)
            condition_name = str(candidate.get("condition_name") or condition_id)
            details = overall.get("details") or []
            selected = details[-1].get("prediction") if details else "待预测"
            sample_count = summary.get("sample_count") or overall.get("total_samples") or participation
            if subtitle is not None:
                subtitle.setText(
                    f"历史回测 · {period} · 实验 {experiment.get('experiment_id') or '—'} · "
                    f"样本 {sample_count} · 独立实验库"
                )
            self.action_hint.setText(
                f"历史回测 · 条件 {condition_id}（{condition_name}）· 周期 {period} · 下一期预测 {selected or '待预测'}"
            )
            has_specific_result = True
        elif self._backtest_result is not None and self._backtest_result.experiment.candidates:
            candidate = self._backtest_result.experiment.candidates[0]
            metrics = self.statistics.from_evaluation(candidate.overall)
            if subtitle is not None:
                subtitle.setText(
                    f"真实回测 · {self._backtest_result.period} · 条件 {candidate.condition.condition_id} · "
                    f"样本 {self._backtest_result.sample_count} · 独立实验库"
                )
            selected = candidate.overall.details[-1].get("prediction") if candidate.overall.details else "待预测"
            self.action_hint.setText(
                f"条件 {candidate.condition.condition_id} · 周期 {self._backtest_result.period} · 下一期预测 {selected or '待预测'}"
            )
            self._detail_condition_id = candidate.condition.condition_id
            has_specific_result = True
        else:
            metrics = self.statistics.for_period(100)
        runs = metrics.get("participation_count", metrics.get("runs", 0))
        metrics = {
            "runs": format_participation(runs),
            "hits": format_hit(metrics.get("hits", metrics.get("hit_count", 0))),
            "errors": format_miss(metrics.get("errors", metrics.get("miss_count", 0))),
            "accuracy": format_accuracy(metrics.get("accuracy"), runs),
            "win": format_win_streak(metrics.get("win", metrics.get("max_hit_streak", 0)), runs),
            "loss": format_loss_streak(metrics.get("loss", metrics.get("max_miss_streak", 0)), runs),
        }
        for key, stat in self.stat_cards.items():
            stat.set_value(metrics.get(key, "—" if key in {"accuracy", "win", "loss"} else "0"))
        if has_specific_result:
            return
        snapshot = self.data_adapter.load()
        if subtitle is not None:
            if snapshot.get("available"):
                subtitle.setText(
                    f"真实历史读取 · 最近100期 · 最新期号 {snapshot['latest_issue']} · 只读"
                )
            else:
                subtitle.setText("数据不完整 · 未写入任何数据")
        condition = next(
            (item for item in snapshot.get("conditions", []) if item.get("id") == "C-002"),
            None,
        )
        if condition is None:
            self.action_hint.setText("数据不完整，未写入任何数据")
        else:
            self._detail_condition_id = str(condition["id"])
            self.action_hint.setText(
                f"真实历史条件 {condition['id']} · 最新期号 {condition['latest_issue']} · 记录预测 {condition['prediction']}"
            )

    def _build_actions_card(self) -> QFrame:
        card = Card("下一步", "从统计结果进入条件详情，确认后可保存到条件库")
        card.setObjectName("StrategyLabStatisticsCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = QHBoxLayout()
        card.layout_body.addLayout(row)
        self.action_hint = QLabel("真实历史汇总，可查看条件详情")
        self.action_hint.setObjectName("StrategyLabActionHint")
        row.addWidget(self.action_hint)
        row.addStretch()
        self.detail_button = QPushButton("查看条件详情")
        self.detail_button.setObjectName("StrategyLabPrimary")
        self.detail_button.setMinimumWidth(124)
        self.detail_button.clicked.connect(self._open_current_detail)
        row.addWidget(self.detail_button)
        return card

    def _apply_style(self) -> None:
        self.setStyleSheet(
            "QWidget#StrategyLabStatisticsResultPage{background:#FFFFFF;color:#172033;}"
            "QFrame#StrategyLabStatisticsCard{background:#FFFFFF;border:1px solid #E3E8EF;border-radius:8px;}"
            "QPushButton#StrategyLabWorkflowStep{background:#FFFFFF;color:#526176;border:1px solid #E3E8EF;border-radius:5px;padding:8px 10px;font-size:12px;}"
            "QPushButton#StrategyLabWorkflowStep:hover{background:#F5F9FD;color:#1769C2;border-color:#B8D8F7;}"
            "QPushButton#StrategyLabWorkflowStep[active='true']{background:#E8F3FF;color:#1769C2;border-color:#B8D8F7;font-weight:600;}"
            "QLabel#StrategyLabWorkflowArrow{color:#9AA7B8;font-size:15px;}"
            "QLabel#PageHeaderTitle,QLabel#PageHeaderSubtitle{background:transparent;border:0;}"
            "QLabel#CardTitle,QLabel#CardSubtitle{background:transparent;border:0;}"
            "QLabel#StrategyLabActionHint{background:transparent;border:0;}"
            "QFrame#StrategyLabStatisticsStat{background:#F1F5F9;border:1px solid #DCE5EE;border-radius:6px;}"
            "QFrame#StrategyLabStatisticsStat QLabel#CardTitle,QFrame#StrategyLabStatisticsStat QLabel#CardSubtitle,QFrame#StrategyLabStatisticsStat QLabel#StatNumber,QFrame#StrategyLabStatisticsStat QLabel#StatusValue{background:#F1F5F9;}"
            "QPushButton#StrategyLabPrimary{background:#1769C2;color:#FFFFFF;border:1px solid #1769C2;border-radius:6px;padding:0 15px;min-height:36px;font-weight:600;}"
            "QPushButton#StrategyLabSecondary{background:#FFFFFF;color:#526176;border:1px solid #CBD5E1;border-radius:6px;padding:0 12px;min-height:36px;}"
            "QPushButton#StrategyLabSecondary:hover{background:#F5F9FD;border-color:#1769C2;color:#1769C2;}"
        )


__all__ = ["StrategyLabStatisticsResultPage"]
