"""Read-only public historical results; never sends Rain keys or predictions."""
import hashlib
import http.client
import json
from pathlib import Path
import re

from app.yu28 import parse_latest_response

URL = 'https://pc2868.com/api.php?act=history&limit=15000'
SOURCE = 'pc2868:history'
SNAPSHOT = Path(__file__).with_name('history_recovery_20261129.json')
SNAPSHOT_SHA256 = 'd1d2ae3d58c371343b55c1a009b36de6068c39a6c3ed2d4d10362667489dc7d5'
MAX_BYTES = 4_000_000


def parse_history(raw):
    payload = json.loads(raw)
    if (not isinstance(payload, dict) or type(payload.get('status')) is not int
            or payload['status'] != 1 or not isinstance(payload.get('data'), list)
            or not 1 <= len(payload['data']) <= 15000
            or type(payload.get('total')) is not int or payload['total'] != len(payload['data'])):
        raise ValueError('备用开奖历史格式无效')
    rows = {}
    for item in payload['data']:
        issue = item.get('expect')
        if type(issue) is not int or issue <= 0 or str(issue) in rows:
            raise ValueError('备用开奖期号无效或重复')
        number = item.get('opencode')
        if not isinstance(number, str) or not re.fullmatch(r'[0-9]\+[0-9]\+[0-9]', number):
            raise ValueError('备用开奖号码无效')
        total = sum(map(int, number.split('+')))
        row = dict(nbr=str(issue),time=item.get('opentime'),number=f'{number}={total}',
                   combination=('小' if total <= 13 else '大')+('双' if total % 2 == 0 else '单'))
        parse_latest_response(dict(countdown='',data=[row]))
        rows[row['nbr']] = row
    return rows, hashlib.sha256(raw).hexdigest()


class PublicHistoryClient:
    def snapshot(self):
        raw = SNAPSHOT.read_bytes()
        if hashlib.sha256(raw).hexdigest() != SNAPSHOT_SHA256:
            raise ValueError('原始开奖恢复快照校验失败')
        return parse_history(raw)

    def fetch(self):
        connection = http.client.HTTPSConnection('pc2868.com', timeout=8)
        try:
            connection.request('GET', '/api.php?act=history&limit=15000',
                headers={'Accept':'application/json','User-Agent':'Wuyou28/2.0'})
            response = connection.getresponse()
            raw = response.read(MAX_BYTES+1)
            if response.status != 200 or len(raw) > MAX_BYTES:
                raise ValueError('备用开奖历史读取失败')
            return parse_history(raw)
        finally:
            connection.close()


def verified_repair(store, rows, issue):
    """Import only an anchored missing interval, checking nearby saved overlaps."""
    issue = int(issue)
    if str(issue) not in rows:
        return [], 0
    if store.history_blocker():
        raise ValueError('现有开奖记录存在冲突，备用恢复等待核实')
    first,last = min(map(int,rows)),max(map(int,rows))
    with store.connect() as db:
        known = {int(r['nbr']):dict(r) for r in db.execute(
            'SELECT * FROM draws WHERE CAST(nbr AS INTEGER) BETWEEN ? AND ?', (first,last))}
    before = [i for i in known if i < issue]
    after = [i for i in known if i > issue]
    if not before or not after:
        return [], 0
    lower,upper = max(before),min(after)
    context = [i for i in known if lower-20 <= i <= upper+20]
    if sum(i <= lower for i in context) < 2 or sum(i >= upper for i in context) < 2:
        raise ValueError('备用开奖缺少足够的前后已存记录用于核对')
    for i in context:
        candidate = rows.get(str(i))
        if candidate is None or any(candidate[n] != known[i][n] for n in ('time','number','combination')):
            raise ValueError('备用开奖与已存记录不一致：第 '+str(i)+' 期')
    segment = sorted((r for i,r in rows.items() if lower <= int(i) <= upper),key=lambda r:int(r['nbr']))
    if (len(segment) != upper-lower+1 or any(b['time'] <= a['time']
            for a,b in zip(segment,segment[1:]))):
        raise ValueError('备用开奖补齐区间不连续或时间乱序')
    missing = [r for r in segment if int(r['nbr']) not in known]
    return missing, len(context)
