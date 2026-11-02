from __future__ import annotations

import pytest

from app.auto_backtest import prepare_backtest_records, convert_prediction, evaluate_condition_trigger
from strategy_lab.conditions import StrategyConditionGenerator
from strategy_lab.evaluator import StrategyEvaluator
from strategy_lab.models import StrategyCondition
from strategy_lab.tests.test_closed_loop_services import MutableHistorySource, _record, _single_condition
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.storage import StrategyLabStorage


class FullHistoryEvaluator(StrategyEvaluator):
    def _prepared_for_period(self, records, condition, period=None, excluded_issues=()):
        from strategy_lab.backtest_adapter import StrategyLabBacktestAdapter
        prepared = self._enrich_history_features(records, condition, excluded_issues)
        targets = prepare_backtest_records(records, condition.data_source)
        size = StrategyLabBacktestAdapter.period_size(period)
        if size is not None:
            targets = targets[-size:]
        allowed = {str(row['issue_no']) for row in targets}
        return [row for row in prepared if str(row['issue_no']) in allowed
                and str(row['issue_no']) not in excluded_issues]


@pytest.mark.parametrize('period', [1, 20, 100, None])
def test_shared_stateless_windows_match_full_history_with_gaps_and_exclusions(period):
    records = [_record(i, ('大单', '大双', '小单', '小双')[i % 4])
               for i in range(1, 151) if i not in {46, 140}]
    records += [{**_record(148), 'source_type': 'OTHER'},
                {**_record(149), 'is_invalid': True}]
    records.reverse()
    evaluator = StrategyEvaluator(shared_history=records)
    conditions = StrategyConditionGenerator().generate(24)
    conditions += [_single_condition()]
    conditions += [StrategyCondition('stateful', 'stateful',
                    {**_single_condition().params, 'continuous_state': 'hit', 'continuous_min': 2})]
    for condition in conditions:
        excluded = {'135', '143'}
        assert evaluator.backtest(records, condition, period=period, excluded_issues=excluded) == \
            FullHistoryEvaluator().backtest(records, condition, period=period, excluded_issues=excluded)
        enriched = FullHistoryEvaluator()._enrich_history_features(records, condition, excluded)
        expected = bool(evaluate_condition_trigger(convert_prediction(enriched[-1]), condition.params,
                         (evaluator._optional_history_filter(condition.params),)).passed)
        assert evaluator.latest_row_triggers(records, condition, excluded_issues=excluded) == expected


def test_plain_evaluator_observes_source_mutation():
    records = [_record(1), _record(2)]
    evaluator = StrategyEvaluator()
    assert len(evaluator.backtest(records, _single_condition())['details']) == 1
    records.append(_record(3))
    assert len(evaluator.backtest(records, _single_condition())['details']) == 2


def test_stateless_window_supports_iterators_and_checks_duplicates_outside_window():
    records = [_record(i) for i in range(1, 30)]
    condition = _single_condition()
    assert StrategyEvaluator().backtest(iter(records), condition, period=20) == \
        FullHistoryEvaluator().backtest(records, condition, period=20)
    assert StrategyEvaluator().latest_row_triggers(iter(records), condition)
    with pytest.raises(ValueError, match='重复'):
        StrategyEvaluator().backtest([_record(1), *records], condition, period=20)


def test_recovery_generates_current_predictions_in_one_batch(tmp_path, monkeypatch):
    storage = StrategyLabStorage(tmp_path / 'lab.db')
    condition = _single_condition()
    conditions = [StrategyCondition('one', 'one', dict(condition.params)),
                  StrategyCondition('two', 'two', {**condition.params, 'prediction': '大双'})]
    storage.save_generated_conditions(conditions, test_period=20)
    workflow = StrategyLabLiveWorkflow(MutableHistorySource([_record(1), _record(2)]), storage)
    calls = []
    original = storage.save_predictions
    def save_batch(rows):
        calls.append(len(rows))
        return original(rows)
    monkeypatch.setattr(storage, 'save_predictions', save_batch)
    assert workflow.recover_closed_loop() == {'settled': 0, 'predicted': 2}
    assert calls == [2]
    assert workflow.recover_closed_loop() == {'settled': 0, 'predicted': 0}
    assert calls == [2]


def test_cached_statistics_are_marked_stale_and_validity_changes_are_not_reused(tmp_path):
    source = MutableHistorySource([_record(i) for i in range(1, 25)])
    workflow = StrategyLabLiveWorkflow(source, StrategyLabStorage(tmp_path / 'lab.db'))
    condition = _single_condition()
    workflow.storage.save_generated_conditions([condition], test_period=20)
    workflow.statistics_for_conditions([condition], period=20)
    source.records.append(_record(25))
    cached = workflow.cached_statistics_for_conditions([condition], period=20)
    assert cached[condition.condition_id]['stale'] is True
    assert cached[condition.condition_id]['participation_count'] == 20
    with workflow.storage._connect() as connection:
        connection.execute("UPDATE condition_statistics SET source_version=source_version || ':validity:other'")
    assert workflow.cached_statistics_for_conditions([condition], period=20) == {}


def test_refresh_after_recovery_skips_duplicate_closed_loop_work():
    from types import SimpleNamespace
    from strategy_lab.phase1_page import _Phase1RefreshTask
    class RecoveryMustNotRun:
        def recover_closed_loop(self):
            raise AssertionError('duplicate recovery')
        def load_generated_conditions(self, limit):
            return []
        def cached_statistics_for_conditions(self, conditions, period):
            return {}
        source = SimpleNamespace(source_version=lambda: 'test')
        storage = SimpleNamespace(latest_prediction_records=lambda *args, **kwargs: {})
    task = _Phase1RefreshTask(SimpleNamespace(load=lambda **kwargs: {}),
                              RecoveryMustNotRun(), '最近100期', 1, recover=False)
    output, failures = [], []
    task.signals.completed.connect(lambda *args: output.append(args))
    task.signals.failed.connect(lambda *args: failures.append(args))
    task.run()
    assert not failures
    assert len(output) == 1
