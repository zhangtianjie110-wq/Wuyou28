"""Independent evidence: causality, gap handling, immutable captures and API gates."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from webapp.local_algorithms import BY_ID, RULES, detail, listing, predict
from webapp.store import WebStore
from .test_website import site, login
from .test_accounts import register
from .vip_support import grant_vip


NOW = datetime(2026, 11, 11, 12, 0, tzinfo=timezone.utc)


def draw(issue, balls=(1, 2, 3), stamp=None):
    total = sum(balls)
    stamp = stamp or NOW-timedelta(seconds=(121-issue)*210)
    return dict(nbr=str(issue), time=stamp.astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S'),
                number='+'.join(map(str, balls))+'='+str(total),
                combination=('大' if total >= 14 else '小')+('单' if total % 2 else '双'), result=total)


def populate(store):
    store.save_draws([draw(n, (1, 2, 3) if n % 2 else (8, 7, 6)) for n in range(101, 122)])


def test_rules_no_future_leak_gaps_and_tie(tmp_path):
    store = WebStore(tmp_path)
    populate(store)
    before = detail(store, 'big_small-follow-1', limit=100)
    assert before['summary']['total'] == 20
    assert before['summary']['wins'] == 0
    assert before['summary']['max_loss'] == 20
    assert before['items'][0]['prediction'] == '大'
    store.save_draws([draw(122, (9, 9, 9))])
    anchored = detail(store, 'big_small-follow-1', limit=100, end_issue=121)
    assert anchored == before
    assert len(RULES) == len(BY_ID) == 16
    with store.connect() as db:
        db.execute("DELETE FROM draws WHERE nbr='110'")
    broken = detail(store, 'big_small-majority-20', limit=100)
    assert broken['summary']['total'] == 0
    rows = [draw(n, (1, 2, 3) if n % 2 else (8, 7, 6)) for n in range(101, 121)]
    assert predict(BY_ID['big_small-majority-20'], rows) == '大'
    assert predict(BY_ID['big_small-minority-20'], rows) == '小'
    assert predict(BY_ID['ball-span-size'], [draw(1, (0, 5, 2))]) == '大'
    assert predict(BY_ID['ball-sum-parity'], [draw(1, (0, 5, 3))]) == '单'


def test_first_capture_survives_restart_settles_and_preserves_conflicts(tmp_path):
    store = WebStore(tmp_path)
    populate(store)
    payload = dict(countdown='03:00', data=[draw(121)])
    assert store.capture_local_forecasts(payload, now=NOW+timedelta(seconds=20)) == 16
    assert store.capture_local_forecasts(payload, now=NOW+timedelta(seconds=30)) == 0
    row = detail(store, 'big_small-follow-1', mode='observed')['items'][0]
    assert row['nbr'] == '122' and row['hit'] is None
    assert row['captured_at'] == (NOW+timedelta(seconds=20)).isoformat()
    assert row['inputs'][-1]['nbr'] == '121'
    store = WebStore(tmp_path)
    store.save_draws([draw(122)])
    settled = detail(store, 'big_small-follow-1', mode='observed')
    assert settled['summary']['wins'] == 1 and settled['summary']['total'] == 1
    with pytest.raises(ValueError,match='122'):
        store.save_draws([draw(122, (9, 9, 9))])
    conflict = detail(store, 'big_small-follow-1', mode='observed')
    assert conflict == settled  # Rejected correction cannot rewrite a captured forecast.
    assert conflict['items'][0]['number'] == draw(122)['number']


@pytest.mark.parametrize('countdown,elapsed', [('00:00',20), ('00:15',20), ('bad',20), ('05:00',20), ('03:00',301), ('03:00',-1)])
def test_stale_or_near_draw_cannot_capture(tmp_path, countdown, elapsed):
    store = WebStore(tmp_path)
    populate(store)
    assert store.capture_local_forecasts(dict(countdown=countdown, data=[draw(121)]),
                                         now=NOW+timedelta(seconds=elapsed)) == 0


def test_import_replay_cannot_backfill_and_late_evidence_excluded(tmp_path):
    store = WebStore(tmp_path)
    populate(store)
    assert listing(store)['items'][0]['observed']['total'] == 0
    assert detail(store, 'big_small-follow-1', mode='observed')['items'] == []
    payload = dict(countdown='03:00', data=[draw(121)])
    store.capture_local_forecasts(payload, now=NOW+timedelta(seconds=20))
    # A delayed feed reveals that the target actually opened before capture.
    store.save_draws([draw(122, stamp=NOW+timedelta(seconds=10))])
    observed = detail(store, 'big_small-follow-1', mode='observed')
    assert observed['summary']['invalid'] == 1 and observed['summary']['total'] == 0




def test_live_service_capture_only_single_latest_fetch(tmp_path):
    import asyncio
    from app.yu28 import parse_latest_response
    from webapp.service import RainService
    from webapp.vault import MemoryVault
    from .samples import KEY

    async def scenario():
        stamp = datetime.now(timezone.utc)-timedelta(seconds=20)
        class Client:
            def __init__(self, key):
                pass

            def fetch_text_trend(self, limit=1):
                rows = [draw(n,stamp=stamp-timedelta(seconds=(121-n)*210))
                        for n in range(max(101,122-limit),122)]
                return dict(countdown='03:00',data=[parse_latest_response(
                    {'countdown':'03:00','data':[row]}) for row in reversed(rows)])

            fetch_draw_by_issue = fetch_text_trend
            fetch_keno = fetch_daily_stats = fetch_omission = fetch_long_dragon = fetch_hall = fetch_algorithm = fetch_text_trend

            def close(self):
                pass

        store = WebStore(tmp_path)
        worker = RainService(store,MemoryVault(KEY),client_factory=Client)
        try:
            worker._call('kj',{'limit':100})
            assert detail(store,'big_small-follow-1',mode='observed')['count'] == 0
            worker.legacy_polling=False
            worker._call('kj',{'limit':1})
            assert detail(store,'big_small-follow-1',mode='observed')['count'] == 0
            assert store.draws(page_size=1)['items'][0]['nbr']=='121'
            worker.legacy_polling=True
            worker._call('kj',{'limit':1})
            assert detail(store,'big_small-follow-1',mode='observed')['count'] == 1
            assert len([r for r in listing(store)['items'] if r['forecast']]) == 16
            with store.connect() as db:
                preserved = list(db.execute('SELECT * FROM local_forecasts ORDER BY rowid'))
            worker.legacy_polling=False
            worker._call('kj',{'limit':1})
            assert detail(store,'big_small-follow-1',mode='observed')['count'] == 1
            with store.connect() as db:
                assert list(db.execute('SELECT * FROM local_forecasts ORDER BY rowid')) == preserved
        finally:
            await worker.close()
    asyncio.run(scenario())


def test_card_observed_window_matches_detail(tmp_path):
    store=WebStore(tmp_path)
    populate(store)
    for issue in range(122,153):
        last=draw(issue-1)
        store.save_draws([last])
        stamp=datetime.strptime(last['time'],'%Y-%m-%d %H:%M:%S').replace(
            tzinfo=timezone(timedelta(hours=8)))+timedelta(seconds=20)
        store.capture_local_forecasts(dict(countdown='03:00',data=[last]),now=stamp)
        store.save_draws([draw(issue)])
    card=listing(store,limit=20)['items'][0]
    record=detail(store,card['id'],limit=20,mode='observed')
    assert card['observed']['total'] == record['summary']['total'] == 20
