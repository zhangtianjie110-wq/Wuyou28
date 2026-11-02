from __future__ import annotations

import sqlite3

from strategy_lab.conditions import StrategyConditionGenerator
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.models import StrategyCondition
from strategy_lab.services import ConditionIdSource, PredictionService, StatisticsService
from strategy_lab.storage import StrategyLabStorage


class MutableHistorySource:
    def __init__(self, records):
        self.records = list(records)

    def backtest_records(self):
        return list(self.records)

    def source_version(self):
        return f"test-{len(self.records)}"


def _record(issue: int, actual: str = "大单") -> dict:
    return {
        "id": issue,
        "issue_no": str(issue),
        "source_type": "VIP",
        "big_single": 10,
        "big_double": 20,
        "small_single": 30,
        "small_double": 40,
        "actual_combo": actual,
        "status": "已完成",
    }


def _single_condition() -> StrategyCondition:
    params = {
        "condition_type": "SINGLE_COMBINATION",
        "prediction": "大单",
        "rule_version": 2,
    }
    return StrategyCondition(ConditionIdSource.from_params(params), "单项大单", params)


def test_condition_identity_is_stable_and_never_remapped():
    first = StrategyConditionGenerator().generate(20)
    second = StrategyConditionGenerator().generate(20)
    assert [item.condition_id for item in first] == [item.condition_id for item in second]
    assert len({item.condition_id for item in first}) == len(first)
    assert all(item.condition_id.startswith("LAB-") for item in first)
    assert all(not item.condition_id.startswith("GEN-") for item in first)
    changed = dict(first[0].params)
    changed["allow_tie"] = not bool(changed.get("allow_tie"))
    assert ConditionIdSource.from_params(changed) != first[0].condition_id
    with_period = {**dict(first[0].params), "test_period": "最近20期"}
    assert ConditionIdSource.from_params(with_period) == first[0].condition_id


def test_target_issue_requires_a_consecutive_authoritative_tail():
    assert PredictionService.target_issue([_record(98), _record(99)]) == "100"
    try:
        PredictionService.target_issue([_record(98), _record(100)])
    except ValueError as exc:
        assert "最近期号不连续" in str(exc)
    else:
        raise AssertionError("a discontinuous history tail produced a next issue")


def test_recovery_keeps_pending_when_authoritative_tail_is_not_consecutive(tmp_path):
    source = MutableHistorySource([_record(98), _record(100)])
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    condition = _single_condition()
    storage.save_generated_conditions([condition], test_period="最近20期", status="PASS")

    result = StrategyLabLiveWorkflow(source=source, storage=storage).recover_closed_loop()

    assert result == {"settled": 0, "predicted": 0}
    assert storage.latest_prediction_records([condition.condition_id]) == {}


def test_non_participating_rows_do_not_break_effective_streaks():
    condition = _single_condition()
    details = [
        {"issue_no": "1", "prediction": "大单", "actual_combo": "大单", "hit": True},
        {"issue_no": "2", "prediction": "", "actual_combo": "", "hit": None, "status": "SKIP"},
        {"issue_no": "3", "prediction": "大单", "actual_combo": "大单", "hit": True},
        {"issue_no": "4", "prediction": "", "actual_combo": "", "hit": None, "status": "PENDING"},
        {"issue_no": "5", "prediction": "大单", "actual_combo": "小双", "hit": False},
        {"issue_no": "6", "prediction": "", "actual_combo": "", "hit": None, "status": "INVALID"},
        {"issue_no": "7", "prediction": "大单", "actual_combo": "小双", "hit": False},
    ]

    metrics = StatisticsService._from_details(condition, details, "全部历史")

    assert metrics["participation_count"] == 4
    assert metrics["hit_count"] == 2
    assert metrics["miss_count"] == 2
    assert metrics["max_hit_streak"] == 2
    assert metrics["max_miss_streak"] == 2


def test_favorite_delete_and_restart_state_are_persistent(tmp_path):
    path = tmp_path / "strategy_lab.db"
    condition = _single_condition()
    storage = StrategyLabStorage(path)
    storage.save_generated_conditions([condition], test_period="最近20期", status="PASS")
    storage.set_favorite(condition.condition_id, True)

    reopened = StrategyLabStorage(path)
    state = reopened.get_condition_state(condition.condition_id)
    assert state is not None
    assert state["favorite"] == 1
    assert state["active"] == 1
    assert state["deleted"] == 0

    reopened.set_favorite(condition.condition_id, False)
    reopened.soft_delete_condition(condition.condition_id)
    after_delete = StrategyLabStorage(path)
    state = after_delete.get_condition_state(condition.condition_id)
    assert state["favorite"] == 0
    assert state["active"] == 0
    assert state["deleted"] == 1
    assert all(
        item["condition_id"] != condition.condition_id
        for item in after_delete.list_generated_conditions()
    )


