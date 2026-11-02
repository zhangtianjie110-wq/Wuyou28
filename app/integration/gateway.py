from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import os
import sys

from .data_center_repository import DataCenterRepository
from .draw_repository import DrawRepository
from .models import IntegrationPaths
from .strategy_repository import StrategyResearchRepository
from .strategy_large_sample_repository import StrategyLargeSampleRepository
from .strategy_dynamic_pair_repository import StrategyDynamicPairRepository
from .strategy_state_similarity_repository import StrategyStateSimilarityRepository
from .strategy_algorithm_quality_repository import StrategyAlgorithmQualityRepository
from .vip100_repository import Vip100Repository
from .vip100_reconstructed_repository import Vip100ReconstructedRepository
from ..history_analytics import HistoryAnalyticsEngine
from ..protection import DiskSpaceGuard, time_sanity
from ..secure_store import load_yu28_api_key
from ..yu28 import YU28Client


class IntegrationGateway:
    """Read facade only; it owns no timers, workers, processes, or write handles."""

    def __init__(self, paths: IntegrationPaths | None = None):
        self.paths = paths or IntegrationPaths.from_environment()
        self.draws = DrawRepository(self.paths.draw_db, self.paths.draw_raw_inputs)
        self.vip100 = Vip100Repository(
            self.paths.vip100_production,
            self.paths.vip100_hash_status,
            self.paths.strategy_db,
            draw_db=self.paths.draw_db,
        )
        replay_path = self.paths.vip100_replay_db or (
            self.paths.vip100_production.parent / "vip100_reconstructed_v1.sqlite3"
        )
        self.vip100_reconstructed = Vip100ReconstructedRepository(replay_path)
        self.strategies = StrategyResearchRepository(
            self.paths.strategy_db, self.paths.strategy_runtime_status
        )
        self.strategy_large_sample = StrategyLargeSampleRepository(
            self.paths.strategy_db
        )
        self.strategy_dynamic_pair = StrategyDynamicPairRepository(
            self.paths.strategy_db
        )
        self.strategy_state_similarity = StrategyStateSimilarityRepository(
            self.paths.strategy_db
        )
        self.strategy_algorithm_quality = StrategyAlgorithmQualityRepository(
            self.paths.strategy_db
        )
        self.data_center = DataCenterRepository(
            self.draws, self.vip100, self.strategies
        )
        self.history_analytics = HistoryAnalyticsEngine(self.draws)

    @staticmethod
    def _yu28() -> YU28Client:
        return YU28Client(load_yu28_api_key())

    def draw_by_issue(self, issue: str | int):
        return self._yu28().fetch_draw_by_issue(issue)

    def keno_20(self, limit: int = 1) -> dict:
        return self._yu28().fetch_keno(limit)

    def text_trend(self, limit: int = 20) -> dict:
        return self._yu28().fetch_text_trend(limit)

    def daily_stats(self) -> dict:
        return self._yu28().fetch_daily_stats()

    def omission(self) -> dict:
        return self._yu28().fetch_omission()

    def long_dragon(self) -> dict:
        return self._yu28().fetch_long_dragon()

    def history_omission(self, dimension: str, window: int | str | None = None) -> dict:
        return self.history_analytics.omission(dimension, window)

    def history_hot_cold(
        self, dimension: str, window: int | str | None = 30
    ) -> dict:
        return self.history_analytics.hot_cold(dimension, window)

    def history_object_detail(self, dimension: str, object_name: str) -> dict:
        return self.history_analytics.detail(dimension, object_name)

    def history_quality(self, window: int | str | None = None) -> dict:
        return self.history_analytics.quality(window)

    def strategy_current_status(self) -> dict:
        return self.strategies.current_status()

    def strategy_status(self) -> dict:
        return self.strategies.status()

    def strategy_list(self, limit: int = 2000):
        return self.strategies.list_strategies(limit)

    def strategy_detail(
        self,
        strategy_id: str,
        history_scope: str = "ALL",
        history_limit: int = 100,
    ):
        if self.strategy_dynamic_pair.contains(strategy_id):
            return self.strategy_dynamic_pair.get(
                strategy_id, history_scope, history_limit
            )
        if self.strategy_large_sample.contains(strategy_id):
            return self.strategy_large_sample.get(
                strategy_id, history_scope, history_limit
            )
        return self.strategies.get(strategy_id, history_scope, history_limit)

    def strategy_large_sample_status(self) -> dict:
        return self.strategy_large_sample.status()

    def strategy_large_sample_list(self, limit: int = 100):
        return self.strategy_large_sample.list_strategies(limit)

    def strategy_dynamic_pair_status(self) -> dict:
        return self.strategy_dynamic_pair.status()

    def strategy_dynamic_pair_list(self, limit: int = 100):
        return self.strategy_dynamic_pair.list_strategies(limit)

    def strategy_state_similarity_status(self) -> dict:
        return self.strategy_state_similarity.status()

    def strategy_state_similarity_list(self, limit: int = 20):
        return self.strategy_state_similarity.list_methods(limit)

    def strategy_state_similarity_current(self) -> dict:
        return self.strategy_state_similarity.current()

    def strategy_state_similarity_replay(
        self, method_id: str | None = None, limit: int = 100
    ) -> tuple[dict, ...]:
        return self.strategy_state_similarity.replay(method_id, limit)

    def strategy_state_similarity_segments(
        self, method_id: str | None = None
    ) -> tuple[dict, ...]:
        return self.strategy_state_similarity.segments(method_id)

    def strategy_algorithm_quality_status(self) -> dict:
        return self.strategy_algorithm_quality.status()

    def strategy_algorithm_quality_list(self, limit: int = 20):
        return self.strategy_algorithm_quality.list_methods(limit)

    def strategy_algorithm_quality_algorithms(self) -> tuple[dict, ...]:
        return self.strategy_algorithm_quality.algorithm_stats()

    def strategy_algorithm_quality_groups(self) -> tuple[dict, ...]:
        return self.strategy_algorithm_quality.groups()

    def strategy_algorithm_quality_current(self) -> dict:
        return self.strategy_algorithm_quality.current()

    def strategy_prediction_history(self, strategy_id: str) -> tuple[dict, ...]:
        return self.strategies.prediction_history(strategy_id)

    def vip100_issues(self, source_type: str, limit: int = 200) -> list[str]:
        source = str(source_type).upper()
        if source in {"FORWARD", "VIP100_LOCAL_V2"}:
            return self.vip100.list_issues(limit)
        if source == "RECONSTRUCTED":
            return self.vip100_reconstructed.list_issues(limit)
        raise ValueError(f"unsupported VIP100 source type: {source_type}")

    def vip100_batch(self, source_type: str, issue: str | int):
        source = str(source_type).upper()
        if source in {"FORWARD", "VIP100_LOCAL_V2"}:
            return self.vip100.get(issue)
        if source == "RECONSTRUCTED":
            return self.vip100_reconstructed.get(issue)
        raise ValueError(f"unsupported VIP100 source type: {source_type}")

    def health(self) -> dict:
        draw = self.draws.status()
        vip100 = self.vip100.status()
        strategy = self.strategies.status()
        # A production batch is for the next issue, never the already settled
        # issue.  Surface a missing next batch as a real health failure so the
        # recovery service can be observed instead of showing stale "running".
        latest_draw = draw.get("latest_issue")
        latest_prediction = vip100.get("latest_issue")
        prediction_gap = None
        expected_prediction = None
        if str(latest_draw or "").isdigit():
            expected_prediction = str(int(latest_draw) + 1)
            if str(latest_prediction or "").isdigit():
                prediction_gap = max(0, int(expected_prediction) - int(latest_prediction))
            else:
                prediction_gap = 1
        if prediction_gap and vip100.get("status") in {"RUNNING", "STALE"}:
            vip100 = {
                **vip100,
                "status": "ERROR",
                "error_code": "PREDICTION_GAP",
                "error": (
                    f"缺少下一期正式预测: expected={expected_prediction} "
                    f"latest={latest_prediction or 'NONE'}"
                ),
            }
        freshness_states = [
            draw.get("freshness", {}).get("status", "OFFLINE"),
            vip100.get("freshness", {}).get("status", "OFFLINE"),
            strategy.get("freshness", {}).get("status", "OFFLINE"),
        ]
        if "ERROR" in freshness_states:
            aggregate = "ERROR"
        elif "OFFLINE" in freshness_states:
            aggregate = "OFFLINE"
        elif "STALE" in freshness_states:
            aggregate = "STALE"
        else:
            aggregate = "FRESH"
        database_status = draw.get("database_status", draw.get("status", "OFFLINE"))
        strategy_lab_path = self.paths.draw_db.with_name("strategy_lab.db")
        strategy_lab_status = "HEALTHY" if strategy_lab_path.is_file() else "OFFLINE"
        if vip100.get("status") in {"OFFLINE", "ERROR"}:
            sync_status = "ERROR"
        elif (prediction_gap or 0) == 0 and vip100.get("prediction_count", 0) == 100:
            sync_status = "HEALTHY"
        else:
            sync_status = "WARNING"

        frozen = bool(getattr(sys, "frozen", False))
        runtime_root = Path(sys.executable).resolve().parent
        build_id = os.environ.get("WUYOU28_BUILD_ID", "")
        if frozen and runtime_root.parent.name.lower() == "runtime":
            build_id = build_id or runtime_root.name
            current_path = runtime_root.parent.parent / "current.json"
            update_status = "HEALTHY" if current_path.is_file() else "ERROR"
        else:
            update_status = "NOT_APPLICABLE"
        app_root = self.paths.draw_db.parent.parent
        install_root = (
            runtime_root.parent.parent
            if frozen and runtime_root.parent.name.lower() == "runtime"
            else app_root
        )
        disk = DiskSpaceGuard().check(
            {
                "logs": app_root / "logs",
                "backup": app_root / "backup",
                "runtime": install_root / "runtime",
                "update_staging": app_root / "update_staging",
                "installers": app_root / "installers",
            }
        )
        time_guard = time_sanity(draw.get("freshness", {}).get("timestamp"))
        free_values = [
            item.get("free_bytes")
            for item in disk["locations"].values()
            if isinstance(item.get("free_bytes"), int)
        ]
        free_bytes = min(free_values) if free_values else None
        checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        components = {
            "VIP100": vip100.get("status", "OFFLINE"),
            "YU28": draw.get("status", "OFFLINE"),
            "Database": database_status,
            "Sync": sync_status,
            "Strategy Lab": strategy_lab_status,
            "Update": update_status,
            "Disk": disk["status"],
            "Time": time_guard["status"],
            "Runtime": "HEALTHY",
        }
        return {
            "DRAW_SOURCE_STATUS": draw.get("status", "OFFLINE"),
            "DRAW_LATEST_ISSUE": draw.get("latest_issue"),
            "VIP100_STATUS": vip100.get("status", "OFFLINE"),
            "VIP100_LATEST_ISSUE": vip100.get("latest_issue"),
            "VIP100_PREDICTION_COUNT": vip100.get("prediction_count", 0),
            "VIP100_HASH_STATUS": vip100.get("hash_status", "OFFLINE"),
            "VIP100_EXPECTED_ISSUE": expected_prediction,
            "VIP100_PREDICTION_GAP": prediction_gap or 0,
            "VIP100_ERROR_CODE": vip100.get("error_code"),
            "VIP100_ERROR": vip100.get("error"),
            "STRATEGY_ENGINE_STATUS": strategy.get("status", "OFFLINE"),
            "STRATEGY_DB_STATUS": strategy.get("database_status", "OFFLINE"),
            "HEALTH_COMPONENTS": components,
            "HEALTH_CHECKED_AT": checked_at,
            "DISK_FREE_BYTES": free_bytes,
            "DISK_STATUS": disk,
            "DISK_WARNING_THRESHOLD": disk["warning_bytes"],
            "DISK_CRITICAL_THRESHOLD": disk["critical_bytes"],
            "TIME_STATUS": time_guard,
            "RUNTIME_BUILD_ID": build_id or "SOURCE",
            "DATA_FRESHNESS": aggregate,
            "DATA_FRESHNESS_DETAILS": {
                "draw": draw.get("freshness", {}),
                "vip100": vip100.get("freshness", {}),
                "strategy": strategy.get("freshness", {}),
            },
        }
