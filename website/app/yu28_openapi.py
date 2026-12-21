"""The eight selected public YU28 APIs; contract: /developers/open-api.llms.md.

No private BFF calls, formula evaluation, or independent AI prediction feeds.
"""
from __future__ import annotations

from datetime import date, datetime
import http.client
import json
import logging
import re
import threading
import time
from urllib.parse import urlencode

from .yu28 import YU28Client, YU28Error, BEIJING_TIME, _parse_counter_response, authenticated_api_path, safe_api_error

CATEGORIES = {'big_small': '大小', 'odd_even': '单双', 'combo_predict': '组合',
              'kill_group': '杀组', 'double_group': '双组'}
SORTS = ('rate20_desc', 'rate20_asc', 'rate100_desc', 'rate100_asc', 'streak_desc',
         'miss_desc', 'created_desc', 'favorites_desc', 'max_streak_desc', 'max_miss_desc')
ENDPOINTS = {'kj': '开奖数据', 'qh': '按期查询', 'keno': 'Keno源数据', 'yk': '已开统计',
             'yl': '遗漏', 'cl': '长龙', 'dt': '算法大厅', 'sf': '算法详情'}
log = logging.getLogger(__name__)


def positive(value, label):
    if isinstance(value, bool) or not re.fullmatch(r'[0-9]{1,19}', str(value)) or not 1 <= int(value) <= 9223372036854775807:
        raise ValueError(f'{label}必须为正整数')
    return int(value)


def algorithm_id(value):
    return positive(str(value).removeprefix('#'), '算法展示序号')


