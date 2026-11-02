from types import SimpleNamespace

import pytest

from maintenance.rebuild_dual_conditions_20261102 import history_digest, replace_population
from strategy_lab.conditions import StrategyConditionGenerator
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.models import StrategyCondition
from strategy_lab.prediction_integrity import statistics_source_version
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.tests.test_closed_loop_services import _record


def setup(storage):
    old = [StrategyCondition(f"old-{i}", f"old {i}", {
        "condition_type": "DUAL_COMBINATION", "rule_version": 2,
        "min_value_min": i, "min_value_max": 100,
    }) for i in range(2)]
    retained = StrategyCondition("retained", "retained", {
        "condition_type": "SIZE_PARITY", "rule_version": 2,
    })
    storage.save_generated_conditions(old + [retained], test_period="最近100期")
    source = SimpleNamespace(backtest_records=lambda: [_record(i) for i in range(1, 102)],
                             source_version=lambda: "frozen")
    workflow = StrategyLabLiveWorkflow(source, storage)
    workflow.predict_many(old)
    new = StrategyConditionGenerator().generate(2, condition_type="DUAL_COMBINATION", ranked_predictions=True)
    with storage._connect() as c:
        version = statistics_source_version(c, "")
    return old, retained, new, version


def test_replacement_archives_old_definitions_preserves_forecasts_and_other_conditions(tmp_path):
    storage = StrategyLabStorage(tmp_path / "lab.db")
    old, retained, new, validity = setup(storage)
    with storage._connect() as c:
        before = history_digest(c, [item.condition_id for item in old])
    result = replace_population(storage, old, new,
        population_version=storage.generated_population_version(), validity_version=validity)
    assert result == before
    active = {item["condition_id"]: item for item in storage.list_generated_conditions()}
    assert set(active) == {retained.condition_id, *(item.condition_id for item in new)}
    assert active[retained.condition_id]["condition_params"] == retained.params
    assert storage.retired_condition_ids() == {item.condition_id for item in old}
    with storage._connect() as c:
        assert history_digest(c, [item.condition_id for item in old]) == before
        for item in old:
            assert c.execute("SELECT condition_params FROM generated_conditions WHERE condition_id=?", (item.condition_id,)).fetchone()
    assert not storage.list_pending_predictions()


def test_duplicate_replacement_rolls_back_the_entire_population_change(tmp_path):
    storage = StrategyLabStorage(tmp_path / "lab.db")
    old, retained, new, validity = setup(storage)
    bad = [new[0], StrategyCondition("duplicate-rule-new-id", "duplicate", dict(new[0].params))]
    version = storage.generated_population_version()
    with pytest.raises(ValueError, match="Duplicate replacement rule"):
        replace_population(storage, old, bad, population_version=version, validity_version=validity)
    assert storage.generated_population_version() == version
    assert not storage.retired_condition_ids()
    with storage._connect() as c:
        assert not c.execute("SELECT 1 FROM generated_conditions WHERE condition_id=?", (new[0].condition_id,)).fetchone()


def test_concurrent_population_change_stops_replacement(tmp_path):
    storage = StrategyLabStorage(tmp_path / "lab.db")
    old, retained, new, validity = setup(storage)
    version = storage.generated_population_version()
    storage.soft_delete_condition(retained.condition_id)
    with pytest.raises(ValueError, match="population changed"):
        replace_population(storage, old, new, population_version=version, validity_version=validity)
    assert not storage.retired_condition_ids()
