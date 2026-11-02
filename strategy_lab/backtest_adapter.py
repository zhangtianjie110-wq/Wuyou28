from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from threading import Event
from typing import Any, Callable, Iterable, Sequence
from uuid import uuid4

from .engine import StrategyLabEngine
from .models import ExperimentResult, StrategyCondition
from .storage import StrategyLabStorage
from .vip100_history import Vip100HistoryDataSource
from .rules import DUAL_COMBINATION, STRATEGY_HIT_RULE_VERSION


ProgressCallback = Callable[[int, int, str], None]


@dataclass(frozen=True)
class BacktestRun:
    """A completed lab run and its display metadata."""

    experiment: ExperimentResult
    period: str
    sample_count: int
    started_at: str
    completed_at: str
    total: int
    completed: int
    success: int
    failed: int
    status: str = "已完成"
    gui_run_id: str = ""


class StrategyLabBacktestAdapter:
    """Thin bridge to the existing StrategyLabEngine.

    This class does not evaluate conditions itself.  It only selects the
    requested read-only history window, delegates to the existing engine, and
    persists metadata/results in the lab-owned database.
    """

    def __init__(
        self,
        source: Vip100HistoryDataSource | None = None,
        engine: StrategyLabEngine | None = None,
        storage: StrategyLabStorage | None = None,
    ):
        self.source = source or Vip100HistoryDataSource()
        self.engine = engine or StrategyLabEngine()
        self.storage = storage or StrategyLabStorage()

    @staticmethod
    def period_size(period: str | int | None) -> int | None:
        if period is None or str(period).upper() in {"ALL", "全部历史"}:
            return None
        text = str(period).strip()
        if text.startswith("最近") and text.endswith("期"):
            text = text[2:-1]
        try:
            return max(1, min(int(text), 50000))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def default_conditions(limit: int = 1) -> list[StrategyCondition]:
        return []

    def run(
        self,
        conditions: Sequence[StrategyCondition] | None = None,
        *,
        period: str | int | None = "最近100期",
        progress: ProgressCallback | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> BacktestRun:
        selected = list(conditions or ())
        if not selected:
            raise ValueError("没有可回测的条件")
        records = list(self.source.backtest_records())
        window = self.period_size(period)
        sample_count = min(len(records), window) if window is not None else len(records)
        if not records:
            raise ValueError("数据不完整")

        started_at = datetime.now().astimezone().isoformat(timespec="seconds")
        gui_run_id = f"GUI-{datetime.now():%Y%m%d%H%M%S}-{uuid4().hex[:8]}"
        parameters = {"period": str(period or "全部历史"), "condition_count": len(selected)}
        self.storage.save_gui_run({
            "gui_run_id": gui_run_id,
            "started_at": started_at,
            "experiment_type": "真实回测",
            "parameters": parameters,
            "snapshot_id": "VIP100_HISTORY",
            "status": "运行中",
            "result_summary": {},
            "error_message": "",
        })
        try:
            result = self.engine.scan(
                records,
                selected,
                data_source="VIP",
                period=period,
                min_sample_size=max(1, min(30, len(records))),
                progress=lambda done, total: progress(
                    done,
                    total,
                    selected[done - 1].condition_id if 0 < done <= len(selected) else "—",
                )
                if progress
                else None,
                should_cancel=should_cancel,
            )
        except Exception as exc:
            self.storage.save_gui_run({
                "gui_run_id": gui_run_id,
                "started_at": started_at,
                "experiment_type": "真实回测",
                "parameters": parameters,
                "snapshot_id": "VIP100_HISTORY",
                "status": "失败",
                "result_summary": {},
                "error_message": str(exc) or "回测失败",
            })
            raise
        completed_at = datetime.now().astimezone().isoformat(timespec="seconds")
        self.storage.save_experiment(result)
        # A completed candidate with too few samples is still a completed
        # engine result; the UI displays its sample warning separately.
        success = len(result.candidates)
        failed = max(0, len(selected) - len(result.candidates))
        self.storage.save_gui_run(
            {
                "gui_run_id": gui_run_id,
                "started_at": started_at,
                "experiment_type": "真实回测",
                "parameters": parameters,
                "snapshot_id": "VIP100_HISTORY",
                "status": "已完成",
                "result_summary": {
                    "experiment_id": result.experiment_id,
                    "period": str(period or "全部历史"),
                    "sample_count": sample_count,
                    "completed_at": completed_at,
                    "condition_count": len(selected),
                    "completed": len(result.candidates),
                    "success": success,
                    "failed": failed,
                },
                "error_message": "",
            }
        )
        return BacktestRun(
            experiment=result,
            period=str(period or "全部历史"),
            sample_count=sample_count,
            started_at=started_at,
            completed_at=completed_at,
            total=len(selected),
            completed=len(result.candidates),
            success=success,
            failed=failed,
            gui_run_id=gui_run_id,
        )


__all__ = ["BacktestRun", "StrategyLabBacktestAdapter"]
