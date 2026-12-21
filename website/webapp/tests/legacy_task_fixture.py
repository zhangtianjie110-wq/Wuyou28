"""Construct historical ledger fixtures; never shipped or reachable by HTTP."""
from decimal import Decimal, ROUND_HALF_UP, ROUND_FLOOR
from functools import lru_cache
import json
import time
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from app.simflight.modes import PAN, odds_for, validate_legs, PAYOUT_LIMIT
from webapp import simulation_pricing, tail_pricing
from webapp.combination_execution import registry, markets, progress, check_paths, attempt_limit


class CombinationSettings(BaseModel):
    model_config=ConfigDict(extra='forbid')
    key:str=Field(max_length=200)
    amount:int=Field(default=1,ge=1,strict=True)
    entry:Literal['immediate']='immediate'
    signal_plan:None=None
    profit:float|None=Field(default=None,gt=0,le=100000000,allow_inf_nan=False)
    loss:float|None=Field(default=None,gt=0,le=100000000,allow_inf_nan=False)
    execution_window:None=None
    bet_limit:int|None=Field(default=None,ge=1,le=1000000,strict=True)
    budget_mode:Literal['legacy','principal','unlimited']='legacy'

    @model_validator(mode='before')
    @classmethod
    def legacy_settings(cls,value):
        # Old saved tasks and older browser tabs may still submit this retired
        # field. Accept it for compatibility without preserving an active cap.
        if isinstance(value,dict):return {key:item for key,item in value.items() if key not in ('rounds','_simulation_rule')}
        return value

    @model_validator(mode='after')
    def valid(self):
        items=markets(self.key)
        if self.entry=='immediate':
            from webapp.condition_universe import active_configurations
            if self.key not in active_configurations():raise ValueError('条件已移除，请从条件中心重新选择')
            if self.signal_plan is not None:raise ValueError('网页模拟不使用触发规则')
            if self.loss is not None and not self.loss.is_integer():raise ValueError('止损金额须为整数元')
            self.budget_mode='unlimited';self.bet_limit=None;self.profit=None
        (tail_pricing if any(item.startswith('tail') for item in items) else simulation_pricing).project(items,self.amount)
        for value in (self.profit,self.loss):
            if value is not None and Decimal(str(value))*100!=(Decimal(str(value))*100).to_integral_value():raise ValueError('止盈止损最多保留两位小数')
        return self


def settings_data(value):
    config=CombinationSettings(**value).model_dump()
    rule=tail_pricing.MIXED_RULE if 'tail' in config['key'].split(':')[0].split(',') else simulation_pricing.RULE
    config['_simulation_rule']=rule
    return dict(combination=config,odds_mode=rule,execution_window=config['execution_window'],message_order='content_first',draw_progression=True)


def save_task(store,config, *, identity=None, name=None, create_only=False):
    settings=settings_data(config);key=settings['combination']['key']
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        existing=None
        rows=db.execute("SELECT t.id,c.value FROM tasks t JOIN config c ON c.key='task_config:'||t.id WHERE t.state!='deleted'").fetchall()
        combos=0
        for row in rows:
            saved=json.loads(row['value']).get('combination')
            if saved:
                combos+=1
                if saved.get('key')==key:existing=row['id']
        # An explicit editor must never silently save a different task through
        # the legacy key-based upsert. Validate before touching runs or settings.
        if identity is not None and existing != identity:
            raise ValueError('任务已移除或条件已改变，请重新打开任务')
        if create_only and existing is not None:
            raise ValueError('该条件已有任务，请从任务列表打开并编辑')
        if existing is not None:
            identity=existing
            run=db.execute('SELECT * FROM web_task_runs WHERE task_id=? AND armed=1',(identity,)).fetchone()
            if run:
                from webapp.draw_execution import order_select
                orders=[dict(row) for row in db.execute(order_select()+"WHERE run_id=? AND delivery!='NOT_SENT' ORDER BY id",(run['run_id'],))]
                frozen=json.loads(run['settings']);current=frozen['combination']
                state=progress(current,orders)
                # Preserve the stake and interpretation of every existing round.
                # An outstanding first leg and a refund also belong to that round.
                boundary=state['rounds']+int(bool(state['wait'] or state['leg'] or state.get('last_outcome')=='REFUND'))
                changes=[item for item in current.get('_amount_changes',[]) if item['round']<boundary]
                changes.append(dict(round=boundary,amount=config['amount']))
                current['_amount_changes']=changes
                current.update(profit=config.get('profit'),loss=config.get('loss'))
                # A redesigned editor must not remove a legacy run's safety cap.
                # Budget mode and its frozen limits only change on explicit start.
                if config.get('budget_mode','legacy')==current.get('budget_mode','legacy'):
                    current['bet_limit']=config.get('bet_limit')
                db.execute('UPDATE web_task_runs SET settings=? WHERE task_id=? AND run_id=?',
                           (json.dumps(frozen),identity,run['run_id']))
        else:
            if combos>=50:raise ValueError('组合任务最多保存50个')
            identity=db.execute("INSERT INTO tasks(algorithm_id,name,min_rate,window,state,created) VALUES(NULL,?,0,20,'paused',?)",(registry()[key],time.time())).lastrowid
        db.execute('INSERT OR REPLACE INTO config(key,value) VALUES(?,?)',('task_config:'+str(identity),json.dumps(settings)))
        if name is not None:
            db.execute('UPDATE tasks SET name=? WHERE id=?',(name,identity))
        state=db.execute('SELECT state FROM tasks WHERE id=?',(identity,)).fetchone()[0]
    return {'id':identity,'state':state}

