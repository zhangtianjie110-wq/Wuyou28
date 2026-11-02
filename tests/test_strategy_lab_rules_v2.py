from app.auto_backtest import run_condition_backtest
from strategy_lab.conditions import StrategyConditionGenerator
from strategy_lab.rules import (
    DUAL_COMBINATION,
    DUAL_COMBINATION_MAP,
    SIZE_PARITY,
    SIZE_PARITY_MAP,
    evaluate_prediction,
    theoretical_coverage,
)


def test_dual_matrix_and_coverage():
    for prediction, covered in DUAL_COMBINATION_MAP.items():
        for actual in ("大单", "大双", "小单", "小双"):
            assert evaluate_prediction(DUAL_COMBINATION, prediction, actual) is (actual in covered)
        assert theoretical_coverage(DUAL_COMBINATION, prediction) == 50.0


def test_size_parity_matrix_and_coverage():
    for prediction, covered in SIZE_PARITY_MAP.items():
        for actual in ("大单", "大双", "小单", "小双"):
            assert evaluate_prediction(SIZE_PARITY, prediction, actual) is (actual in covered)
        assert theoretical_coverage(SIZE_PARITY, prediction) == 50.0


def test_typed_generators_only_emit_formal_predictions():
    dual = StrategyConditionGenerator().generate(100, condition_type=DUAL_COMBINATION)
    assert {tuple(item.params.get("selected_groups", ())) for item in dual if item.params.get("selected_groups")} <= {
        ("小单", "大双"), ("小双", "大单"),
    }
    assert all(item.params.get("condition_type") == DUAL_COMBINATION for item in dual)
    size = StrategyConditionGenerator().generate(100, condition_type=SIZE_PARITY)
    assert all(item.params.get("condition_type") == SIZE_PARITY for item in size)


def test_typed_backtest_uses_central_rule():
    records = [
        {"id": index, "issue_no": str(index), "source_type": "VIP",
         "big_single": 1, "big_double": 2, "small_single": 3, "small_double": 4,
         "actual_combo": actual}
        for index, actual in enumerate(("小单", "大双", "小双", "大单"), 1)
    ]
    result = run_condition_backtest(
        records,
        {"condition_type": DUAL_COMBINATION, "selected_groups": ["小单", "大双"]},
        source_type="VIP",
        min_sample_size=1,
    )
    assert result["hits"] == 2
    assert result["misses"] == 2
    assert all(item["prediction"] == "小单+大双" for item in result["details"])
    assert all(item["rule_version"] == 2 for item in result["details"])
