"""Keyless public draw sources: pc28fa.cc (primary) and kj-28.net (backup).

Only the draw endpoints (latest list and single issue) use these sources.
Output rows keep the exact Rain format: nbr, "YYYY-MM-DD HH:MM:SS" time,
"a+b+c=s" number and combination, so pages and the iOS app see no change.

pc28fa.cc publishes minute-precision times. Canada 28 draws exactly every
210 seconds inside a session, so the minute gap between two consecutive
issues decides the seconds: a 3 minute gap means the older draw was at :00
and the newer at :30, a 4 minute gap means :30 then :00 (verified on 14954
consecutive pairs of the 15000-draw recovery snapshot, zero exceptions).
A row whose seconds cannot be proved this way, by a saved anchor or by the
backup, is not written.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

log = logging.getLogger(__name__)

PRIMARY = 'https://pc28fa.cc'
BACKUP = 'https://kj-28.net'
PRIMARY_SOURCE = 'pc28fa'
BACKUP_SOURCE = 'kj28'
INTERVAL = timedelta(seconds=210)
MAX_BYTES = 1_048_576
BEIJING_OFFSET = timedelta(hours=8)
TIME_FORMAT = '%Y-%m-%d %H:%M:%S'


class DrawSourceError(RuntimeError):
    status = None


class SourceUnavailable(DrawSourceError):
    """The primary cannot serve now; the backup may be tried."""


def enabled():
    """Default on. WUYOU28_DRAW_SOURCE=rain restores the keyed Rain path."""
    return os.environ.get('WUYOU28_DRAW_SOURCE', 'public').strip().lower() != 'rain'


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_get(origin, path, timeout):
    if origin not in (PRIMARY, BACKUP) or not path.startswith('/api/'):
        raise DrawSourceError('开奖源地址不在允许列表')
    request = Request(origin + path, headers={'Accept': 'application/json', 'User-Agent': 'Wuyou28/2.0'})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
            status = response.status
    except HTTPError as exc:
        raise DrawSourceError('开奖源返回 HTTP ' + str(exc.code)) from None
    except (URLError, OSError, TimeoutError):
        raise DrawSourceError('无法连接开奖源') from None
    if status != 200 or len(raw) > MAX_BYTES:
        raise DrawSourceError('开奖源响应无效')
    try:
        return json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeError):
        raise DrawSourceError('开奖源返回了无效 JSON') from None


def combination(total):
    return ('小' if total <= 13 else '大') + ('双' if total % 2 == 0 else '单')


def _integer(value, label):
    if type(value) is int:
        result = value
    elif isinstance(value, str) and re.fullmatch(r'[0-9]{1,12}', value.strip()):
        result = int(value)
    else:
        raise DrawSourceError('开奖源' + label + '字段无效')
    return result


def parse_primary(payload):
    """Return (countdown, {issue: item}); item keeps minute or full time."""
    if not isinstance(payload, dict) or not isinstance(payload.get('data'), list):
        raise DrawSourceError('pc28fa 开奖数据格式错误')
    countdown = payload.get('countdown', '')
    countdown = countdown.strip() if isinstance(countdown, str) else ''
    match = re.fullmatch(r'([0-9]{1,3}):([0-5][0-9])', countdown)
    countdown = f'{int(match[1]):02d}:{match[2]}' if match else ''
    items = {}
    for row in payload['data']:
        if not isinstance(row, dict):
            raise DrawSourceError('pc28fa 开奖记录格式错误')
        issue = _integer(row.get('issue', row.get('nbr')), '期号')
        if issue <= 0 or issue in items:
            raise DrawSourceError('pc28fa 期号无效或重复')
        number = re.sub(r'\s+', '', str(row.get('number', '')))
        found = re.fullmatch(r'([0-9])\+([0-9])\+([0-9])(?:=([0-9]{1,2}))?', number)
        if not found:
            raise DrawSourceError('pc28fa 开奖号码无效：第 %d 期' % issue)
        digits = '+'.join(found.groups()[:3])
        total = sum(map(int, found.groups()[:3]))
        if found[4] is not None and int(found[4]) != total:
            raise DrawSourceError('pc28fa 开奖算式校验失败：第 %d 期' % issue)
        if 'sum' in row and _integer(row['sum'], '和值') != total:
            raise DrawSourceError('pc28fa 和值校验失败：第 %d 期' % issue)
        if row.get('combination') not in (None, '') and row['combination'] != combination(total):
            raise DrawSourceError('pc28fa 组合与和值不一致：第 %d 期' % issue)
        stamp = str(row.get('time', '')).strip()
        try:
            if re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}', stamp):
                when, exact = datetime.strptime(stamp, TIME_FORMAT), True
            elif re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}', stamp):
                when, exact = datetime.strptime(stamp, '%Y-%m-%d %H:%M'), False
            else:
                raise ValueError
        except ValueError:
            raise DrawSourceError('pc28fa 开奖时间无效：第 %d 期' % issue) from None
        items[issue] = dict(issue=issue, when=when, exact=exact, digits=digits, total=total)
    return countdown, items


def parse_backup(payload):
    """kj-28.net latest: full time (may be marked estimated) and three digits."""
    if not isinstance(payload, dict):
        raise DrawSourceError('kj-28 开奖数据格式错误')
    issue = _integer(payload.get('draw_number'), '期号')
    digits = [payload.get('canada28_num%d' % i) for i in (1, 2, 3)]
    if any(type(d) is not int or not 0 <= d <= 9 for d in digits):
        raise DrawSourceError('kj-28 开奖号码无效')
    total = sum(digits)
    if _integer(payload.get('canada28_result'), '和值') != total:
        raise DrawSourceError('kj-28 和值校验失败')
    try:
        stamp = datetime.fromisoformat(str(payload.get('draw_date')))
    except ValueError:
        raise DrawSourceError('kj-28 开奖时间无效') from None
    if stamp.tzinfo is None:
        raise DrawSourceError('kj-28 开奖时间缺少时区')
    when = (stamp - stamp.utcoffset() + BEIJING_OFFSET).replace(tzinfo=None)
    return dict(issue=issue, when=when, exact=when.second in (0, 30) and when.microsecond == 0,
                digits='+'.join(map(str, digits)), total=total,
                estimated=payload.get('draw_time_status') == 'estimated')


def _minute(value):
    return value.replace(second=0, microsecond=0)


def resolve_times(items, anchors):
    """Prove each row's full time; return {issue: datetime}. Raise on contradiction.

    anchors: {issue: datetime} already saved with full seconds.
    """
    minute = {i: _minute(v['when']) for i, v in items.items()}
    for issue, when in anchors.items():
        minute.setdefault(issue, _minute(when))
    resolved = {}
    for issue, item in items.items():
        votes = set()
        if item['exact']:
            votes.add(item['when'])
        if issue in anchors:
            if _minute(anchors[issue]) != minute[issue]:
                raise DrawSourceError('第 %d 期开奖时间与已存记录不一致' % issue)
            votes.add(anchors[issue])
        older, newer = minute.get(issue - 1), minute.get(issue + 1)
        if older is not None:
            gap = (minute[issue] - older).total_seconds()
            if gap == 180:
                votes.add(minute[issue].replace(second=30))
            elif gap == 240:
                votes.add(minute[issue])
        if newer is not None:
            gap = (newer - minute[issue]).total_seconds()
            if gap == 180:
                votes.add(minute[issue])
            elif gap == 240:
                votes.add(minute[issue].replace(second=30))
        if len(votes) > 1:
            raise DrawSourceError('第 %d 期开奖时间推算矛盾' % issue)
        if votes:
            resolved[issue] = votes.pop()
    return resolved


def draw_row(issue, when, digits, total):
    from app.yu28 import parse_latest_response
    row = dict(nbr=str(issue), time=when.strftime(TIME_FORMAT), number=f'{digits}={total}',
               combination=combination(total))
    return parse_latest_response(dict(countdown='', data=[row])).payload() | {'countdown': ''}


def countdown_after(latest_time, now):
    remaining = int((latest_time + INTERVAL - now).total_seconds())
    remaining = max(0, min(remaining, 3599))
    return f'{remaining // 60:02d}:{remaining % 60:02d}'


def beijing_now():
    return datetime.now(timezone.utc).replace(tzinfo=None) + BEIJING_OFFSET


class PublicDraws:
    """Read, prove and validate public draws. Writes nothing; the caller saves."""

    def __init__(self, store, *, get=None, now=None, timeout=8):
        # Resolved at call time so a single module-level switch covers every reader.
        self.get = get or (lambda origin, path, seconds: http_get(origin, path, seconds))
        self.now = now or (lambda: beijing_now())
        self.store, self.timeout = store, timeout
        self.checked_issue = None
        self.last_source = ''

    # --- saved anchors -------------------------------------------------
    def anchors(self, first, last):
        with self.store.connect() as db:
            rows = db.execute('SELECT nbr,time,number FROM draws WHERE CAST(nbr AS INTEGER) BETWEEN ? AND ?',
                              (first, last)).fetchall()
        result = {}
        for nbr, stamp, number in rows:
            try:
                result[int(nbr)] = datetime.strptime(stamp, TIME_FORMAT)
            except (TypeError, ValueError):
                continue
        return result

    def latest_saved(self):
        with self.store.connect() as db:
            row = db.execute('SELECT nbr,time FROM draws ORDER BY length(nbr) DESC,nbr DESC LIMIT 1').fetchone()
        if not row:
            return None
        return int(row[0]), datetime.strptime(row[1], TIME_FORMAT)

    def guard_saved(self, rows):
        """Refuse (without writing) any row that differs from a saved draw."""
        if not rows:
            return
        with self.store.connect() as db:
            known = {r[0]: (r[1], r[2], r[3]) for r in db.execute(
                'SELECT nbr,time,number,combination FROM draws WHERE nbr IN (' + ','.join('?' for _ in rows) + ')',
                [r['nbr'] for r in rows])}
        for row in rows:
            old = known.get(row['nbr'])
            if old is not None and old != (row['time'], row['number'], row['combination']):
                raise DrawSourceError('第 ' + row['nbr'] + ' 期与已存开奖记录不一致，未写入')

    # --- sources -------------------------------------------------------
    def primary(self, limit):
        try:
            countdown, items = parse_primary(self.get(PRIMARY, '/api/kj.json?nbr=%d' % limit, self.timeout))
        except DrawSourceError as exc:
            raise SourceUnavailable('pc28fa：' + str(exc)) from None
        if not items:
            raise SourceUnavailable('pc28fa 未返回开奖数据')
        return countdown, items

    def backup(self):
        return parse_backup(self.get(BACKUP, '/api/latest', self.timeout))

    def _backup_row(self, item):
        """Trust backup time only when it continues a saved 210s chain."""
        saved = self.latest_saved()
        if saved is None:
            raise DrawSourceError('缺少已存开奖锚点，备用源不能单独写入')
        delta = item['issue'] - saved[0]
        expected = saved[1] + INTERVAL * delta
        if delta < 0:
            raise DrawSourceError('备用源期号落后于已存记录')
        if not 0 <= delta <= 6 or not item['exact'] or item['when'] != expected:
            raise DrawSourceError('备用源开奖时间无法核实，等待主源恢复')
        return draw_row(item['issue'], item['when'], item['digits'], item['total'])

    def _check_future(self, rows):
        limit = self.now() + timedelta(seconds=120)
        for row in rows:
            if datetime.strptime(row['time'], TIME_FORMAT) > limit:
                raise DrawSourceError('第 ' + row['nbr'] + ' 期开奖时间晚于当前时间')

    def latest(self, limit=1):
        """Rain-compatible kj payload: {'countdown', 'data': newest first}."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('开奖期数必须在 1 到 100 之间')
        try:
            countdown, items = self.primary(min(100, max(limit, 6)))
            newest = max(items)
            window = sorted(items, reverse=True)[:limit]
            anchors = self.anchors(min(window) - 1, newest + 1)
            resolved = resolve_times(items, anchors)
            backup = None
            if newest not in resolved or (limit == 1 and newest != self.checked_issue):
                try:
                    backup = self.backup()
                except DrawSourceError as exc:
                    log.warning('Backup draw source unavailable: %s', exc)
            if backup is not None and backup['issue'] == newest:
                item = items[newest]
                if backup['digits'] != item['digits'] or _minute(backup['when']) != _minute(item['when']):
                    raise DrawSourceError('主备开奖源第 %d 期结果不一致，未写入' % newest)
                if newest in resolved and backup['exact'] and backup['when'] != resolved[newest]:
                    # kj-28 marks some times as estimated; the proved chain wins.
                    log.warning('Backup draw time differs for %s; primary chain kept', newest)
                if newest not in resolved and backup['exact']:
                    resolved[newest] = backup['when']
                self.checked_issue = newest
            rows = [draw_row(i, resolved[i], items[i]['digits'], items[i]['total'])
                    for i in window if i in resolved]
            if not rows or int(rows[0]['nbr']) != newest:
                raise SourceUnavailable('第 %d 期开奖时间暂不能核实' % newest)
            source = PRIMARY_SOURCE
        except SourceUnavailable as exc:
            log.warning('Primary draw source failed, using backup: %s', exc)
            rows = [self._backup_row(self.backup())]
            countdown = ''
            source = BACKUP_SOURCE
        self._check_future(rows)
        self.guard_saved(rows)
        latest_time = datetime.strptime(rows[0]['time'], TIME_FORMAT)
        countdown = countdown or countdown_after(latest_time, self.now())
        for row in rows:
            row['countdown'] = countdown
        self.last_source = source
        return dict(countdown=countdown, data=rows), source

    def _single_primary(self, issue):
        payload = self.get(PRIMARY, '/api/qh.json?nbr=%d' % issue, self.timeout)
        _, items = parse_primary(payload)
        if issue not in items:
            raise DrawSourceError('pc28fa 未返回第 %d 期' % issue)
        return items[issue]

    def by_issue(self, issue):
        """One historical draw, Rain qh format, with its seconds proved."""
        issue = int(issue)
        if issue <= 0:
            raise ValueError('期号必须是正整数')
        items = {issue: self._single_primary(issue)}
        anchors = self.anchors(issue - 1, issue + 1)
        resolved = resolve_times(items, anchors)
        for neighbour in (issue + 1, issue - 1):
            if issue in resolved:
                break
            if neighbour in anchors:
                continue
            try:
                items[neighbour] = self._single_primary(neighbour)
            except DrawSourceError:
                continue
            resolved = resolve_times(items, anchors)
        if issue not in resolved:
            raise DrawSourceError('第 %d 期开奖时间暂不能核实' % issue)
        item = items[issue]
        row = draw_row(issue, resolved[issue], item['digits'], item['total'])
        self.guard_saved([row])
        self.last_source = PRIMARY_SOURCE
        return dict(countdown='', data=[row]), PRIMARY_SOURCE


def probe(get=None):
    """Installer preflight: both sources reachable and parseable. No writes."""
    get = get or http_get
    countdown, items = parse_primary(get(PRIMARY, '/api/kj.json?nbr=20', 10))
    resolved = resolve_times(items, {})
    newest = max(items)
    if newest not in resolved:
        raise DrawSourceError('pc28fa 最新期时间无法核实')
    report = dict(primary_latest=newest, primary_time=resolved[newest].strftime(TIME_FORMAT),
                  primary_rows=len(items))
    try:
        backup = parse_backup(get(BACKUP, '/api/latest', 10))
        report.update(backup_latest=backup['issue'], backup_time=backup['when'].strftime(TIME_FORMAT))
        if backup['issue'] in items and backup['digits'] != items[backup['issue']]['digits']:
            raise DrawSourceError('主备开奖源结果不一致')
    except DrawSourceError as exc:
        if '不一致' in str(exc):
            raise
        report['backup_error'] = str(exc)
    return report
