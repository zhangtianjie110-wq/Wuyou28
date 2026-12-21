"""R96: keyless public draw sources, seconds proof, gap repair and fallbacks."""
import asyncio
from datetime import datetime, timedelta
import json
from pathlib import Path

import pytest

from webapp import public_draws
from webapp.public_draws import (DrawSourceError, PublicDraws, parse_backup, parse_primary,
                                 resolve_times, BACKUP, PRIMARY)
from webapp.service import RainService
from webapp.store import WebStore
from webapp.vault import MemoryVault

FMT = '%Y-%m-%d %H:%M:%S'
SNAPSHOT = Path(public_draws.__file__).with_name('history_recovery_20261129.json')

# Exactly as returned to the user's PowerShell on 2026-12-16 20:50 (Beijing).
REAL_PRIMARY = {"countdown": "0:09", "data": [
    {"combination": "小单", "combo": "pair", "issue": 3519329, "number": "4+4+5", "parity": "odd",
     "shape": "中中中", "size": "small", "sum": 13, "time": "2026-12-16 20:50"},
    {"combination": "大单", "combo": "mixed", "issue": 3519328, "number": "2+8+7", "parity": "odd",
     "shape": "边极边", "size": "big", "sum": 17, "time": "2026-12-16 20:46"},
    {"combination": "大单", "combo": "pair", "issue": 3519327, "number": "7+7+9", "parity": "odd",
     "shape": "边边极", "size": "big", "sum": 23, "time": "2026-12-16 20:43"}]}
REAL_BACKUP = {"id": 0, "draw_number": 3519329, "draw_date": "2026-12-16T20:50:00+08:00",
               "draw_time_status": "estimated", "source_draw_date": "2026-12-16T20:50:00+08:00",
               "bonus_multiplier": 2, "numbers": [], "sorted_numbers": [], "bclc_numbers": None,
               "bclc_sorted_numbers": None, "has_bclc_numbers": False, "canada28_num1": 4,
               "canada28_num2": 4, "canada28_num3": 5, "canada28_result": 13}
REAL_QH = {"countdown": "0:06", "data": [{"combination": "大双", "combo": "mixed", "issue": 3519275,
           "number": "7+4+9", "parity": "even", "shape": "边中极", "size": "big", "sum": 20,
           "time": "2026-12-16 17:08"}]}


def combo(total):
    return ('小' if total <= 13 else '大') + ('双' if total % 2 == 0 else '单')


class Upstream:
    """Truth table served in each site's real format (pc28fa minute times)."""

    def __init__(self, truth, latest, now):
        self.truth, self.latest, self.clock = truth, latest, now
        self.primary_down = self.backup_down = False
        self.backup_override = None
        self.calls = []

    def now(self):
        return self.clock

    def item(self, issue):
        when, digits = self.truth[issue]
        return dict(issue=issue, time=when.strftime('%Y-%m-%d %H:%M'), number=digits,
                    sum=sum(map(int, digits.split('+'))),
                    combination=combo(sum(map(int, digits.split('+')))), combo='x')

    def get(self, origin, path, timeout):
        self.calls.append(origin + path)
        if origin == PRIMARY:
            if self.primary_down:
                raise DrawSourceError('无法连接开奖源')
            if path.startswith('/api/kj.json?nbr='):
                count = min(100, int(path.rsplit('=', 1)[1]))
                issues = [i for i in sorted(self.truth, reverse=True) if i <= self.latest][:count]
                return dict(countdown='1:05', data=[self.item(i) for i in issues])
            if path.startswith('/api/qh.json?nbr='):
                issue = int(path.rsplit('=', 1)[1])
                return dict(countdown='0:06', data=[self.item(issue)] if issue in self.truth and issue <= self.latest else [])
        if origin == BACKUP and path == '/api/latest':
            if self.backup_down:
                raise DrawSourceError('无法连接开奖源')
            if self.backup_override:
                return self.backup_override
            when, digits = self.truth[self.latest]
            d = list(map(int, digits.split('+')))
            return dict(draw_number=self.latest, draw_date=when.strftime('%Y-%m-%dT%H:%M:%S+08:00'),
                        draw_time_status='estimated', canada28_num1=d[0], canada28_num2=d[1],
                        canada28_num3=d[2], canada28_result=sum(d))
        raise AssertionError('unexpected request ' + origin + path)


