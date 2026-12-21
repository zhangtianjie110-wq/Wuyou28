"""Maintenance clocks and synthetic execution only; no upstream or Telegram I/O."""
import asyncio
from datetime import datetime, timedelta
from copy import deepcopy
import json

import pytest

from webapp.draw_schedule import BEIJING, draw_status, settlement_wait
from webapp.tests.test_combination_runtime import runtime


def moment(time, day='2026-11-12'):
    return datetime.fromisoformat(day+'T'+time).replace(tzinfo=BEIJING)


def latest(time='18:56:30', issue='100', day='2026-11-12'):
    return dict(nbr=issue,time=moment(time,day).strftime('%Y-%m-%d %H:%M:%S'),number='1+2+3=6',result=6,combination='小双')


@pytest.mark.parametrize('time,state', [
    ('18:59:59','normal'),('19:00:00','maintenance'),('19:29:59','maintenance'),
    ('19:30:00','resuming'),('19:39:59','resuming'),('19:40:00','normal'),('23:59:59','normal')])
def test_exact_beijing_boundaries(time,state):
    phase=draw_status(latest(),timestamp=moment(time).timestamp())
    assert phase['state']==state
    assert phase['expected']==(state!='normal')


@pytest.mark.parametrize('row',[None,{},['100'],latest('18:49:59'),latest(day='2026-11-11'),latest('19:33:00'),latest(day='2026-11-13')])
def test_schedule_does_not_mask_missing_old_future_or_resumed_data(row):
    assert not draw_status(row,timestamp=moment('19:35:00').timestamp())['expected']


@pytest.mark.parametrize('day',['2026-11-12','2027-01-12','2027-07-12'])
def test_permanent_pct_does_not_switch_to_old_winter_hours(day):
    row=latest(day=day)
    assert draw_status(row,timestamp=moment('19:15:00',day).timestamp())['expected']
    assert not draw_status(row,timestamp=moment('20:15:00',day).timestamp())['expected']


@pytest.mark.parametrize('seconds,waiting',[(90,False),(91,True),(209,True),(210,True),(270,True),(271,False),(-1,False)])
def test_normal_cycle_wait_is_neutral_but_bounded(seconds,waiting):
    phase=draw_status(latest('12:00:00'),timestamp=(moment('12:00:00')+timedelta(seconds=seconds)).timestamp())
    assert not phase['expected'] and phase['cycleWaiting']==waiting


def test_only_accepted_next_draw_gets_bounded_settlement_grace():
    order=dict(acceptance='ACCEPTED',pnl=None,issue='101',created_at=moment('18:57:00').isoformat())
    assert settlement_wait(order,latest(),timestamp=moment('19:25:00').timestamp())
    for changed in [dict(acceptance='AWAITING'),dict(acceptance='REVIEW'),dict(issue='100'),dict(created_at=moment('12:00:00').isoformat()),dict(pnl=100)]:
        assert not settlement_wait({**order,**changed},latest(),timestamp=moment('19:25:00').timestamp())
    assert not settlement_wait(order,latest(),timestamp=moment('19:40:00').timestamp())
    resumed=latest('19:33:00','101')
    assert settlement_wait(order,resumed,timestamp=moment('19:42:59').timestamp())
    assert not settlement_wait(order,resumed,timestamp=moment('19:43:00').timestamp())
    assert not settlement_wait(order,latest('19:36:30','102'),timestamp=moment('19:38:00').timestamp())


def fixed_runtime(runtime):
    runner,store,clock,_=runtime
    clock[0]=moment('18:56:30')
    runner.seed['last'][1]=latest()['time']
    for row in runner.history_seed:
        row[1]=(clock[0]+timedelta(seconds=(row[0]-100)*210)).strftime('%Y-%m-%d %H:%M:%S')
    with store.connect() as db:
        for row in runner.history_seed:db.execute('UPDATE draws SET time=? WHERE nbr=?',(row[1],str(row[0])))
    return runner,store,clock


