"""A provider gap suspends live decisions, not verified earlier analysis."""
import asyncio
from contextlib import contextmanager

import pytest

from webapp.combination_occurrences import OccurrenceIndex
from webapp.combination_runtime import CombinationRuntime, HistoryGap
from webapp.condition_catalog import ConditionCatalog
from webapp.condition_universe import universe
from webapp.store import WebStore
from .test_history_recovery import draw as history_draw
from .test_website import site, login


FIRST, CUTOFF, LATEST = 3512379, 3512394, 3512414
KEY = 'sum,sum:3|6'


def draw(issue):
    # Alternating sums exercise actual two-leg hits at each even issue.
    return dict(history_draw(issue),number='0+1+2=3' if issue%2 else '1+2+3=6',
                combination='小单' if issue%2 else '小双')


@contextmanager
def analysis(store):
    runtime=CombinationRuntime(store,seed=dict(routes=[dict(config=universe[KEY])]),
        history_seed=[[FIRST,draw(FIRST)['time'],'0+1+2',3]])
    index=OccurrenceIndex(runtime);index.configs=universe;runtime.occurrence_index=index
    catalog=ConditionCatalog(store,runtime);catalog.index=dict(last=FIRST)
    try:
        runtime.refresh();index.sync_source();catalog.history_stats._scan();catalog.refresh()
        yield runtime,index,catalog
    finally:
        catalog.history_stats.close();asyncio.run(runtime.close())


def source(store, through=CUTOFF, latest=LATEST):
    rows=[draw(i) for i in range(FIRST,through+1)]
    if latest>through:rows.append(draw(latest))
    store.save_draws(rows)


@pytest.mark.parametrize('restart',[False,True])
def test_gap_shows_exact_prefix_statistics_and_chart_but_keeps_live_blocked(tmp_path,restart):
    store=WebStore(tmp_path/'actual');source(store)
    with store.connect() as db:
        original=[tuple(r) for r in db.execute('SELECT * FROM draws ORDER BY nbr')]
    if restart:
        with analysis(store) as (runtime,index,catalog):
            assert catalog.conditions(filter='favorites',favorites=[KEY])['statisticsReady']
        store=WebStore(tmp_path/'actual')
    with analysis(store) as (runtime,index,catalog):
        result=catalog.conditions(filter='favorites',favorites=[KEY])
        chart=index.request(KEY,0,window=0,compact=True)
        assert result['statisticsReady'] and result['historicalOnly']
        assert not result['historyReady'] and not result['currentOmissionReady']
        assert result['statisticsLast']==result['historyThrough']==CUTOFF
        assert str(CUTOFF) in result['historyWarning']
        assert result['items'][0]['appearanceCount']==(CUTOFF-FIRST+1)//2
        assert result['items'][0]['currentOmission'] is None
        assert result['items'][0]['historicalOmission']==0
        assert chart['ready'] and chart['historicalOnly'] and not chart['liveReady']
        assert chart['last'][0]==CUTOFF and chart['total']==(CUTOFF-FIRST+1)//2
        assert runtime.history()['error'] and not runtime.report['ready'] and not catalog.report['ready']
        with pytest.raises(HistoryGap):runtime._sync_history()
        with store.connect() as db:
            assert db.execute('SELECT max(issue) FROM combination_history').fetchone()[0]==CUTOFF
            assert db.execute('SELECT max(issue) FROM occurrence_draws').fetchone()[0]==CUTOFF
            assert [tuple(r) for r in db.execute('SELECT * FROM draws ORDER BY nbr')]==original
        fresh=WebStore(tmp_path/'clean');source(fresh,latest=CUTOFF)
        with analysis(fresh) as (_,fresh_index,fresh_catalog):
            fresh_index.build(universe[KEY])
            assert catalog.history_stats.snapshot==fresh_catalog.history_stats.snapshot
            assert index.compact_result(universe[KEY],0,1)==fresh_index.compact_result(universe[KEY],0,1)


def test_partial_then_full_recovery_advances_prefix_and_restores_current_mode(tmp_path):
    store=WebStore(tmp_path);source(store)
    with analysis(store) as (runtime,index,catalog):
        store.save_draws([draw(CUTOFF+1),draw(CUTOFF+2)])
        runtime.refresh();index.sync_source();catalog.history_stats._scan();catalog.refresh()
        partial=catalog.conditions(filter='favorites',favorites=[KEY])
        assert partial['historicalOnly'] and partial['statisticsLast']==CUTOFF+2
        assert not partial['historyReady'] and not runtime.report['ready']
        store.save_draws([draw(i) for i in range(CUTOFF+3,LATEST)])
        runtime.refresh();index.sync_source();catalog.history_stats._scan();catalog.refresh()
        current=catalog.conditions(filter='favorites',favorites=[KEY])
        assert current['statisticsReady'] and current['historyReady'] and not current['historicalOnly']
        assert current['historyWarning'] is None and current['statisticsLast']==LATEST
        assert current['items'][0]['currentOmission']==0
        assert current['items'][0]['appearanceCount']==(LATEST-FIRST+1)//2
        chart=index.request(KEY,0,window=0,compact=True)
        assert not chart['historicalOnly'] and chart['liveReady'] and chart['last'][0]==LATEST


