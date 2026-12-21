"""Read-only TRON reconciliation. No wallet keys or outgoing transfers are used.

An invoice permanently reserves its exact amount; never recycle it for a later
customer. Settlement and extension are committed in one SQLite transaction.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING
import hashlib
import io
import json
import os
import re
import secrets
import threading
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ADDRESS = 'TEqhQ6z96Up9zwLgvA2ZJcMpGW4VzBMNZA'
USDT = 'TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t'
TRANSFER = 'ddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
PLANS = (('天卡', 1, 4), ('周卡', 7, 25), ('月卡', 30, 78), ('季卡', 90, 208), ('年卡', 365, 788))
ORDER_SECONDS = 1800
FINAL_SCAN_DELAY = 3600


class PaymentUnavailable(Exception):
    pass


def address_hex(address):
    alphabet = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
    value = 0
    for char in address:
        value = value * 58 + alphabet.index(char)
    raw = value.to_bytes(25, 'big')
    if raw[0] != 0x41 or hashlib.sha256(hashlib.sha256(raw[:-4]).digest()).digest()[:4] != raw[-4:]:
        raise ValueError('无效的TRON地址')
    return raw[:-4].hex()


def units(value):
    # No float conversion or truncation of fractional base units.
    if isinstance(value, bool) or not re.fullmatch(r'[0-9]{1,24}', str(value)):
        raise ValueError('无效的链上数量')
    return int(value)


class TronReader:
    def __init__(self):
        self.key = os.environ.get('WUYOU28_TRONGRID_API_KEY', '')

    def _request(self, path, params=None, body=None):
        url = 'https://api.trongrid.io' + path
        if params:
            url += '?' + urlencode(params)
        headers = {'Accept': 'application/json', 'User-Agent': 'Wuyou28-Membership/1.0'}
        if self.key:
            headers['TRON-PRO-API-KEY'] = self.key
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        try:
            with urlopen(Request(url, headers=headers, data=data), timeout=12) as response:
                raw = response.read(3_000_001)
                if len(raw) > 3_000_000:
                    raise ValueError('response too large')
                result = json.loads(raw)
            if not isinstance(result, dict) or result.get('success') is False:
                raise ValueError('upstream rejected query')
            return result
        except Exception as exc:
            raise PaymentUnavailable('链上查询暂时不可用，系统会自动重试') from exc

    def transfers(self, method, address, start_ms, end_ms):
        path = f'/v1/accounts/{address}/transactions' + ('/trc20' if method == 'usdt' else '')
        params = dict(only_confirmed='true', only_to='true', limit=200,
                      order_by='block_timestamp,asc', min_timestamp=start_ms, max_timestamp=end_ms)
        if method == 'usdt':
            params['contract_address'] = USDT
        seen = set()
        for _ in range(50):
            result = self._request(path, params)
            if result.get('success') is not True or not isinstance(result.get('data'), list):
                raise PaymentUnavailable('链上数据不完整，系统会自动重试')
            yield from result['data']
            meta = result.get('meta', {})
            if not meta.get('links', {}).get('next'):
                return
            fingerprint = meta.get('fingerprint')
            if not isinstance(fingerprint, str) or not fingerprint or fingerprint in seen:
                raise PaymentUnavailable('链上分页未完成，系统会自动重试')
            seen.add(fingerprint)
            # Never follow an upstream-supplied URL or send the API key elsewhere.
            params['fingerprint'] = fingerprint
        raise PaymentUnavailable('链上记录较多，暂未完成核验')

    def proof(self, txid):
        return self._request('/walletsolidity/gettransactioninfobyid', body={'value': txid})

    def trx_rate(self):
        try:
            request = Request('https://api.binance.com/api/v3/ticker/price?symbol=TRXUSDT',
                              headers={'Accept': 'application/json', 'User-Agent': 'Wuyou28-Membership/1.0'})
            with urlopen(request, timeout=10) as response:
                data = json.loads(response.read(4096))
            value = Decimal(str(data['price']))
            if data['symbol'] != 'TRXUSDT' or not value.is_finite() or not Decimal('0.0001') < value < 100:
                raise ValueError('invalid price')
            return value
        except Exception as exc:
            raise PaymentUnavailable('TRX汇率暂时无法获取，请稍后重试或使用USDT') from exc


@dataclass(frozen=True)
class Transfer:
    txid: str
    amount: int
    timestamp: int


class PaymentService:
    def __init__(self, store, reader=None, clock=time.time):
        self.store, self.reader, self.clock = store, reader or TronReader(), clock
        self.lock = threading.Lock()
        self.last_poll = -float('inf')
        self.last_checked = None
        self.last_error = ''
        self.worker = None
        self.stopping = threading.Event()
        with store.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS vip_orders (
                    id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
                    plan INTEGER NOT NULL, name TEXT NOT NULL, days INTEGER NOT NULL,
                    price_usdt INTEGER NOT NULL, method TEXT NOT NULL, address TEXT NOT NULL,
                    amount_units INTEGER NOT NULL, rate TEXT NOT NULL,
                    created REAL NOT NULL, expires REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending', cancelled REAL,
                    scan_complete INTEGER NOT NULL DEFAULT 0,
                    txid TEXT UNIQUE, paid REAL, vip_expires REAL,
                    UNIQUE(method,address,amount_units));
                CREATE INDEX IF NOT EXISTS vip_order_owner ON vip_orders(user_id,created DESC);
                CREATE INDEX IF NOT EXISTS vip_order_scan ON vip_orders(scan_complete,method);
                CREATE UNIQUE INDEX IF NOT EXISTS vip_one_pending ON vip_orders(user_id) WHERE status='pending';
            ''')

    def _public(self, row):
        if row is None:
            return None
        data = dict(row)
        data['amount'] = format(Decimal(data.pop('amount_units')) / 1_000_000, '.6f')
        data['currency'] = 'USDT' if data['method'] == 'usdt' else 'TRX'
        data['server_time'] = self.clock()
        data['checkout_url'] = '/vip/checkout/' + data['id']
        data['qr_url'] = '/api/vip/orders/' + data['id'] + '/qr'
        data['last_checked'] = self.last_checked
        data['verification_error'] = self.last_error
        return data

    def create(self, user_id, plan, method):
        if type(plan) is not int or not 0 <= plan < len(PLANS) or method not in ('usdt', 'trx'):
            raise ValueError('请选择有效的会员套餐和支付方式')
        current = self.current(user_id)
        if current:
            if current['plan'] == plan and current['method'] == method:
                return current
            raise ValueError('你有一笔待支付订单，请先完成或取消后再更换套餐')
        rate = Decimal(1) if method == 'usdt' else self.reader.trx_rate()
        name, days, price = PLANS[plan]
        now = self.clock()
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE vip_orders SET status='expired' WHERE status='pending' AND expires<=?", (now,))
            if not db.execute('SELECT 1 FROM users WHERE id=? AND disabled=0', (user_id,)).fetchone():
                raise ValueError('账号不可用')
            existing = db.execute("SELECT * FROM vip_orders WHERE user_id=? AND status='pending'", (user_id,)).fetchone()
            if existing:
                if existing['plan'] == plan and existing['method'] == method:
                    return self._public(existing)
                raise ValueError('你有一笔待支付订单，请先完成或取消')
            if db.execute('SELECT count(*) FROM vip_orders WHERE user_id=? AND created>?', (user_id, now-3600)).fetchone()[0] >= 10:
                raise ValueError('创建订单过于频繁，请稍后再试')
            # A small discount identifies the invoice without charging above the plan.
            # Amounts stay reserved forever, including expired/cancelled invoices.
            candidates = list(range(1, 10000))
            secrets.SystemRandom().shuffle(candidates)
            reserved = {r[0] for r in db.execute('SELECT amount_units FROM vip_orders WHERE method=? AND address=?', (method, ADDRESS))}
            amount = next((int(((Decimal(price)-Decimal(offset)/1_000_000)/rate*1_000_000).to_integral_value(rounding=ROUND_CEILING))
                           for offset in candidates
                           if int(((Decimal(price)-Decimal(offset)/1_000_000)/rate*1_000_000).to_integral_value(rounding=ROUND_CEILING)) not in reserved), None)
            if amount is None:
                raise PaymentUnavailable('当前收款金额分配已满，请联系管理员增加收款地址')
            order_id = 'V' + secrets.token_hex(12)
            db.execute('INSERT INTO vip_orders(id,user_id,plan,name,days,price_usdt,method,address,amount_units,rate,created,expires) '
                       'VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                       (order_id,user_id,plan,name,days,price,method,ADDRESS,amount,str(rate),now,now+ORDER_SECONDS))
            row = db.execute('SELECT * FROM vip_orders WHERE id=?', (order_id,)).fetchone()
        return self._public(row)

    def get(self, user_id, order_id):
        with self.store.connect() as db:
            db.execute("UPDATE vip_orders SET status='expired' WHERE user_id=? AND id=? AND status='pending' AND expires<=?",
                       (user_id,order_id,self.clock()))
            row = db.execute('SELECT * FROM vip_orders WHERE user_id=? AND id=?', (user_id,order_id)).fetchone()
        return self._public(row)

    def current(self, user_id):
        with self.store.connect() as db:
            db.execute("UPDATE vip_orders SET status='expired' WHERE user_id=? AND status='pending' AND expires<=?", (user_id,self.clock()))
            row = db.execute("SELECT * FROM vip_orders WHERE user_id=? AND status='pending' ORDER BY created DESC LIMIT 1", (user_id,)).fetchone()
        return self._public(row)

    def cancel(self, user_id, order_id):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE vip_orders SET status='cancelled',cancelled=? WHERE user_id=? AND id=? AND status='pending'",
                       (self.clock(),user_id,order_id))
        return self.get(user_id,order_id)

    def qr(self, address):
        import qrcode
        result = io.BytesIO()
        qrcode.make(address).save(result, format='PNG')
        return result.getvalue()

    def candidate(self, method, address, raw):
        try:
            if method == 'usdt':
                token = raw.get('token_info', {})
                if (token.get('address') != USDT or token.get('decimals') != 6 or
                        raw.get('type') != 'Transfer' or raw.get('to') != address):
                    return None
                txid, amount = raw['transaction_id'], units(raw['value'])
            else:
                contracts = raw.get('raw_data', {}).get('contract', [])
                if len(contracts) != 1 or contracts[0].get('type') != 'TransferContract':
                    return None
                if not raw.get('ret') or any(r.get('contractRet') != 'SUCCESS' for r in raw['ret']):
                    return None
                data = contracts[0]['parameter']['value']
                if data.get('to_address','').lower() != address_hex(address):
                    return None
                txid, amount = raw['txID'], units(data['amount'])
            stamp = units(raw['block_timestamp'])
            if amount <= 0 or not re.fullmatch('[0-9a-f]{64}', txid):
                return None
            return Transfer(txid,amount,stamp)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            return None

    def verified(self, method, address, transfer):
        proof = self.reader.proof(transfer.txid)
        if proof.get('id') != transfer.txid or not proof.get('blockNumber'):
            raise PaymentUnavailable('交易正在等待链上确认，系统会自动重试')
        if proof.get('blockTimeStamp') != transfer.timestamp:
            raise PaymentUnavailable('链上交易时间尚未同步，系统会自动重试')
        if proof.get('result') == 'FAILED' or proof.get('receipt',{}).get('result','SUCCESS') != 'SUCCESS':
            return False
        if method == 'trx':
            return True  # Native contract and SUCCESS were checked above; proof is solidified.
        if proof.get('receipt',{}).get('result') != 'SUCCESS':
            return False
        contract = address_hex(USDT)[2:]
        destination = '0'*24 + address_hex(address)[2:]
        for log in proof.get('log', []):
            topics = log.get('topics', [])
            if (log.get('address','').lower() == contract and len(topics) == 3 and
                    topics[0].lower() == TRANSFER and topics[2].lower() == destination):
                try:
                    if int(log.get('data',''),16) == transfer.amount:
                        return True
                except (ValueError,TypeError):
                    pass
        return False

    def settle(self, order_id, transfer):
        now = self.clock()
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            order = db.execute('SELECT * FROM vip_orders WHERE id=?', (order_id,)).fetchone()
            if not order or order['status'] == 'paid' or order['scan_complete']:
                return False
            deadline = min(order['expires'], order['cancelled'] or order['expires'])
            if not order['created']*1000 <= transfer.timestamp <= deadline*1000 or order['amount_units'] != transfer.amount:
                return False
            if db.execute('SELECT 1 FROM vip_orders WHERE txid=?', (transfer.txid,)).fetchone():
                return False
            previous = db.execute('SELECT expires FROM vip_memberships WHERE user_id=?', (order['user_id'],)).fetchone()
            expiry = max(now, previous['expires'] if previous else 0) + order['days']*86400
            db.execute('INSERT INTO vip_memberships(user_id,expires) VALUES(?,?) '
                       'ON CONFLICT(user_id) DO UPDATE SET expires=excluded.expires', (order['user_id'],expiry))
            db.execute("UPDATE vip_orders SET status='paid',txid=?,paid=?,vip_expires=?,scan_complete=1 WHERE id=?",
                       (transfer.txid,now,expiry,order_id))
        return True

    def poll(self, force=False):
        if not self.lock.acquire(blocking=False):
            return
        try:
            if not force and time.monotonic()-self.last_poll < 15:
                return
            self.last_poll = time.monotonic()
            now = self.clock()
            with self.store.connect() as db:
                db.execute("UPDATE vip_orders SET status='expired' WHERE status='pending' AND expires<=?", (now,))
                rows = [dict(r) for r in db.execute('SELECT * FROM vip_orders WHERE scan_complete=0 ORDER BY created')]
            for method,address in sorted({(r['method'],r['address']) for r in rows}):
                invoices = [r for r in rows if r['method'] == method and r['address'] == address]
                # Rescan the full invoice window. This catches confirmations delayed
                # by provider outages, and survives a crash without losing a cursor.
                start = int(min(r['created'] for r in invoices)*1000)
                end = int(min(now,max(min(r['expires'],r['cancelled'] or r['expires']) for r in invoices))*1000)
                by_amount = {r['amount_units']:r for r in invoices}
                for raw in self.reader.transfers(method,address,start,end):
                    if self.stopping.is_set():
                        return
                    transfer = self.candidate(method,address,raw)
                    invoice = by_amount.get(transfer.amount) if transfer else None
                    if not invoice:
                        continue
                    deadline = min(invoice['expires'],invoice['cancelled'] or invoice['expires'])
                    if not invoice['created']*1000 <= transfer.timestamp <= deadline*1000:
                        continue
                    if self.verified(method,address,transfer):
                        self.settle(invoice['id'],transfer)
                if self.stopping.is_set():
                    return
                # Only finalize expired/cancelled windows after a successful full
                # rescan and an extra hour for solidity/indexing. Network failure
                # leaves them recoverable for the next run, including after restart.
                with self.store.connect() as db:
                    for invoice in invoices:
                        deadline = min(invoice['expires'],invoice['cancelled'] or invoice['expires'])
                        if now >= deadline+FINAL_SCAN_DELAY:
                            db.execute("UPDATE vip_orders SET scan_complete=1 WHERE id=? AND status IN ('expired','cancelled')", (invoice['id'],))
            self.last_checked, self.last_error = now, ''
        except Exception:
            self.last_error = '链上核验暂时不可用，系统会自动重试；请勿重复付款'
        finally:
            self.lock.release()

    async def start(self):
        if self.worker is None:
            self.worker = asyncio.create_task(self._loop(),name='vip-payment-reconciliation')

    async def _loop(self):
        while True:
            await asyncio.to_thread(self.poll)
            await asyncio.sleep(15)

    async def close(self):
        self.stopping.set()
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker,return_exceptions=True)
            self.worker = None
        # Cancelling to_thread does not stop its network request. Drain the last
        # bounded request before the application's data directory is released.
        await asyncio.to_thread(self.lock.acquire)
        self.lock.release()