def build_truth():
    """3519250..3519340 with the real 18:56:30 -> 19:33:00 maintenance jump."""
    truth = {}
    when = datetime(2026, 12, 16, 15, 40, 30)
    for issue in range(3519250, 3519341):
        if issue == 3519307:
            when = datetime(2026, 12, 16, 19, 33, 0)
        truth[issue] = (when, f'{issue % 10}+{issue // 10 % 10}+{issue // 100 % 10}')
        when += timedelta(seconds=210)
    return truth


def row(truth, issue):
    when, digits = truth[issue]
    total = sum(map(int, digits.split('+')))
    return dict(nbr=str(issue), time=when.strftime(FMT), number=f'{digits}={total}', combination=combo(total))


def test_real_payloads_parse_and_prove_seconds():
    countdown, items = parse_primary(REAL_PRIMARY)
    assert countdown == '00:09' and set(items) == {3519327, 3519328, 3519329}
    resolved = resolve_times(items, {})
    assert {i: t.strftime('%H:%M:%S') for i, t in resolved.items()} == {
        3519327: '20:43:00', 3519328: '20:46:30', 3519329: '20:50:00'}
    backup = parse_backup(REAL_BACKUP)
    assert backup['issue'] == 3519329 and backup['digits'] == '4+4+5' and backup['when'] == resolved[3519329]
    # The original database's last draw 3519274 (17:04) and the first missing one.
    _, qh = parse_primary(REAL_QH)
    assert resolve_times(qh, {3519274: datetime(2026, 12, 16, 17, 4, 30)})[3519275] == datetime(2026, 12, 16, 17, 8)


def test_seconds_rule_matches_all_15000_snapshot_draws():
    data = json.loads(SNAPSHOT.read_bytes())['data']
    truth = {r['expect']: datetime.strptime(r['opentime'], FMT) for r in data}
    issues = sorted(truth)
    proved = wrong = 0
    for start in range(0, len(issues), 100):  # the same 100-row pages pc28fa serves
        page = issues[start:start + 100]
        items = {i: dict(issue=i, when=truth[i].replace(second=0), exact=False, digits='0+0+0', total=0)
                 for i in page}
        resolved = resolve_times(items, {})
        proved += len(resolved)
        wrong += sum(resolved[i] != truth[i] for i in resolved)
    assert wrong == 0 and proved >= len(issues) - 10


def test_contradicting_anchor_is_refused():
    _, items = parse_primary(REAL_PRIMARY)
    with pytest.raises(DrawSourceError):
        resolve_times(items, {3519329: datetime(2026, 12, 16, 20, 51, 30)})
    with pytest.raises(DrawSourceError):
        resolve_times(items, {3519329: datetime(2026, 12, 16, 20, 50, 30)})


def test_bad_primary_rows_are_rejected():
    for bad in ({'number': '4+4+5', 'sum': 14}, {'combination': '大单'}, {'time': '2026-12-16'},
                {'number': '4+4'}, {'issue': -1}):
        payload = json.loads(json.dumps(REAL_PRIMARY))
        payload['data'][0].update(bad)
        with pytest.raises(DrawSourceError):
            parse_primary(payload)


def service_for(tmp_path, upstream, rain_key=None):
    store = WebStore(tmp_path / 'data')
    svc = RainService(store, MemoryVault(rain_key), repair_history=True, legacy_polling=False)
    assert svc.public_draws is not None
    svc.public_draws.get = upstream.get
    svc.public_draws.now = upstream.now
    return store, svc


def all_draws(store):
    with store.connect() as db:
        return {r['nbr']: dict(r) for r in db.execute('SELECT * FROM draws')}


def test_gap_across_maintenance_is_repaired_exactly_without_rain_key(tmp_path, monkeypatch):
    monkeypatch.setenv('WUYOU28_HISTORY_FALLBACK', 'off')
    truth = build_truth()
    latest = 3519340
    upstream = Upstream(truth, latest, truth[latest][0] + timedelta(seconds=20))
    store, svc = service_for(tmp_path, upstream)
    store.save_draws([row(truth, i) for i in range(3519250, 3519275)], source='rain:kj')

    async def scenario():
        try:
            result = await svc.fetch('kj', {'limit': 1}, force=True, strict=True)
            payload = result['payload']
            assert payload['data'][0]['nbr'] == str(latest)
            assert set(payload['data'][0]) == {'nbr', 'time', 'number', 'combination', 'countdown'}
            assert payload['countdown'] == '01:05'
            await svc.fetch('kj', {'limit': 100}, force=True, strict=True)
            for _ in range(80):
                if not await svc.repair_one():
                    break
        finally:
            await svc.close()
    asyncio.run(scenario())
    saved = all_draws(store)
    for issue in range(3519250, latest + 1):
        assert saved[str(issue)] == {**row(truth, issue), 'result': sum(map(int, truth[issue][1].split('+')))}, issue
    quality = store.history_quality()
    assert quality['missing_issues'] == 0 and quality['conflicts'] == 0
    assert saved['3519306']['time'] == '2026-12-16 18:56:30' and saved['3519307']['time'] == '2026-12-16 19:33:00'
    assert svc.status()['api_configured'] is True


