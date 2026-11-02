from app.auto_backtest import run_condition_backtest
from strategy_lab.conditions import COMBINATION_CODES, StrategyConditionGenerator
from strategy_lab.recommendation import recommend_condition


def test_generator_is_deterministic_and_supports_large_unique_batches():
    generator = StrategyConditionGenerator()
    first = generator.generate(500)
    second = generator.generate(500)
    assert len(first) == 500
    assert [item.to_dict() for item in first] == [item.to_dict() for item in second]
    assert len({item.condition_id for item in first}) == 500
    assert all(
        item.params.get("min_groups") == 2
        or len(item.params.get("selected_groups", ())) == 2
        for item in first
    )


def test_generator_accepts_only_formal_dual_combination_codes():
    pairs = [("SS", "BD"), ("SD", "BS")]
    results = StrategyConditionGenerator().generate(100, specified_pairs=pairs)
    selected = {
        tuple(item.params["selected_groups"])
        for item in results
        if "selected_groups" in item.params
    }
    assert (COMBINATION_CODES["SS"], COMBINATION_CODES["BD"]) in selected
    assert (COMBINATION_CODES["SD"], COMBINATION_CODES["BS"]) in selected


def test_generator_rejects_twenty_five_percent_pair():
    try:
        StrategyConditionGenerator().generate(specified_pairs=[("BD", "BS")])
    except ValueError as exc:
        assert "50%覆盖集合" in str(exc)
    else:
        raise AssertionError("non-formal dual pair must be rejected")


def test_generator_rejects_invalid_pair():
    try:
        StrategyConditionGenerator().generate(specified_pairs=[("BD", "UNKNOWN")])
    except ValueError as exc:
        assert "无效双组合" in str(exc)
    else:
        raise AssertionError("invalid pair must be rejected")


def test_first_rule_v2_batch_has_real_participation():
    records = [
        {
            "id": index,
            "issue_no": str(index),
            "source_type": "VIP",
            "big_single": 20,
            "big_double": 21,
            "small_single": 29,
            "small_double": 30,
            "actual_combo": COMBINATION_CODES["BS"],
        }
        for index in range(1, 6)
    ]
    generated = StrategyConditionGenerator().generate(10)
    results = [
        run_condition_backtest(
            records,
            condition.params,
            source_type="VIP",
            min_sample_size=1,
        )
        for condition in generated
    ]
    assert any(result["valid_samples"] > 0 for result in results)


def test_recommendation_keeps_small_samples_in_observation():
    result = recommend_condition({"condition_type": "双组合"}, 8, 7)
    assert result.label == "观察中（样本不足）"
    assert result.raw_accuracy > 80


def test_recommendation_supports_follow_and_reverse_candidates():
    follow = recommend_condition({"condition_type": "双组合"}, 100, 70)
    reverse = recommend_condition({"condition_type": "双组合"}, 100, 30)
    assert follow.label == "跟随候选"
    assert reverse.label == "反向候选"