def test_first_settlement_is_immutable_and_idempotent(tmp_path):
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    condition = _single_condition()
    storage.save_generated_conditions([condition], test_period="最近20期")
    storage.save_prediction(condition.condition_id, "2", "大单", params_signature="sig")
    first_id = storage.settle_prediction(
        condition.condition_id,
        "2",
        prediction="大单",
        actual="小双",
        outcome="MISS",
        params_signature="sig",
    )
    second_id = storage.settle_prediction(
        condition.condition_id,
        "2",
        prediction="大单",
        actual="大单",
        outcome="HIT",
        params_signature="sig",
    )
    assert first_id == second_id
    with sqlite3.connect(storage.path) as connection:
        row = connection.execute(
            "SELECT actual, outcome FROM condition_settlements WHERE condition_id=? AND issue='2'",
            (condition.condition_id,),
        ).fetchone()
        status = connection.execute(
            "SELECT prediction_status FROM condition_predictions WHERE condition_id=? AND issue='2'",
            (condition.condition_id,),
        ).fetchone()[0]
    assert row == ('"小双"', "MISS")
    assert status == "SETTLED"
    assert storage.settlement_count(condition.condition_id, "2") == 1


def test_statistics_service_has_real_participation_and_balances_counts(tmp_path):
    records = [_record(index, ("大单", "大双", "小单", "小双")[index % 4]) for index in range(1, 41)]
    workflow = StrategyLabLiveWorkflow(
        source=MutableHistorySource(records),
        storage=StrategyLabStorage(tmp_path / "strategy_lab.db"),
    )
    condition = _single_condition()
    workflow.storage.save_generated_conditions([condition], test_period="最近20期")
    metrics = workflow.statistics_for_conditions([condition], period="最近20期")[condition.condition_id]
    assert metrics["participation_count"] == 20
    assert metrics["participation_count"] == metrics["hit_count"] + metrics["miss_count"]
    assert metrics["hit_count"] == 15
    assert metrics["miss_count"] == 5
    assert metrics["accuracy"] == 75.0


def test_workflow_period_cache_hits_exact_key_and_source_change_invalidates(tmp_path):
    source = MutableHistorySource([_record(index) for index in range(1, 41)])
    workflow = StrategyLabLiveWorkflow(
        source=source,
        storage=StrategyLabStorage(tmp_path / "strategy_lab.db"),
    )
    condition = _single_condition()
    workflow.storage.save_generated_conditions([condition], test_period="最近20期")
    first = workflow.statistics_for_conditions([condition], period="最近20期")

    def cache_miss(*_args, **_kwargs):
        raise AssertionError("exact cache key was not used")

    workflow.statistics.calculate_many = cache_miss
    second = workflow.statistics_for_conditions([condition], period=20)
    fields = (
        "participation_count", "hit_count", "miss_count", "accuracy",
        "max_hit_streak", "max_miss_streak",
    )
    assert {
        field: second[condition.condition_id][field] for field in fields
    } == {
        field: first[condition.condition_id][field] for field in fields
    }
    source.records.append(_record(41))
    try:
        workflow.statistics_for_conditions([condition], period=20)
    except AssertionError as exc:
        assert str(exc) == "exact cache key was not used"
    else:
        raise AssertionError("source version change reused a stale period cache")


def test_restart_recovery_and_twenty_issue_forward_loop(tmp_path):
    source = MutableHistorySource([_record(1)])
    path = tmp_path / "strategy_lab.db"
    condition = _single_condition()
    storage = StrategyLabStorage(path)
    storage.save_generated_conditions([condition], test_period="最近20期", status="PASS")

    workflow = StrategyLabLiveWorkflow(source=source, storage=storage)
    first = workflow.recover_closed_loop()
    assert first == {"settled": 0, "predicted": 1}
    assert storage.get_condition_state(condition.condition_id)["last_prediction_issue"] == "2"

    for issue in range(2, 22):
        actual = "小双" if issue % 4 == 0 else "大单"
        source.records.append(_record(issue, actual))
        restarted = StrategyLabLiveWorkflow(
            source=source,
            storage=StrategyLabStorage(path),
        )
        result = restarted.recover_closed_loop()
        assert result["settled"] == 1
        assert result["predicted"] == 1
        repeated = restarted.recover_closed_loop()
        assert repeated == {"settled": 0, "predicted": 0}

    reopened = StrategyLabStorage(path)
    assert reopened.settlement_count(condition.condition_id) == 20
    state = reopened.get_condition_state(condition.condition_id)
    assert state["last_settled_issue"] == "21"
    assert state["last_prediction_issue"] == "22"