def test_gap_larger_than_100_uses_single_issue_queries(tmp_path, monkeypatch):
    monkeypatch.setenv('WUYOU28_HISTORY_FALLBACK', 'off')
    truth = build_truth()
    # Extend far past 100 draws after the saved anchor.
    when, issue = truth[3519340][0], 3519340
    while issue < 3519420:
        issue += 1; when += timedelta(seconds=210)
        truth[issue] = (when, f'{issue % 10}+{issue // 10 % 10}+{issue // 100 % 10}')
    upstream = Upstream(truth, 3519420, when + timedelta(seconds=5))
    store, svc = service_for(tmp_path, upstream)
    store.save_draws([row(truth, i) for i in range(3519250, 3519275)], source='rain:kj')

    async def scenario():
        try:
            await svc.fetch('kj', {'limit': 1}, force=True, strict=True)
            await svc.fetch('kj', {'limit': 100}, force=True, strict=True)
            assert store.history_quality()['missing_issues'] > 0
            for _ in range(200):
                if not await svc.repair_one():
                    break
        finally:
            await svc.close()
    asyncio.run(scenario())
    saved = all_draws(store)
    assert all(saved[str(i)]['time'] == truth[i][0].strftime(FMT) for i in range(3519250, 3519421))
    assert any('/api/qh.json' in call for call in upstream.calls)


def test_backup_used_only_when_its_time_continues_the_saved_chain(tmp_path):
    truth = build_truth()
    upstream = Upstream(truth, 3519330, truth[3519330][0] + timedelta(seconds=30))
    store, svc = service_for(tmp_path, upstream)
    store.save_draws([row(truth, i) for i in range(3519320, 3519330)])
    upstream.primary_down = True
    payload, source = svc.public_draws.latest(1)
    assert source == 'kj28' and payload['data'][0] == {**row(truth, 3519330), 'countdown': payload['countdown']}
    # An estimated time that breaks the 210 s chain is never written.
    upstream.backup_override = dict(draw_number=3519331, draw_date='2026-12-16T20:54:00+08:00',
        draw_time_status='estimated', canada28_num1=1, canada28_num2=2, canada28_num3=3, canada28_result=6)
    with pytest.raises(DrawSourceError):
        svc.public_draws.latest(1)
    upstream.backup_down = True
    with pytest.raises(DrawSourceError):
        svc.public_draws.latest(1)
    asyncio.run(svc.close())


def test_sources_disagreeing_or_changing_saved_draw_writes_nothing(tmp_path):
    truth = build_truth()
    upstream = Upstream(truth, 3519330, truth[3519330][0] + timedelta(seconds=30))
    store, svc = service_for(tmp_path, upstream)
    store.save_draws([row(truth, i) for i in range(3519320, 3519330)])
    upstream.backup_override = dict(draw_number=3519330, draw_date=truth[3519330][0].strftime('%Y-%m-%dT%H:%M:%S+08:00'),
        canada28_num1=9, canada28_num2=9, canada28_num3=9, canada28_result=27)
    before = all_draws(store)

    async def fetch():
        return await svc.fetch('kj', {'limit': 1}, force=True, strict=True)
    with pytest.raises(DrawSourceError):
        asyncio.run(fetch())
    assert all_draws(store) == before
    # A saved draw that differs from upstream is refused, not overwritten or marked conflicting.
    upstream.backup_override = None
    with store.connect() as db:
        db.execute("UPDATE draws SET number='0+0+0=0',result=0,combination='小双' WHERE nbr='3519325'")
    svc.public_draws.checked_issue = None
    with pytest.raises(DrawSourceError):
        svc.public_draws.latest(10)
    with store.connect() as db:
        assert db.execute('SELECT count(*) FROM draw_conflicts').fetchone()[0] == 0
    asyncio.run(svc.close())


