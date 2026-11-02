from __future__ import annotations

from strategy_lab.condition_generator_page import _persisted_current_predictions
from strategy_lab.condition_library_page import _has_current_prediction
from strategy_lab.models import StrategyCondition
from strategy_lab.services import ConditionIdSource
from strategy_lab.storage import StrategyLabStorage


class _Source:
    def __init__(self, latest_issue: str):
        self.latest_issue = latest_issue

    def data_status(self):
        return {"latest_issue": self.latest_issue}


class _Workflow:
    def __init__(self, storage, source):
        self.storage = storage
        self.source = source
        self.predict_many_called = False

    def predict_many(self, _conditions):
        self.predict_many_called = True
        raise AssertionError("页面读取不应重新计算或写入预测")


def test_generator_reads_the_same_target_prediction_as_library(tmp_path):
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    params = {
        "condition_type": "SIZE_PARITY",
        "rule_version": 2,
        "prediction": "单",
    }
    condition = StrategyCondition(
        ConditionIdSource.from_params(params), "条件", params
    )
    storage.save_generated_conditions([condition], test_period="最近20期")
    signature = ConditionIdSource.signature(params)
    storage.save_prediction(
        condition.condition_id,
        "3497897",
        ["单"],
        params_signature=signature,
    )
    source = _Source("3497896")
    workflow = _Workflow(storage, source)

    predictions, issue = _persisted_current_predictions(workflow, [condition])

    assert issue == "3497897"
    assert predictions[condition.condition_id] == ("单",)
    assert workflow.predict_many_called is False

    # Once the authoritative latest issue advances, the old row is hidden
    # until the matching target prediction is persisted.
    source.latest_issue = "3497897"
    predictions, issue = _persisted_current_predictions(workflow, [condition])
    assert issue == "3497898"
    assert predictions[condition.condition_id] == ()


def test_prediction_page_only_projects_current_target_predictions():
    base = {
        "condition_params": {
            "condition_type": "SIZE_PARITY",
            "rule_version": 2,
        },
        "last_prediction": '["大"]',
        "last_prediction_status": "PENDING",
    }
    assert _has_current_prediction(
        {**base, "last_prediction_issue": "200"}, "200"
    )
    assert not _has_current_prediction(
        {**base, "last_prediction_issue": "199"}, "200"
    )
    assert not _has_current_prediction(
        {**base, "last_prediction_issue": "200", "last_prediction_status": "UNVERIFIED"},
        "200",
    )
    assert not _has_current_prediction(
        {"condition_params": base["condition_params"], "last_prediction_issue": "200"},
        "200",
    )
