from __future__ import annotations

import sqlite3

from app.auto_backtest import run_condition_backtest
import strategy_lab.data_adapter as data_adapter_module
from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage
from strategy_lab.conditions import StrategyConditionGenerator
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.models import StrategyCondition
from strategy_lab.rules import (
    DUAL_COMBINATION,
    SIZE_PARITY,
    STRATEGY_HIT_RULE_VERSION,
    is_hit,
    prediction_coverage,
    prediction_options,
    validate_prediction,
)
from strategy_lab.search import StrategySearchEngine
from strategy_lab.storage import StrategyLabStorage


ACTUALS = ("大单", "大双", "小单", "小双")


def _records():
    return [
        {
            "id": index,
            "issue_no": str(index),
            "source_type": "VIP",
            "big_single": 1,
            "big_double": 2,
            "small_single": 3,
            "small_double": 4,
            "actual_combo": actual,
        }
        for index, actual in enumerate(ACTUALS, 1)
    ]


class _Source:
    def backtest_records(self, *_args, **_kwargs):
        return list(_records())


def test_central_rule_domains_matrices_and_coverage():
    assert prediction_options(SIZE_PARITY) == ("大", "小", "单", "双")
    assert prediction_options(DUAL_COMBINATION) == ("小单+大双", "小双+大单")
    expected = {
        "大": {"大单", "大双"},
        "小": {"小单", "小双"},
        "单": {"大单", "小单"},
        "双": {"大双", "小双"},
        "小单+大双": {"小单", "大双"},
        "小双+大单": {"小双", "大单"},
    }
    for prediction, covered in expected.items():
        kind = SIZE_PARITY if prediction in {"大", "小", "单", "双"} else DUAL_COMBINATION
        assert validate_prediction(kind, prediction)
        assert prediction_coverage(kind, prediction) == 50.0
        assert [is_hit(kind, prediction, actual) for actual in ACTUALS] == [
            actual in covered for actual in ACTUALS
        ]
    assert all(
        not validate_prediction(DUAL_COMBINATION, prediction)
        for prediction in ACTUALS
    )
    assert is_hit(None, "大单", "小双") is None


def test_generators_and_search_only_emit_versioned_formal_dual_predictions(tmp_path):
    generated = StrategyConditionGenerator().generate(100)
    assert all(item.params["condition_type"] == DUAL_COMBINATION for item in generated)
    assert all(item.params["rule_version"] == STRATEGY_HIT_RULE_VERSION for item in generated)
    assert {
        tuple(item.params["selected_groups"])
        for item in generated
        if item.params.get("selected_groups")
    } <= {("小单", "大双"), ("小双", "大单")}

    search = StrategySearchEngine(StrategyLabStorage(tmp_path / "search.db"))
    searched = search.generate_conditions(limit=50)
    assert all(item.params["condition_type"] == DUAL_COMBINATION for item in searched)
    assert all(item.params["rule_version"] == STRATEGY_HIT_RULE_VERSION for item in searched)


def test_backtest_and_simulation_use_the_same_central_settlement(tmp_path):
    params = {
        "condition_type": DUAL_COMBINATION,
        "rule_version": STRATEGY_HIT_RULE_VERSION,
        "selected_groups": ["小单", "大双"],
    }
    condition = StrategyCondition("V2-1", "V2", params)
    backtest = run_condition_backtest(_records(), params, source_type="VIP", min_sample_size=1)
    assert (backtest["hits"], backtest["misses"]) == (2, 2)
    assert {item["prediction"] for item in backtest["details"]} == {"小单+大双"}

    workflow = StrategyLabLiveWorkflow(
        source=_Source(), storage=StrategyLabStorage(tmp_path / "simulation.db")
    )
    simulation = workflow.simulate([condition], period="全部历史")
    # Only target issues 2..4 have a preceding completed Strategy Lab input.
    assert (simulation.samples, simulation.hits, simulation.errors) == (3, 2, 1)


def test_page_projection_never_formats_single_combo_as_formal_prediction():
    assert StrategyLabConditionLibraryPage._prediction_from_params(
        {
            "condition_type": DUAL_COMBINATION,
            "rule_version": STRATEGY_HIT_RULE_VERSION,
            "selected_groups": ["大双", "小单"],
        }
    ) == "小单+大双"
    assert StrategyLabConditionLibraryPage._prediction_from_params(
        {"selected_groups": ["大单"]}
    ) == "LEGACY_RULE"


def test_legacy_265_rows_are_isolated_without_migration(tmp_path):
    path = tmp_path / "legacy.db"
    storage = StrategyLabStorage(path)
    legacy = StrategyCondition("LEGACY-1", "Legacy", {"min_groups": 1})
    storage.save_generated_conditions([legacy], test_period="全部历史")
    storage.rewrite_condition_observations(
        legacy.condition_id,
        [
            {
                "issue_no": str(index),
                "prediction": "大单",
                "actual": ACTUALS[index % 4],
                "outcome": "LEGACY_RULE",
            }
            for index in range(265)
        ],
    )
    workflow = StrategyLabLiveWorkflow(source=_Source(), storage=storage)
    assert workflow.load_generated_conditions() == []
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM condition_observations WHERE condition_id='LEGACY-1'"
        ).fetchone()[0] == 265
        assert connection.execute(
            "SELECT COUNT(*) FROM generated_conditions WHERE condition_id='LEGACY-1'"
        ).fetchone()[0] == 1


def test_rule_version_changes_cache_identity(tmp_path):
    engine = StrategySearchEngine(StrategyLabStorage(tmp_path / "cache.db"))
    legacy = {"selected_groups": ["小单", "大双"]}
    v2 = {
        **legacy,
        "condition_type": DUAL_COMBINATION,
        "rule_version": STRATEGY_HIT_RULE_VERSION,
    }
    assert engine.parameter_hash(legacy) != engine.parameter_hash(v2)


def test_malformed_v2_cached_prediction_is_excluded_without_rewrite(tmp_path, monkeypatch):
    path = tmp_path / "malformed-cache.db"
    storage = StrategyLabStorage(path)
    condition = StrategyCondition(
        "V2-CACHE",
        "V2 cache",
        {
            "condition_type": DUAL_COMBINATION,
            "rule_version": STRATEGY_HIT_RULE_VERSION,
            "selected_groups": ["小单", "大双"],
        },
    )
    storage.save_generated_conditions([condition], test_period="全部历史")
    storage.rewrite_condition_observations(
        condition.condition_id,
        [
            {"issue_no": "1", "prediction": "大单", "actual": "大单", "outcome": "命中"},
            {"issue_no": "2", "prediction": "小单+大双", "actual": "大双", "outcome": "命中"},
        ],
    )
    monkeypatch.setattr(data_adapter_module, "LAB_DB_PATH", path)
    adapter = data_adapter_module.StrategyLabReadOnlyAdapter(history_source=_Source())

    records = adapter.condition_records(condition.condition_id)
    # The detail table derives the same next-issue rows as its statistics;
    # neither the valid-looking old row nor the malformed cache is its source.
    assert [row[0] for row in records] == ["4", "3", "2"]
    assert all(row[2] == "小单+大双" for row in records)
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM condition_observations WHERE condition_id=?",
            (condition.condition_id,),
        ).fetchone()[0] == 2