def _integer(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise YU28Error(f'雨28 {name}字段无效')
    return value


def _text(value, name, *, nullable=False):
    if nullable and value is None:
        return None
    if not isinstance(value, str):
        raise YU28Error(f'雨28 {name}字段无效')
    return value


def parse_algorithm(item):
    if not isinstance(item, dict):
        raise YU28Error('雨28 算法数据格式错误')
    result = dict(item)
    _integer(item.get('id'), '算法ID', 1)
    _text(item.get('name'), '算法名称')
    if item.get('category') not in CATEGORIES:
        raise YU28Error('雨28 算法分类无效')
    _text(item.get('author'), '作者', nullable=True)
    for name, limit in (('hit20', 20), ('hit100', 100)):
        match = re.fullmatch(r'(\d{1,3})/(\d{1,3})', str(item.get(name)))
        if not match or not 0 <= int(match[1]) <= int(match[2]) <= limit:
            raise YU28Error(f'雨28 {name}命中比无效')
    for name in ('streak', 'miss', 'maxStreak', 'maxMiss'):
        _integer(item.get(name), name)
    return result


def parse_hall(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get('items'), list):
        raise YU28Error('雨28 算法大厅格式错误')
    result = dict(payload, items=[parse_algorithm(item) for item in payload['items']])
    if len({row['id'] for row in result['items']}) != len(result['items']):
        raise YU28Error('雨28 算法大厅存在重复ID')
    _integer(payload.get('page'), '页码', 1)
    size = _integer(payload.get('pageSize'), '每页条数', 1)
    if size > 50 or len(result['items']) > size:
        raise YU28Error('雨28 算法大厅分页无效')
    _integer(payload.get('total'), '总数')
    _text(payload.get('sort'), '排序')
    return result


def parse_detail(payload, expected_id):
    result = parse_algorithm(payload)
    if result['id'] != algorithm_id(expected_id):
        raise YU28Error('雨28 算法详情ID与请求不一致')
    predict, issue = payload.get('predict'), payload.get('predictNbr')
    if (predict is None) != (issue is None):
        raise YU28Error('雨28 预测内容与期号不完整')
    if predict is not None:
        if not _text(predict, '预测').strip() or not isinstance(issue, str) or not issue.isdigit():
            raise YU28Error('雨28 下期预测无效')
    records = payload.get('records')
    if not isinstance(records, list) or len(records) > 101:
        raise YU28Error('雨28 算法记录格式错误')
    seen = set()
    for row in records:
        if not isinstance(row, dict) or not isinstance(row.get('nbr'), str) or not row['nbr'].isdigit():
            raise YU28Error('雨28 算法记录期号无效')
        if row['nbr'] in seen:
            raise YU28Error('雨28 算法记录期号重复')
        seen.add(row['nbr'])
        for name in ('predict', 'time', 'number'):
            _text(row.get(name), name)
        if row.get('hit') is not None and type(row['hit']) is not bool:
            raise YU28Error('雨28 命中状态须为布尔值或空值')
        if row['hit'] is None:
            if row['time'] != '' or row['number'] != '':
                raise YU28Error('雨28 待开记录不应包含开奖结果')
        else:
            match = re.fullmatch(r'([0-9])\+([0-9])\+([0-9])=([0-9]{1,2})', row['number'])
            if not match or sum(map(int, match.groups()[:3])) != int(match[4]):
                raise YU28Error('雨28 算法记录开奖算式无效')
            try:
                datetime.strptime(row['time'], '%Y-%m-%d %H:%M:%S')
            except ValueError as exc:
                raise YU28Error('雨28 算法记录开奖时间无效') from exc
    return dict(result, predict=predict, predictNbr=issue, records=records)


class RainClient(YU28Client):
    """Reuse TLS; attach query authentication only to allowlisted direct requests."""
    def __init__(self, api_key, timeout=10, *, connection_factory=http.client.HTTPSConnection):
        super().__init__(api_key, timeout)
        self._factory = connection_factory
        self._local = threading.local()
        self._connections = []
        self._connections_lock = threading.Lock()

    def _request_json(self, url):
        path = authenticated_api_path(url, self._api_key, ENDPOINTS)
        endpoint = path.split('?', 1)[0].removeprefix('/api/').removesuffix('.json')
        connection = getattr(self._local, 'connection', None)
        if connection is None:
            connection = self._factory('yu28.top', timeout=self.timeout)
            self._local.connection = connection
            with self._connections_lock:
                self._connections.append(connection)
        started = time.monotonic()
        phase = 'request'
        try:
            connection.request('GET', path, headers={'Accept': 'application/json', 'User-Agent': 'Wuyou28/2.0'})
            phase = 'headers'
            response = connection.getresponse()
            phase = 'body'
            raw = response.read(1_048_577)
            if len(raw) > 1_048_576:
                raise YU28Error('雨28 响应数据过大')
            try:
                payload = json.loads(raw.decode('utf-8'))
            except (ValueError, UnicodeError) as exc:
                raise YU28Error('雨28 返回了无效JSON', response.status) from None
            if response.status != 200:
                raise YU28Error(safe_api_error(response.status, payload, self._api_key), response.status)
            return payload
        except (OSError, http.client.HTTPException) as exc:
            # Log only bounded diagnostic labels, never URLs, keys, response
            # bodies or exception text that could contain request headers.
            log.warning('Rain transport failed: endpoint=%s phase=%s type=%s seconds=%.3f',
                        endpoint, phase, type(exc).__name__, time.monotonic()-started)
            self._discard(connection)
            raise YU28Error('雨28 连接失败，请稍后重试') from None
        except YU28Error:
            self._discard(connection)
            raise

    def _discard(self, connection):
        connection.close()
        self._local.connection = None
        with self._connections_lock:
            if connection in self._connections:
                self._connections.remove(connection)

    def close(self):
        with self._connections_lock:
            for connection in self._connections:
                connection.close()
            self._connections.clear()

    def fetch_daily_stats(self, *, day=None, start=None, end=None):
        if day and (start or end) or bool(start) != bool(end):
            raise ValueError('选择单日或完整日期区间')
        params = {}
        if day:
            params['date'] = date.fromisoformat(str(day)).isoformat()
        elif start and end:
            first, last = date.fromisoformat(str(start)), date.fromisoformat(str(end))
            if not 0 <= (last-first).days <= 30:
                raise ValueError('日期区间须为1～31天')
            params = {'from': first.isoformat(), 'to': last.isoformat()}
        payload = self._request_json('https://yu28.top/api/yk.json' + ('?' + urlencode(params) if params else ''))
        if start:
            identity = {'from': params['from'], 'to': params['to']}
        else:
            identity = {'date': params.get('date', datetime.now(BEIJING_TIME).date().isoformat())}
        if not isinstance(payload, dict) or any(payload.get(k) != v for k, v in identity.items()):
            raise YU28Error('雨28 统计日期与查询范围不一致')
        return dict(identity, data=_parse_counter_response(payload, '已开统计'))

    def fetch_hall(self, *, page=1, page_size=20, sort='rate20_desc', window=20, category='', query=''):
        if category and category not in CATEGORIES:
            raise ValueError('算法分类无效')
        if sort not in SORTS or type(window) is not int or window not in (20, 100):
            raise ValueError('算法排序或胜率窗口无效')
        params = dict(page=positive(page, '页码'), pageSize=positive(page_size, '每页条数'), sort=sort, window=window)
        if params['pageSize'] > 50:
            raise ValueError('每页最多50条')
        if category:
            params['category'] = category
        if query:
            params['q'] = str(query).strip()[:200]
        payload = parse_hall(self._request_json('https://yu28.top/api/dt.json?' + urlencode(params)))
        if payload['page'] != params['page'] or payload['pageSize'] != params['pageSize']:
            raise YU28Error('雨28 算法大厅分页与请求不一致')
        return payload

    def fetch_algorithm(self, value):
        identity = algorithm_id(value)
        return parse_detail(self._request_json('https://yu28.top/api/sf.json?' + urlencode({'id': identity})), identity)