def test_dead_rain_key_does_not_stop_draws(tmp_path):
    truth = build_truth()
    upstream = Upstream(truth, 3519330, truth[3519330][0] + timedelta(seconds=30))
    store, svc = service_for(tmp_path, upstream)
    store.save_draws([row(truth, i) for i in range(3519320, 3519329)])
    svc.blocked = True
    svc.last_error = '雨28 密钥失效'

    async def scenario():
        try:
            fired = []
            svc.draw_listeners.add(lambda: fired.append(1))
            result = await svc.fetch('kj', {'limit': 1}, force=True, strict=True)
            assert result['payload']['data'][0]['nbr'] == '3519330' and fired
        finally:
            await svc.close()
    asyncio.run(scenario())


def test_rain_switch_restores_keyed_path(tmp_path, monkeypatch):
    monkeypatch.setenv('WUYOU28_DRAW_SOURCE', 'rain')
    svc = RainService(WebStore(tmp_path / 'data'), MemoryVault(None))
    assert svc.public_draws is None
    asyncio.run(svc.close())


def test_probe_reports_both_sources():
    truth = build_truth()
    upstream = Upstream(truth, 3519330, truth[3519330][0])
    report = public_draws.probe(get=upstream.get)
    assert report['primary_latest'] == 3519330 and report['backup_latest'] == 3519330
    assert report['primary_time'] == truth[3519330][0].strftime(FMT)


def test_statistics_pause_during_gap_and_match_full_history_after_repair(tmp_path, monkeypatch):
    """Omission/condition analysis resumes from the gap and equals a from-scratch run."""
    from webapp.combination_occurrences import OccurrenceIndex
    from webapp.combination_runtime import CombinationRuntime, ZONE
    monkeypatch.setenv('WUYOU28_FULL_HISTORY_DB', str(tmp_path / 'absent.sqlite3'))
    monkeypatch.setenv('WUYOU28_HISTORY_FALLBACK', 'off')
    truth = build_truth()
    latest = 3519340
    upstream = Upstream(truth, latest, truth[latest][0] + timedelta(seconds=20))
    config = dict(key='p0,p0:1|1', types=['p0', 'p0'], seq=['1', '1'], theory=.01)
    clock = lambda: datetime(2026, 12, 16, 21, tzinfo=ZONE)

    def seed(first):
        r = row(truth, first)
        return [[first, r['time'], r['number'].split('=')[0], int(r['number'].split('=')[1])]]

    store, svc = service_for(tmp_path, upstream)
    store.save_draws([row(truth, i) for i in range(3519250, 3519275)])
    runtime = CombinationRuntime(store, seed=dict(routes=[dict(config=config)]), history_seed=seed(3519250), clock=clock)
    runtime.refresh(); assert runtime.report['ready']

    async def scenario():
        try:
            await svc.fetch('kj', {'limit': 1}, force=True, strict=True)
            runtime.refresh()
            assert not runtime.report['ready'] and '3519275' in runtime.history_error  # paused, never skipped
            await svc.fetch('kj', {'limit': 100}, force=True, strict=True)
            for _ in range(80):
                if not await svc.repair_one():
                    break
        finally:
            await svc.close()
    asyncio.run(scenario())
    runtime.refresh()
    assert runtime.report['ready'] and runtime.history_error is None
    index = OccurrenceIndex(runtime); runtime.occurrence_index = index
    index.build(config)
    repaired = index.result(config, 0)

    # Reference: same complete history saved in one go, never gapped.
    reference_store = WebStore(tmp_path / 'reference')
    reference_store.save_draws([row(truth, i) for i in range(3519250, latest + 1)])
    reference = CombinationRuntime(reference_store, seed=dict(routes=[dict(config=config)]),
                                   history_seed=seed(3519250), clock=clock)
    reference.refresh()
    reference_index = OccurrenceIndex(reference); reference.occurrence_index = reference_index
    reference_index.build(config)
    try:
        assert repaired == reference_index.result(config, 0)
        with store.connect() as a, reference_store.connect() as b:
            q = 'SELECT * FROM combination_history ORDER BY issue'
            assert [tuple(r) for r in a.execute(q)] == [tuple(r) for r in b.execute(q)]
    finally:
        index.close(); reference_index.close(); runtime.history_reads.close(); reference.history_reads.close()
