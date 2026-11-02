from itertools import product
import random

from app.auto_backtest import convert_prediction, evaluate_condition_trigger
from strategy_lab import conditions as generator
from strategy_lab.evaluator import StrategyEvaluator
from strategy_lab.tests.test_closed_loop_services import _record


def test_compressed_grid_preserves_all_distinct_canonical_trigger_masks(monkeypatch):
    monkeypatch.setattr(generator, "MINIMUM_RANGES", ((8, 25), (10, 25), (12, 18), (18, 24)))
    monkeypatch.setattr(generator, "LOWEST_DIFFERENCES", (0, 4, 10, 16))
    monkeypatch.setattr(generator, "SPREAD_LIMITS", (10, 20, 40))
    rng = random.Random(2047)
    records = [_record(i) for i in range(1, 102)]
    for record in records:
        cuts = sorted(rng.sample(range(1, 100), 3))
        record.update(zip(("big_single", "big_double", "small_single", "small_double"),
                          (cuts[0], cuts[1]-cuts[0], cuts[2]-cuts[1], 100-cuts[2])))
    rows = [convert_prediction(row) for row in StrategyEvaluator.target_records(records)]
    settled = (1 << (len(rows)-1))-1

    def mask(values):
        minimum, difference, spread, tie, relation = values
        params = {"min_value_min": minimum[0], "min_value_max": minimum[1],
                  "lowest_two_diff_min": 0, "lowest_two_diff_max": difference,
                  "max_min_diff_min": 0, "max_min_diff_max": spread,
                  "allow_tie": tie, "rank_relations": relation}
        return sum(1 << i for i, row in enumerate(rows) if evaluate_condition_trigger(row, params).passed)

    exhaustive = {m for values in product(generator.MINIMUM_RANGES, generator.LOWEST_DIFFERENCES,
        generator.SPREAD_LIMITS, (False, True), generator.RANK_RELATIONS) if (m := mask(values)) & settled}
    compact = [mask(values) for values in generator.behavior_parameter_grid(records)]
    assert set(compact) == exhaustive
    assert len(compact) == len(set(compact))
