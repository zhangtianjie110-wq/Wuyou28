"""Read-only catalog statistics for the current two-leg conditions."""
import asyncio
import json
import logging
import threading
from pathlib import Path

from .combination_runtime import packaged_model
from .draw_archive import archive
from .condition_universe import universe, SIGNATURE, RETIRED_NOTICE
from .catalog_history_stats import CatalogHistoryStats, HISTORY_WINDOWS

class ConditionCatalog:
    def __init__(self,store,runtime):
        self.store,self.runtime=store,runtime
        self.artifacts=Path(__file__).with_name('simulation-history-v1')
        _,self.history_model_hash=packaged_model()
        self.seed_hash=SIGNATURE
        self.by_key=universe
        self.index=None
        self.state=None
        self.report=dict(ready=False,error='开奖历史正在同步')
        self._sort_lock=threading.RLock()
        self.history_stats=CatalogHistoryStats(self)
        self.window_stats={0:self.history_stats}
        self._universe_query_cache={}
        self._universe_order_cache={}
        self.worker=None
        self.wake=asyncio.Event()
        self.lock=threading.RLock()

    def refresh(self):
        with self.lock:
            try:
                if self.index is None:
                    index = json.loads((self.artifacts/'index.json').read_bytes())
                    expected = self.history_model_hash
                    if index['first'] != 1 or index['modelHash'] != expected:
                        raise ValueError('原有组合与开奖档案不匹配')
                    archive(self.artifacts/'triples.bin', index['historyHash'], index['last'])
                    self.index = index
                with self.runtime.lock:
                    self.runtime._schema()
                    latest = self.runtime._sync_history()
                if latest[0] < self.index['last']:
                    raise ValueError('等待开奖历史同步至档案末期')
                self.state = dict(last=latest[0])
                self.report = dict(ready=True, error=None, lastIssue=latest[0])
            except Exception as error:
                if not isinstance(error, ValueError):
                    logging.getLogger(__name__).exception('Condition archive refresh failed')
                self.report = dict(ready=False, error=str(error) if isinstance(error, ValueError)
                                   else '条件历史加载失败，请检查开奖档案和服务日志')
            self._warm_statistics()
            return self.report

    def _warm_statistics(self):
        with self._sort_lock:
            engines = tuple(self.window_stats.values())
        for engine in engines:
            engine.request()


    def summary(self):
        return dict(self.report,ready=True,error=None,analysisOnly=True,
            simulation=dict(ready=True,state='rules-unconfigured',last=None,target=None,lag=None,error=None),
            catalog=universe.metadata(),plans=[],defaultPlan=None,conditionCount=len(self.by_key),
            historyReplay=False,recordNote=RETIRED_NOTICE)

    def _item(self,config,*args,**kwargs):
        return dict(config,cap=None,executable=False,executionError='未配置入场规则',plan=None,
            planName=None,phase='unconfigured',attempts=0,stopRule=None,settledAccuracy=None,
            accuracy=None,sessions=0,successes=0,failures=0,historicalPerformance=None,
            simulation=dict(ready=True,state='rules-unconfigured'))

    def conditions(self,*,page=1,filter='all',favorites=(),sort='omission',direction='desc',
                   active_only=False,search='',category='all',odds_band='all',sum_value=None,tail_value=None,criteria=None,window=0):
        if page<1 or filter not in ('all','active','favorites') or direction not in ('asc','desc'):
            raise ValueError('条件列表参数无效')
        if sort not in ('','odds','omission','average','appearances','share','previous','current'):
            raise ValueError('旧触发排序已停用，请使用条件统计排序')
        for value,maximum in ((sum_value,27),(tail_value,9)):
            if value is not None and (type(value) is not int or not 0<=value<=maximum):
                raise ValueError('筛选号码无效')
        if window not in HISTORY_WINDOWS:raise ValueError('统计期数无效')
        return self._universe_page(page,filter,favorites,sort,direction,active_only,search,category,odds_band,sum_value,tail_value,criteria,window)

    def _universe_page(self,page,filter,favorites,sort,direction,active_only,search,category,odds_band='all',sum_value=None,tail_value=None,criteria=None,window=0):
        if category not in ('all','sum','tail'):raise ValueError('仅支持和值和尾数分类')
        bands={'all':None,'1300-3000':(1300,3000),'3500-6000':(3500,6000),
               '6500-9000':(6500,9000),'10000-14000':(10000,14000),
               '15000-18000':(15000,18000)}
        if odds_band not in bands:raise ValueError('赔率范围无效')
        if not universe:
            return dict(self.report,ready=True,error=None,items=[],total=0,page=page,pageSize=25,
                        category=category,categories=[],activeOnly=active_only,
                        counts=dict(total=0,active=0,favorites=0),retired=True,recordNote=RETIRED_NOTICE)
        saved=[k for k in set(favorites) if k in universe]
        selected=None
        if search:
            term=search.strip().upper()
            selected=[k for k,c in universe.items() if term in (k+' '+c['number']+' '+c.get('sourceNumber','')+' '+c['label']).upper()]
        if filter=='favorites':selected=[k for k in (selected if selected is not None else saved) if k in saved]
        if active_only or filter=='active':selected=[]
        cacheable=filter=='all' and not active_only and not search
        query_key=(category,odds_band,sort,direction,sum_value,tail_value)
        with self._sort_lock:
            configs=self._universe_query_cache.get(query_key) if cacheable else None
        if configs is None:
            configs=[universe[k] for k in (selected if selected is not None else universe)
                     if category=='all' or universe[k]['family']==category]
            for kind,value in (('sum',sum_value),('tail',tail_value)):
                if value is not None:
                    configs=[c for c in configs if any(t==kind and int(n)==value for t,n in zip(c['types'],c['seq']))]
            bounds=bands[odds_band]
            if bounds:
                low,high=bounds
                configs=[c for c in configs if low <= c['odds'] < high]
            configs.sort(key=lambda c:c['number'])
            if sort=='odds':
                configs.sort(key=lambda c:c['odds'],reverse=direction=='desc')
            if cacheable:
                with self._sort_lock:
                    self._universe_query_cache[query_key]=tuple(configs)
                    if len(self._universe_query_cache)>16:
                        self._universe_query_cache.pop(next(iter(self._universe_query_cache)))
        report=dict(self.report,ready=True,error=None,analysisOnly=True)
        with self._sort_lock:
            if window not in self.window_stats:
                self.window_stats[window]=CatalogHistoryStats(self,window)
            engine=self.window_stats[window]
        statistics=engine.request()
        blocker=self.store.history_blocker()
        analysis=getattr(self.runtime,'analysis_status',lambda:{})()
        historical=bool(analysis.get('historicalOnly')) and not blocker
        with engine.lock:
            statistics_signature=engine.signature
            statistics_generation=engine.generation
            if (statistics is not None and (statistics is not engine.snapshot or
                    statistics_signature is None or
                    str(statistics_signature[1])!=str(analysis.get('historyThrough',getattr(self.runtime,'history_version',None))))):
                statistics=None
        if statistics is not None and criteria is not None:
            statistics=engine.with_multiple(statistics,criteria[5])
        report.update(statisticsReady=statistics is not None,
                      historyReady=bool(self.report.get('ready')) and not blocker and not getattr(self.runtime,'history_error',None),
                      historyError=blocker or self.report.get('error') or getattr(self.runtime,'history_error',None),
                      statisticsFirst=statistics_signature[0] if statistics is not None else None,
                      statisticsLast=statistics_signature[1] if statistics is not None else None)
        report.update(historicalOnly=historical,historyWarning=analysis.get('historyWarning') if historical else None,
                      historyThrough=analysis.get('historyThrough'),currentOmissionReady=not historical and statistics is not None)
        field={'average':'averageOmission','appearances':'appearanceCount','omission':'currentOmission',
               'share':'intervalShare','previous':'previousMultiple','current':'currentMultiple'}.get(sort)
        order_cache_key=None
        if sort=='omission':
            report.update(omissionReady=statistics is not None,omissionSyncing=statistics is None)
        if cacheable and statistics is not None:
            order_cache_key=(query_key,window,statistics_generation,tuple(statistics_signature),
                             tuple(criteria) if criteria is not None else None,historical)
        with self._sort_lock:
            ordered=self._universe_order_cache.get(order_cache_key) if order_cache_key else None
        if ordered is not None:
            configs,equal=ordered
        else:
            if field and statistics is not None:
                configs=list(configs)
                if sort=='omission':
                    configs.sort(key=lambda c:statistics[c['key']][field],reverse=direction=='desc')
                else:
                    known=[c for c in configs if statistics[c['key']][field] is not None]
                    unknown=[c for c in configs if statistics[c['key']][field] is None]
                    known.sort(key=lambda c:statistics[c['key']][field],reverse=direction=='desc')
                    configs=known+unknown
            values=([c['odds'] for c in configs] if sort=='odds' else
                    [statistics[c['key']][field] for c in configs] if field and statistics is not None else [])
            equal=bool(values) and all(v is not None and v==values[0] for v in values)
            if criteria is not None:
                low, high, share, previous, current, multiple = criteria
                configs = [c for c in configs if low <= c['odds'] <= high]
                if statistics is None or historical:
                    configs = []
                else:
                    configs = [c for c in configs if all(statistics[c['key']].get(field) is not None and statistics[c['key']][field] >= minimum
                        for field, minimum in (('intervalShare',share),('previousMultiple',previous),('currentMultiple',current)))]
            if order_cache_key is not None:
                with self._sort_lock:
                    # Only shared reference conditions are cached, never account
                    # favorites, permissions or mutable response dictionaries.
                    self._universe_order_cache[order_cache_key]=(tuple(configs),equal)
                    if len(self._universe_order_cache)>16:
                        self._universe_order_cache.pop(next(iter(self._universe_order_cache)))
        # No trigger snapshot is required to render the reference-condition list.
        sort_ready=not field or statistics is not None
        total=len(configs);configs=configs[(page-1)*25:page*25]
        items=[dict(self._item(c),saved=c['key'] in saved) for c in configs]
        for item in items:
            item.update(statistics[item['key']] if statistics is not None else
                        dict(averageOmission=None,appearanceCount=None))
        if historical:
            for item in items:
                item['historicalOmission']=statistics[item['key']]['currentOmission'] if statistics is not None else None
                item['currentOmission']=None
        return dict(report,items=items,total=total,page=page,pageSize=25,category=category,
                    omissionSort=sort=='omission',sortReady=sort_ready,sortValuesEqual=equal,
                    query=dict(page=page,filter=filter,category=category,odds_band=odds_band,sort=sort,direction=direction,
                               sum_value=sum_value,tail_value=tail_value,window=window),
                    categories=universe.metadata()['categories'],activeOnly=active_only,
                    counts=dict(total=len(universe),active=0,favorites=len(saved)))


    def condition(self,key,count=100,through=None):
        if key not in self.by_key:raise ValueError('组合不存在')
        if count not in (50,100,200,500,1000,0):raise ValueError('最近出现次数无效')
        item=self._item(self.by_key[key])
        return dict(item,items=[item],recordNote='仅统计条件出现与遗漏，未配置入场和止损规则。')

    async def start(self):
        self.worker=asyncio.create_task(self._loop(),name='condition-history-statistics')

    async def _loop(self):
        while True:
            self.wake.clear()
            await asyncio.to_thread(self.refresh)
            index = getattr(self.runtime, 'occurrence_index', None)
            if index is not None and index.sync_job is not None:
                try:
                    await asyncio.shield(asyncio.wrap_future(index.sync_job))
                    await asyncio.to_thread(self._warm_statistics)
                except Exception:
                    logging.getLogger(__name__).exception('Condition statistics source sync failed')
            try:await asyncio.wait_for(self.wake.wait(),timeout=15)
            except asyncio.TimeoutError:pass

    async def close(self):
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker,return_exceptions=True)
        # Drain any already-running refresh before closing its statistics owner.
        await asyncio.to_thread(self._drain)
        for engine in self.window_stats.values():
            await asyncio.to_thread(engine.close)

    def _drain(self):
        with self.lock:pass
