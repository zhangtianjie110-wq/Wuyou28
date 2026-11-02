from __future__ import annotations

from threading import Event

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from app.ui.widgets import Card, PageHeader, secondary_button
from .backtest_adapter import BacktestRun, StrategyLabBacktestAdapter
from .models import StrategyCondition
from .ui_tokens import (
    PAGE_MARGIN, PAGE_TOP, PAGE_BOTTOM, CARD_SPACING,
    format_participation, format_hit, format_miss, format_accuracy,
    format_win_streak, format_loss_streak,
)
from .services import StatisticsService


class _BacktestWorker(QObject):
    progress = Signal(int, int, str)
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, adapter, conditions, period, cancel):
        super().__init__()
        self.adapter, self.conditions, self.period, self.cancel = adapter, conditions, period, cancel

    @Slot()
    def run(self):
        try:
            result = self.adapter.run(
                self.conditions, period=self.period,
                progress=lambda done, total, current: self.progress.emit(done, total, current),
                should_cancel=self.cancel.is_set,
            )
            if self.cancel.is_set():
                self.failed.emit("任务已停止")
            else:
                self.completed.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc) or "回测失败")


class StrategyLabBacktestCenterPage(QWidget):
    """Run the existing StrategyLabEngine in a worker thread."""

    back_requested = Signal()
    result_requested = Signal()
    run_saved = Signal()
    workflow_requested = Signal(str)

    def __init__(self, parent=None, adapter=None):
        super().__init__(parent)
        self.setObjectName("StrategyLabBacktestCenterPage")
        self.adapter = adapter or StrategyLabBacktestAdapter()
        self._conditions: list[StrategyCondition] = []
        self._condition_display_ids: dict[str, str] = {}
        self._period = "最近100期"
        self._cancel = Event()
        self._thread = None
        self._worker = None
        self.run_result: BacktestRun | None = None
        self._build_ui()
        self._apply_style()

    def configure(self, conditions=None, period="最近100期", display_ids=None):
        self._conditions = list(conditions or ())
        self._condition_display_ids = dict(display_ids or {})
        self._period = period
        self.condition_value.setText(str(len(self._conditions)))
        self.period_value.setText(period)
        self.completed_value.setText(f"0 / {len(self._conditions)}")

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(PAGE_MARGIN, PAGE_TOP, PAGE_MARGIN, PAGE_BOTTOM)
        root.setSpacing(CARD_SPACING)
        header = QHBoxLayout()
        header.addWidget(PageHeader("回测统计", "选择条件并执行回测，结果在当前页面直接显示"), 1)
        root.addLayout(header)
        root.addWidget(self._build_task_card())
        root.addWidget(self._build_result_card())
        root.addStretch(1)

    def _build_result_card(self):
        card = Card("统计结果", "回测完成后在当前页面显示")
        card.setObjectName("StrategyLabBacktestCard")
        self.summary_panel = card
        self.summary_labels = {}
        row = QHBoxLayout()
        for key, title in (("runs", "参与次数"), ("hits", "命中次数"),
                           ("errors", "错误次数"), ("accuracy", "准确率"),
                           ("win", "最大连中"), ("loss", "最大连错"),
                           ("prediction", "下一期预测")):
            box = QFrame()
            body = QVBoxLayout(box)
            body.setContentsMargins(8, 4, 8, 4)
            caption = QLabel(title)
            caption.setObjectName("StrategyLabMetricLabel")
            value = QLabel("0" if key in {"runs", "hits", "errors"} else "—")
            value.setObjectName("StrategyLabMetricValue")
            body.addWidget(caption)
            body.addWidget(value)
            row.addWidget(box, 1)
            self.summary_labels[key] = value
        card.layout_body.addLayout(row)
        card.setVisible(False)
        return card

    def _build_steps(self):
        card = Card("研究流程", "当前步骤：回测中心")
        card.setObjectName("StrategyLabBacktestCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = QHBoxLayout()
        card.layout_body.addLayout(row)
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
            if index == 1:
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

    def _build_task_card(self):
        card = Card("回测任务", "只读读取 VIP100 历史，实验结果写入独立实验库")
        card.setObjectName("StrategyLabBacktestCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = card.layout_body
        header = QHBoxLayout()
        header.addWidget(QLabel("当前状态"))
        self.status_value = QLabel("等待")
        self.status_value.setObjectName("StrategyLabStatusBadge")
        header.addWidget(self.status_value)
        header.addStretch()
        self.start_button = QPushButton("开始回测")
        self.start_button.setObjectName("StrategyLabPrimary")
        self.start_button.setMinimumWidth(108)
        self.start_button.clicked.connect(self._start_backtest)
        header.addWidget(self.start_button)
        self.stop_button = QPushButton("停止")
        secondary_button(self.stop_button)
        self.stop_button.setObjectName("StrategyLabSecondary")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self._stop_backtest)
        header.addWidget(self.stop_button)
        layout.addLayout(header)
        metrics = QHBoxLayout()
        self.condition_value = self._metric(metrics, "测试条件数量", "0")
        self.period_value = self._metric(metrics, "测试周期", self._period)
        self.completed_value = self._metric(metrics, "已完成 / 总数量", "0 / 0")
        self.current_value = self._metric(metrics, "当前条件", "—")
        self.eta_value = self._metric(metrics, "实时统计", "成功 0 · 失败 0")
        layout.addLayout(metrics)
        progress_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("StrategyLabProgress")
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(8)
        progress_row.addWidget(self.progress_bar, 1)
        self.progress_value = QLabel("0%")
        self.progress_value.setObjectName("StrategyLabProgressValue")
        self.progress_value.setFixedWidth(42)
        self.progress_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        progress_row.addWidget(self.progress_value)
        layout.addLayout(progress_row)
        self.result_button = QPushButton("查看统计结果")
        secondary_button(self.result_button)
        self.result_button.setObjectName("StrategyLabSecondary")
        self.result_button.setEnabled(False)
        self.result_button.clicked.connect(self.result_requested.emit)
        layout.addWidget(self.result_button, 0, Qt.AlignRight)
        return card

    @staticmethod
    def _metric(layout, title, value):
        wrapper = QFrame()
        wrapper.setObjectName("StrategyLabBacktestMetric")
        body = QVBoxLayout(wrapper)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(2)
        caption = QLabel(title)
        caption.setObjectName("StrategyLabMetricLabel")
        result = QLabel(value)
        result.setObjectName("StrategyLabMetricValue")
        body.addWidget(caption)
        body.addWidget(result)
        layout.addWidget(wrapper, 1)
        return result

    def _start_backtest(self):
        if self._thread is not None and self._thread.isRunning():
            return
        if not self._conditions:
            self._set_status("待验证", "pending")
            self.current_value.setText("暂无条件")
            return
        self.run_result = None
        self._cancel.clear()
        total = len(self._conditions)
        self.progress_bar.setValue(0)
        self.progress_value.setText("0%")
        self.completed_value.setText(f"0 / {total}")
        self.current_value.setText("准备中")
        self.eta_value.setText("成功 0 · 失败 0")
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.result_button.setEnabled(False)
        self._set_status("运行中", "running")
        self._thread = QThread(self)
        worker = _BacktestWorker(self.adapter, self._conditions, self._period, self._cancel)
        self._worker = worker
        worker.moveToThread(self._thread)
        self._thread.started.connect(worker.run)
        worker.progress.connect(self._on_progress)
        worker.completed.connect(self._on_completed)
        worker.failed.connect(self._on_failed)
        worker.completed.connect(self._thread.quit)
        worker.failed.connect(self._thread.quit)
        self._thread.finished.connect(worker.deleteLater)
        self._thread.finished.connect(self._thread.deleteLater)
        self._thread.finished.connect(self._thread_finished)
        self._thread.start()

    def _on_progress(self, done, total, current):
        percent = int(done * 100 / total) if total else 0
        self.progress_bar.setValue(percent)
        self.progress_value.setText(f"{percent}%")
        self.completed_value.setText(f"{done} / {total}")
        self.current_value.setText(
            self._condition_display_ids.get(str(current), str(current))
        )
        self.eta_value.setText(f"成功 {done} · 失败 0")

    def _on_completed(self, result):
        self.run_result = result
        self.progress_bar.setValue(100)
        self.progress_value.setText("100%")
        self.completed_value.setText(f"{result.completed} / {result.total}")
        self.current_value.setText("—")
        self.eta_value.setText(f"成功 {result.success} · 失败 {result.failed}")
        self._set_status("完成", "complete")
        self.result_button.setEnabled(True)
        self.show_result_summary(result)
        self.run_saved.emit()

    def show_result_summary(self, result=None):
        result = result or self.run_result
        if result is None or not result.experiment.candidates:
            return
        candidate = result.experiment.candidates[0]
        overall = candidate.overall
        metrics = StatisticsService.from_evaluation(overall)
        participation = metrics["participation_count"]
        values = {
            "runs": format_participation(participation),
            "hits": format_hit(metrics["hit_count"]),
            "errors": format_miss(metrics["miss_count"]),
            "accuracy": format_accuracy(metrics["accuracy"], participation),
            "win": format_win_streak(metrics["max_hit_streak"], participation),
            "loss": format_loss_streak(metrics["max_miss_streak"], participation),
            "prediction": str((overall.details[-1].get("prediction") if overall.details else None) or "待预测"),
        }
        for key, value in values.items():
            self.summary_labels[key].setText(value)
        self.summary_panel.setVisible(True)

    def _on_failed(self, message):
        self._set_status("失败", "failed")
        self.current_value.setText(message)
        self.eta_value.setText("—")
        self.result_button.setEnabled(False)

    def _thread_finished(self):
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self._thread = None
        self._worker = None

    def _stop_backtest(self):
        self._cancel.set()
        self.stop_button.setEnabled(False)
        self.current_value.setText("正在停止…")

    def shutdown_background_tasks(self):
        self._cancel.set()
        worker = self._worker
        if worker is not None:
            for signal, slot in (
                (worker.progress, self._on_progress),
                (worker.completed, self._on_completed),
                (worker.failed, self._on_failed),
            ):
                try:
                    signal.disconnect(slot)
                except RuntimeError:
                    pass

    def closeEvent(self, event):
        self.shutdown_background_tasks()
        super().closeEvent(event)

    def _set_status(self, text, state):
        self.status_value.setText(text)
        self.status_value.setProperty("state", state)
        self.status_value.style().unpolish(self.status_value)
        self.status_value.style().polish(self.status_value)

    def _apply_style(self):
        self.setStyleSheet(
            "QWidget#StrategyLabBacktestCenterPage{background:#FFFFFF;color:#172033;}"
            "QFrame#StrategyLabBacktestCard{background:#FFFFFF;border:1px solid #E3E8EF;border-radius:8px;}"
            "QPushButton#StrategyLabWorkflowStep{background:#FFFFFF;color:#526176;border:1px solid #E3E8EF;border-radius:5px;padding:8px 10px;font-size:12px;}"
            "QPushButton#StrategyLabWorkflowStep:hover{background:#F5F9FD;color:#1769C2;border-color:#B8D8F7;}"
            "QPushButton#StrategyLabWorkflowStep[active='true']{background:#E8F3FF;color:#1769C2;border-color:#B8D8F7;font-weight:600;}"
            "QLabel#StrategyLabWorkflowArrow{color:#9AA7B8;font-size:15px;}"
            "QLabel#PageHeaderTitle,QLabel#PageHeaderSubtitle{background:transparent;border:0;}"
            "QLabel#CardTitle,QLabel#CardSubtitle{background:transparent;border:0;}"
            "QFrame#StrategyLabBacktestMetric{background:transparent;border:0;}"
            "QLabel#StrategyLabMetricLabel{background:transparent;color:#7D8799;font-size:12px;}"
            "QLabel#StrategyLabMetricValue{background:transparent;color:#172033;font-size:14px;font-weight:600;}"
            "QLabel#StrategyLabStatusBadge{background:#F1F5F9;color:#526176;border:1px solid #CBD5E1;border-radius:5px;padding:5px 12px;font-weight:600;}"
            "QLabel#StrategyLabStatusBadge[state='running']{background:#E8F3FF;color:#1769C2;border-color:#B8D8F7;}"
            "QLabel#StrategyLabStatusBadge[state='complete']{background:#EAF8F1;color:#16834B;border-color:#B9E6CC;}"
            "QLabel#StrategyLabStatusBadge[state='failed']{background:#FFF1F2;color:#B42318;border-color:#F4B4B4;}"
            "QLabel#StrategyLabProgressValue{background:transparent;color:#1769C2;font-size:13px;font-weight:600;}"
            "QProgressBar#StrategyLabProgress{background:#EEF2F6;border:0;border-radius:4px;}"
            "QProgressBar#StrategyLabProgress::chunk{background:#1769C2;border-radius:4px;}"
            "QPushButton#StrategyLabPrimary{background:#1769C2;color:#FFFFFF;border:1px solid #1769C2;border-radius:6px;padding:0 15px;min-height:36px;font-weight:600;}"
            "QPushButton#StrategyLabSecondary{background:#FFFFFF;color:#526176;border:1px solid #CBD5E1;border-radius:6px;padding:0 12px;min-height:36px;}"
            "QPushButton#StrategyLabSecondary:hover{background:#F5F9FD;border-color:#1769C2;color:#1769C2;}"
            "QPushButton#StrategyLabSecondary:disabled{background:#F8FAFC;color:#A0AAB8;border-color:#E3E8EF;}"
        )


__all__ = ["StrategyLabBacktestCenterPage"]