def test_conflicting_draw_still_hides_historical_results_immediately(tmp_path):
    store=WebStore(tmp_path);source(store)
    with analysis(store) as (runtime,index,catalog):
        assert catalog.conditions(filter='favorites',favorites=[KEY])['statisticsReady']
        with pytest.raises(ValueError):
            store.save_draws([dict(draw(CUTOFF),number='2+2+3=7',combination='小单')])
        blocked=catalog.conditions(filter='favorites',favorites=[KEY])
        assert not blocked['statisticsReady'] and not blocked['historicalOnly']
        assert blocked['items'][0]['appearanceCount'] is None
        with pytest.raises(ValueError,match='冲突'):index.request(KEY,0,window=0,compact=True)
        runtime.refresh()
        assert not runtime.analysis_status()['historicalOnly']


def test_concurrent_prefix_publication_never_labels_old_counters_with_new_cutoff(tmp_path,monkeypatch):
    store=WebStore(tmp_path);source(store)
    with analysis(store) as (runtime,index,catalog):
        old=catalog.history_stats.snapshot
        def racing_request():
            store.save_draws([draw(CUTOFF+1)])
            runtime.refresh();index.sync_source();catalog.history_stats._scan()
            return old
        monkeypatch.setattr(catalog.history_stats,'request',racing_request)
        result=catalog.conditions(filter='favorites',favorites=[KEY])
        assert result['historyThrough']==CUTOFF+1
        assert not result['statisticsReady'] and result['statisticsLast'] is None
        assert result['items'][0]['appearanceCount'] is None


def test_unclassified_errors_and_source_revisions_cannot_use_gap_fallback(tmp_path):
    store=WebStore(tmp_path);source(store)
    with analysis(store) as (runtime,index,catalog):
        runtime.history_error='发生非缺期错误'
        assert not runtime.analysis_status()['historicalOnly']
        assert catalog.history_stats.request() is None
        with pytest.raises(ValueError,match='非缺期'):index.request(KEY,0,window=0,compact=True)
        # Simulate a source revision that bypassed normal protected ingestion.
        with store.connect() as db:db.execute("UPDATE draws SET time='2026-11-29 13:00:00' WHERE nbr=?",(str(CUTOFF),))
        runtime.refresh()
        assert '修订' in runtime.history_error and not runtime.analysis_status()['historicalOnly']
        assert catalog.history_stats.request() is None


def test_real_api_exposes_cutoff_without_mutating_orders(site):
    app,client=site;login(client)
    store=app.state.store;source(store)
    runtime=app.state.combination_runtime
    runtime.seed=dict(routes=[dict(config=universe[KEY])])
    runtime.history_seed=[[FIRST,draw(FIRST)['time'],'0+1+2',3]]
    runtime.occurrence_index=OccurrenceIndex(runtime)
    runtime.occurrence_index.configs=universe
    catalog=app.state.auto_simulation;catalog.index=dict(last=FIRST)
    runtime.refresh();runtime.occurrence_index.sync_source();catalog.history_stats._scan();catalog.refresh()
    runtime.occurrence_index.build(universe[KEY])
    with store.connect() as db:
        protected={name:[tuple(r) for r in db.execute('SELECT * FROM '+name)]
                   for name in ('tasks','web_task_runs','web_task_orders','task_records')}
    response=client.get('/api/auto-simulation/conditions?filter=favorites')
    assert response.status_code==200 and response.json()['historicalOnly']
    response=client.get('/combination/occurrences.json',params=dict(key=KEY,limit=0,window=0,compact=1))
    assert response.status_code==200 and response.json()['historyThrough']==CUTOFF
    assert response.json()['ready'] and response.json()['historicalOnly']
    assert not response.json()['liveReady']
    with store.connect() as db:
        for name,rows in protected.items():assert [tuple(r) for r in db.execute('SELECT * FROM '+name)]==rows


def test_gap_fallback_does_not_relax_full_archive_origin_or_internal_continuity(tmp_path):
    class FullRuntime(CombinationRuntime):
        @property
        def requires_full_occurrence_history(self):return True
    store=WebStore(tmp_path);source(store)
    runtime=FullRuntime(store,seed=dict(routes=[dict(config=universe[KEY])]),
        history_seed=[[FIRST,draw(FIRST)['time'],'0+1+2',3]])
    index=OccurrenceIndex(runtime);runtime.occurrence_index=index
    try:
        runtime.refresh()
        assert runtime.analysis_status()['historicalOnly']
        with pytest.raises(ValueError,match='第 1 期'):index.sync_source()
        # A damaged disposable prefix is not an excuse to bridge unknown rows.
        with store.connect() as db:db.execute('DELETE FROM combination_history WHERE issue=?',(CUTOFF-1,))
        with pytest.raises(ValueError,match='缺期'):runtime.history_for_analysis()
    finally:asyncio.run(runtime.close())
