from __future__ import annotations

import sqlite3
import json
from pathlib import Path
from threading import RLock
from typing import Any

from .vip100_history import Vip100HistoryDataSource
from .storage import DEFAULT_PATH as LAB_DB_PATH, StrategyLabStorage
from .rules import (
    STRATEGY_HIT_RULE_VERSION,
    normalize_condition_type,
    normalize_prediction,
)
from .lifecycle import display_status


class StrategyLabReadOnlyAdapter:
    """Read-only bridge from the verified VIP100 history source to lab UI data.

    The adapter never creates, migrates, or writes a database. It only queries
    the existing reconstructed-history database through the source's read-only
    connection and derives display metrics in memory.
    """

    def __init__(
        self,
        history_source: Vip100HistoryDataSource | None = None,
        lab_storage_path: str | Path | None = None,
    ):
        self.history_source = history_source or Vip100HistoryDataSource()
        self.lab_storage_path = Path(lab_storage_path or LAB_DB_PATH)
        self._snapshot: dict[str, Any] | None = None
        self._signature: str | None = None
        self._cache_lock = RLock()

    def _database_signature(self) -> str | None:
        try:
            from .evaluator import STATISTICS_SEMANTICS
            signature = self.history_source.source_version() + ":" + STATISTICS_SEMANTICS
            connection = self._lab_connection()
            if connection is not None:
                try:
                    from .prediction_integrity import statistics_source_version
                    signature = statistics_source_version(connection, signature)
                finally:
                    connection.close()
            return signature
        except (OSError, ValueError, sqlite3.Error):
            return None

    def load(self, *, force: bool = False) -> dict[str, Any]:
        signature = self._database_signature()
        with self._cache_lock:
            if not force and self._snapshot is not None and signature == self._signature:
                return self._snapshot
            try:
                snapshot = self._read_snapshot(source_version=signature)
            except (OSError, ValueError, TypeError, sqlite3.Error):
                snapshot = self._empty_snapshot("真实历史数据不可用")
            self._signature = signature
            self._snapshot = snapshot
            return snapshot

    def invalidate_cache(self) -> None:
        """Drop the derived lab snapshot after an isolated lab write."""

        with self._cache_lock:
            self._snapshot = None
            self._signature = None

    def _read_snapshot(self, *, source_version: str | None = None) -> dict[str, Any]:
        status = self.history_source.data_status()
        periods = list(self.history_source.backtest_records())

        # VIP100's raw four-combination output is input evidence, not a formal
        # Strategy Rule V2 prediction.  Only explicitly typed V2 conditions may
        # enter the Strategy Lab page projection.
        latest_issue = str(periods[-1]["issue_no"]) if periods else ""
        prediction_issue = (
            str(int(latest_issue) + 1).zfill(len(latest_issue))
            if latest_issue.isdigit()
            else ""
        )
        conditions = self._lab_condition_summaries(
            source_version=source_version,
            current_prediction_issue=prediction_issue,
        )

        last_updated = str(periods[-1].get("created_at") or "") if periods else ""
        return {
            "available": bool(periods),
            "reason": "" if periods else "真实历史数据不可用",
            "source": str(status.get("data_source") or "VIP100_HISTORY"),
            "database_path": str(self.history_source.path),
            "periods": periods,
            "conditions": conditions,
            # No Strategy Lab page consumes per-algorithm prediction rows.
            # Keeping all 5,000 x 100 rows here duplicated the SQLite result in
            # Python objects for the lifetime of the shared page adapter.
            "algorithm_records": {},
            "latest_issue": latest_issue,
            "last_updated": last_updated,
            "period_count": len(periods),
            "algorithm_count": len(conditions),
            "database_write": False,
            "raw_data_write": False,
            "vip100_write": False,
            "yu28_write": False,
        }

    def _lab_condition_summaries(
        self,
        *,
        source_version: str | None = None,
        current_prediction_issue: str = "",
    ) -> list[dict[str, Any]]:
        """Project saved conditions using exact-version cache rows, never N full backtests.

        The home page calculates the selected period in one background batch.
        Running a separate 5,000-period backtest for every saved condition here
        duplicated that work on each refresh and left the visible list blank for
        a long time. This projection is intentionally read-only and O(conditions
        + cached statistics); uncached values are shown as insufficient until the
        shared workflow calculates and persists them.
        """
        connection = self._lab_connection()
        if connection is None:
            return []
        try:
            display_ids = StrategyLabStorage.condition_display_ids_from_connection(
                connection
            )
            from .prediction_integrity import exclusion_sql, validity_records, statistics_source_version
            flagged = validity_records(connection)
            valid_prediction = exclusion_sql(connection, 'g.condition_id', 's.last_prediction_issue')
            rows = connection.execute(
                f"""SELECT g.condition_id, g.condition_name, g.condition_params,
                          g.status, g.test_period,
                          CASE WHEN {valid_prediction} THEN s.last_prediction ELSE NULL END,
                          s.last_prediction_issue
                   FROM generated_conditions g
                   LEFT JOIN condition_state s ON s.condition_id=g.condition_id
                   WHERE COALESCE(s.deleted, 0)=0
                   ORDER BY g.updated_at DESC, g.created_at DESC"""
            ).fetchall()

            cached_by_key: dict[tuple[str, str, str, int], dict[str, Any]] = {}
            if source_version:
                try:
                    cached_rows = connection.execute(
                        """SELECT condition_id, period_key, params_signature,
                                  rule_version, participation_count, hit_count,
                                  miss_count, accuracy, max_hit_streak,
                                  max_miss_streak
                           FROM condition_statistics
                           WHERE source_version=? AND rule_version=?""",
                        (statistics_source_version(connection, source_version), STRATEGY_HIT_RULE_VERSION),
                    ).fetchall()
                except sqlite3.Error:
                    cached_rows = []
                for cached in cached_rows:
                    key = (
                        str(cached[0]),
                        str(cached[1]),
                        str(cached[2]),
                        int(cached[3] or 0),
                    )
                    cached_by_key[key] = {
                        "runs": int(cached[4] or 0),
                        "hits": int(cached[5] or 0),
                        "errors": int(cached[6] or 0),
                        "accuracy": (
                            f"{float(cached[7]):.1f}%"
                            if cached[7] is not None and int(cached[4] or 0) > 0
                            else None
                        ),
                        "win": int(cached[8] or 0),
                        "loss": int(cached[9] or 0),
                    }

            output = []
            for condition_id, name, raw_params, status, test_period, last_prediction, prediction_issue in rows:
                try:
                    params = json.loads(raw_params or "{}")
                except (TypeError, ValueError):
                    params = {}
                kind = normalize_condition_type(params.get("condition_type"))
                rule_version = int(params.get("rule_version") or 0)
                if not kind or rule_version != STRATEGY_HIT_RULE_VERSION:
                    continue

                cache_key = (
                    str(condition_id),
                    StrategyLabStorage.period_key(test_period),
                    StrategyLabStorage.params_signature(params),
                    rule_version,
                )
                metrics = cached_by_key.get(cache_key) or self._insufficient_metrics()
                selected = params.get("selected_groups") or params.get("prediction")
                if last_prediction:
                    try:
                        selected = json.loads(last_prediction)
                    except (TypeError, ValueError):
                        selected = last_prediction
                is_current_prediction = bool(
                    current_prediction_issue
                    and str(prediction_issue or "") == current_prediction_issue
                    and last_prediction
                )
                can_show_prediction = bool(
                    last_prediction
                    and (is_current_prediction or not current_prediction_issue)
                )
                prediction = (
                    normalize_prediction(kind, selected) or "待预测"
                    if can_show_prediction
                    else ("未触发" if current_prediction_issue else "待预测")
                )
                marker = flagged.get((str(condition_id), str(prediction_issue or '')))
                if marker:
                    prediction = '待核实' if marker['validity'] == 'UNVERIFIED' else '暂不可用'
                output.append({
                    "id": str(condition_id),
                    "display_id": display_ids.get(str(condition_id), str(condition_id)),
                    "source_id": str(condition_id),
                    "name": str(name or condition_id),
                    "params": params,
                    "runs": metrics["runs"],
                    "hits": metrics["hits"],
                    "errors": metrics["errors"],
                    "accuracy": metrics["accuracy"],
                    "win": metrics["win"],
                    "loss": metrics["loss"],
                    "prediction": prediction,
                    "prediction_state": (
                        marker['validity'] if marker else
                        "TRIGGERED"
                        if is_current_prediction or (not current_prediction_issue and last_prediction)
                        else ("NOT_TRIGGERED" if current_prediction_issue else "WAITING")
                    ),
                    "status": display_status(
                        status, has_observations=int(metrics.get("runs") or 0) > 0
                    ),
                    "latest_issue": str(prediction_issue or ""),
                    "prediction_issue": str(prediction_issue or ""),
                })
            return output
        except sqlite3.Error:
            return []
        finally:
            connection.close()

    @staticmethod
    def _empty_snapshot(reason: str) -> dict[str, Any]:
        return {
            "available": False,
            "reason": reason,
            "source": "VIP100_HISTORY",
            "database_path": "",
            "periods": [],
            "conditions": [],
            "algorithm_records": {},
            "latest_issue": "",
            "last_updated": "",
            "period_count": 0,
            "algorithm_count": 0,
            "database_write": False,
            "raw_data_write": False,
            "vip100_write": False,
            "yu28_write": False,
        }

    @staticmethod
    def _max_streak(records: list[bool], target: bool) -> int:
        best = current = 0
        for value in records:
            current = current + 1 if value == target else 0
            best = max(best, current)
        return best

    def condition_metrics(self, condition_id: str, window: int | str | None = None) -> dict[str, Any]:
        # Recompute from the immutable history source for every requested
        # period.  Stored observations are a persistence/display cache and do
        # not carry a period key, so using them as the primary source can leak
        # the last backtest window into a different page selection.
        return self.condition_metrics_many((condition_id,), (window,)).get(
            str(condition_id), {}
        ).get(window, self._insufficient_metrics())

    def condition_metrics_many(
        self,
        condition_ids,
        windows,
    ) -> dict[str, dict[object, dict[str, Any]]]:
        """Calculate several page projections from one immutable history read."""

        ids = tuple(dict.fromkeys(str(value) for value in condition_ids if str(value)))
        requested_windows = tuple(dict.fromkeys(windows))
        if not ids or not requested_windows:
            return {condition_id: {} for condition_id in ids}

        definitions = self._lab_condition_definitions(ids)
        connection = self._lab_connection()
        try:
            from .prediction_integrity import validity_records
            flagged = validity_records(connection) if connection is not None else {}
        finally:
            if connection is not None:
                connection.close()
        history_records = (
            list(self.history_source.backtest_records()) if definitions else []
        )
        output: dict[str, dict[object, dict[str, Any]]] = {}
        for condition_id in ids:
            params = definitions.get(condition_id)
            metrics_by_size: dict[int | None, dict[str, Any]] = {}
            observations = None
            if params is None:
                observations = self._lab_observations(condition_id)
            condition_output: dict[object, dict[str, Any]] = {}
            for window in requested_windows:
                size = self._window(window)
                if size in metrics_by_size:
                    condition_output[window] = metrics_by_size[size]
                    continue
                metrics = None
                if params is not None:
                    excluded = {issue for (cid, issue) in flagged if cid == condition_id}
                    metrics = self._metrics_from_records(params, history_records, period=size,
                                                         excluded_issues=excluded)
                elif observations is not None:
                    selected_rows = observations if size is None else observations[-size:]
                    metrics = self._metrics_from_observations(selected_rows)
                resolved = metrics or self._insufficient_metrics()
                metrics_by_size[size] = resolved
                condition_output[window] = resolved
            output[condition_id] = condition_output
        return output

    def period_metrics(self, window: int | str | None = None) -> dict[str, Any]:
        return self._insufficient_metrics()

    def condition_records(self, condition_id: str, limit: int = 20) -> list[tuple[str, str, str, str, str]]:
        window = max(1, min(int(limit), 50000))
        return self.condition_detail_snapshot(condition_id, (window,))["records"][window]

    def condition_detail_snapshot(self, condition_id: str, windows) -> dict[str, Any]:
        """Derive cards and period records together from one history snapshot.

        Persisted observations have neither a period nor a source revision.
        They must not supply the detail table beside freshly calculated cards.
        A window selects the latest N completed target issues, before filtering
        for condition participation, exactly as the canonical evaluator does.
        """
        condition_id = str(condition_id)
        requested = tuple(dict.fromkeys(windows))
        history = list(self.history_source.backtest_records())
        snapshot = {
            "available": bool(history),
            "latest_issue": str(history[-1].get("issue_no") or "") if history else "",
            "period_count": len(history),
            "periods": history,
            "database_write": False,
        }
        params = self._lab_condition_definition(condition_id)
        connection = self._lab_connection()
        try:
            from .prediction_integrity import validity_records
            flagged = validity_records(connection) if connection is not None else {}
        finally:
            if connection is not None:
                connection.close()
        excluded = {issue for (cid, issue) in flagged if cid == condition_id}
        statistics, records, by_size = {}, {}, {}
        from .evaluator import StrategyEvaluator
        from .models import StrategyCondition
        from .rules import normalize_result
        evaluator = StrategyEvaluator(shared_history=history)
        condition = StrategyCondition(condition_id, condition_id, params) if params is not None else None
        for window in requested:
            size = self._window(window)
            if size not in by_size:
                details = []
                if condition is not None:
                    result = evaluator.backtest(history, condition, period=size, excluded_issues=excluded)
                    details = [
                        row for row in result.get("details", ())
                        if str(row.get("issue_no") or "") not in excluded
                        and row.get("hit") is not None
                        and normalize_result(row.get("actual_combo")) is not None
                        and normalize_prediction(params.get("condition_type"), row.get("prediction")) is not None
                    ]
                metrics = self._metrics_from_dynamic(details)
                rows = [
                    (str(row["issue_no"]), "触发",
                     normalize_prediction(params.get("condition_type"), row["prediction"]),
                     normalize_result(row["actual_combo"]),
                     "命中" if row["hit"] else "错误")
                    for row in reversed(details)
                ]
                by_size[size] = metrics, rows
            statistics[window], records[window] = by_size[size]
        return {"snapshot": snapshot, "statistics": statistics, "records": records}

    @staticmethod
    def _current_streak(values: list[bool]) -> str:
        if not values:
            return "—"
        target = values[-1]
        count = 0
        for value in reversed(values):
            if value != target:
                break
            count += 1
        return f"{'命中' if target else '错误'}{count}期"

    def _lab_connection(self):
        path = self.lab_storage_path
        if not path.exists():
            return None
        try:
            return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        except sqlite3.Error:
            return None

    def _lab_observations(self, condition_id: str) -> list[tuple[str, str, str, str]] | None:
        connection = self._lab_connection()
        if connection is None:
            return None
        try:
            row = connection.execute(
                "SELECT condition_params FROM generated_conditions WHERE condition_id=? LIMIT 1",
                (str(condition_id),),
            ).fetchone()
            if row is None:
                return None
            try:
                params = json.loads(row[0] or "{}")
            except (TypeError, ValueError):
                return None
            kind = normalize_condition_type(params.get("condition_type"))
            if not kind or int(params.get("rule_version") or 0) != STRATEGY_HIT_RULE_VERSION:
                return None
            from .prediction_integrity import exclusion_sql
            rows = connection.execute(
                f"""SELECT issue_no, prediction, actual, outcome
                   FROM condition_observations o WHERE condition_id=?
                     AND {exclusion_sql(connection, 'o.condition_id', 'o.issue_no')}
                   ORDER BY CAST(issue_no AS INTEGER)""",
                (str(condition_id),),
            ).fetchall()
            output = []
            for issue, prediction, actual, outcome in rows:
                raw_prediction = prediction
                try:
                    decoded = json.loads(prediction or "")
                    if isinstance(decoded, (list, str)):
                        raw_prediction = decoded
                except (TypeError, ValueError):
                    pass
                normalized = normalize_prediction(kind, raw_prediction)
                if normalized is None:
                    # Old or malformed cached results cannot participate in
                    # Rule V2 display, ranking, or settlement.
                    continue
                output.append((str(issue), normalized, str(actual), str(outcome)))
            return output
        except sqlite3.Error:
            return None
        finally:
            connection.close()

    def _lab_condition_definition(self, condition_id: str) -> dict[str, Any] | None:
        connection = self._lab_connection()
        if connection is None:
            return None
        try:
            row = connection.execute(
                "SELECT condition_params FROM generated_conditions WHERE condition_id=? LIMIT 1",
                (str(condition_id),),
            ).fetchone()
            if row is None:
                return None
            params = json.loads(row[0] or "{}")
            if not isinstance(params, dict):
                return None
            kind = normalize_condition_type(params.get("condition_type"))
            if not kind or int(params.get("rule_version") or 0) != STRATEGY_HIT_RULE_VERSION:
                return None
            return params
        except (sqlite3.Error, TypeError, ValueError):
            return None
        finally:
            connection.close()

    def _lab_condition_definitions(
        self, condition_ids: tuple[str, ...]
    ) -> dict[str, dict[str, Any]]:
        connection = self._lab_connection()
        if connection is None or not condition_ids:
            return {}
        placeholders = ",".join("?" for _ in condition_ids)
        try:
            rows = connection.execute(
                f"SELECT condition_id, condition_params FROM generated_conditions "
                f"WHERE condition_id IN ({placeholders})",
                condition_ids,
            ).fetchall()
            output = {}
            for condition_id, raw_params in rows:
                try:
                    params = json.loads(raw_params or "{}")
                except (TypeError, ValueError):
                    continue
                kind = normalize_condition_type(params.get("condition_type"))
                if kind and int(params.get("rule_version") or 0) == STRATEGY_HIT_RULE_VERSION:
                    output[str(condition_id)] = params
            return output
        except sqlite3.Error:
            return {}
        finally:
            connection.close()

    def _dynamic_condition_rows(self, condition_id: str, window: int | str | None) -> list[dict[str, Any]] | None:
        params = self._lab_condition_definition(condition_id)
        if params is None:
            return None
        return self._dynamic_rows_for_params(params, window)

    def _dynamic_rows_for_params(
        self, params: dict[str, Any], window: int | str | None
    ) -> list[dict[str, Any]] | None:
        try:
            from .evaluator import StrategyEvaluator
            from .models import StrategyCondition

            records = list(self.history_source.backtest_records())
            result = StrategyEvaluator().backtest(records, StrategyCondition("projection", "projection", params), period=window)
            return [
                detail for detail in (result.get("details") or ())
                if detail.get("hit") is not None and normalize_prediction(
                    params.get("condition_type"), detail.get("prediction")
                ) is not None
            ]
        except (OSError, ValueError, TypeError, sqlite3.Error):
            return None

    def _metrics_from_dynamic(
        self, dynamic: list[dict[str, Any]] | None
    ) -> dict[str, Any] | None:
        if dynamic is None:
            return None
        states = [bool(row.get("hit")) for row in dynamic]
        if not states:
            return self._insufficient_metrics()
        hits = sum(states)
        return {
            "runs": len(states), "hits": hits, "errors": len(states) - hits,
            "accuracy": f"{hits / len(states) * 100:.1f}%",
            "win": self._max_streak(states, True), "loss": self._max_streak(states, False),
            "streak": self._current_streak(states),
        }

    def _metrics_from_records(
        self, params: dict[str, Any], records: list[dict[str, Any]], *, period=None,
        excluded_issues=(),
    ) -> dict[str, Any] | None:
        try:
            from .evaluator import StrategyEvaluator
            from .models import StrategyCondition

            result = StrategyEvaluator().backtest(records, StrategyCondition("projection", "projection", params),
                                                  period=period, excluded_issues=excluded_issues)
            dynamic = [
                detail for detail in (result.get("details") or ())
                if str(detail.get('issue_no') or '') not in excluded_issues
                and detail.get("hit") is not None and normalize_prediction(
                    params.get("condition_type"), detail.get("prediction")
                ) is not None
            ]
            return self._metrics_from_dynamic(dynamic)
        except (OSError, ValueError, TypeError, sqlite3.Error):
            return None

    def _metrics_from_observations(
        self, rows: list[tuple[str, str, str, str]]
    ) -> dict[str, Any]:
        settled = [row for row in rows if row[3] in {"命中", "错误"}]
        if not settled:
            return self._insufficient_metrics()
        states = [row[3] == "命中" for row in settled]
        hits = sum(states)
        return {
            "runs": len(settled), "hits": hits, "errors": len(settled) - hits,
            "accuracy": f"{hits / len(settled) * 100:.1f}%",
            "win": self._max_streak(states, True), "loss": self._max_streak(states, False),
            "streak": self._current_streak(states),
        }

    def _lab_condition_metrics(self, condition_id: str, window: int | str | None) -> dict[str, Any] | None:
        dynamic = self._dynamic_condition_rows(condition_id, window)
        if dynamic is not None:
            return self._metrics_from_dynamic(dynamic)
        rows = self._lab_observations(condition_id)
        if rows is None:
            return None
        size = self._window(window)
        selected = rows if size is None else rows[-size:]
        return self._metrics_from_observations(selected)

    def _lab_condition_records(self, condition_id: str, limit: int) -> list[tuple[str, str, str, str, str]] | None:
        rows = self._lab_observations(condition_id)
        if rows is None:
            return None
        output = []
        for issue, prediction, actual, outcome in reversed(rows[-max(1, min(int(limit), 50000)):]):
            try:
                decoded = json.loads(prediction)
                if isinstance(decoded, list):
                    prediction = "+".join(str(item) for item in decoded)
            except (TypeError, ValueError):
                pass
            output.append((issue, "触发", prediction or "—", actual or "—", outcome if outcome in {"命中", "错误"} else "—"))
        return output

    @staticmethod
    def _window(value: int | str | None) -> int | None:
        if value is None or str(value).upper() in {"ALL", "全部历史"}:
            return None
        text = str(value).strip()
        if text.startswith("最近") and text.endswith("期"):
            text = text[2:-1]
        try:
            return max(1, min(int(text), 50000))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _insufficient_metrics() -> dict[str, Any]:
        return {
            "runs": 0,
            "hits": 0,
            "errors": 0,
            "accuracy": None,
            "win": 0,
            "loss": 0,
            "streak": "—",
        }


__all__ = ["StrategyLabReadOnlyAdapter"]
