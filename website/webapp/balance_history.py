"""Durable, account-scoped balance evidence; never infer balances from orders."""
import json
import math
import time
from decimal import Decimal, InvalidOperation


def observation(sample, account_id=None, chat_id=None):
    if not isinstance(sample,dict):return None
    account=str(account_id or sample.get('account_id') or '')
    chat=str(chat_id or sample.get('chat_id') or '')
    value,stamp=sample.get('current_balance'),sample.get('observed_at')
    if not account.isdecimal() or not chat.isdecimal() or int(account)<=0 or int(chat)<=0:return None
    if type(stamp) not in (int,float) or not math.isfinite(stamp) or not 0<stamp<=time.time()+5:return None
    if type(value) not in (int,float) or not math.isfinite(value) or value<0:return None
    try:
        exact=Decimal(str(value))*100
        cents=int(exact)
        if exact!=cents or cents>99_999_999_999_999:return None
    except (ValueError,OverflowError,InvalidOperation):return None
    currency=sample.get('currency','CNY')
    if currency!='CNY':return None
    message_id=sample.get('message_id',0)
    if type(message_id) is not int or not 0<=message_id<2**63:return None
    revision=sample.get('edit_date',0)
    if type(revision) not in (int,float) or not math.isfinite(revision):return None
    source=sample.get('balance_source','snapshot')
    if source not in ('message','button','snapshot'):return None
    return (account,chat,currency,float(stamp),cents,message_id,float(revision),source,time.time())


def _insert(db,row):
    if row is not None:
        db.execute('''INSERT OR IGNORE INTO web_balance_history
            (account_id,chat_id,currency,observed_at,balance_cents,message_id,edit_date,source,recorded_at)
            VALUES(?,?,?,?,?,?,?,?,?)''',row)


def install(db):
    """Additive runtime initialization; seed only the saved, real balance evidence."""
    db.execute('''CREATE TABLE IF NOT EXISTS web_balance_history (
        account_id TEXT NOT NULL, chat_id TEXT NOT NULL, currency TEXT NOT NULL,
        observed_at REAL NOT NULL, balance_cents INTEGER NOT NULL CHECK(balance_cents>=0),
        message_id INTEGER NOT NULL, edit_date REAL NOT NULL, source TEXT NOT NULL,
        recorded_at REAL NOT NULL,
        PRIMARY KEY(account_id,chat_id,currency,observed_at,message_id,source))''')
    # The saved latest snapshot is the only recoverable evidence on disk in old releases.
    for key,encoded in db.execute("SELECT key,value FROM config WHERE key LIKE 'web_balance:%'").fetchall():
        parts=key.split(':')
        if len(parts)!=3:continue
        try:sample=json.loads(encoded)
        except (ValueError,TypeError):continue
        if not isinstance(sample,dict):continue
        if str(sample.get('account_id',parts[1]))!=parts[1] or str(sample.get('chat_id',parts[2]))!=parts[2]:continue
        _insert(db,observation(sample,parts[1],parts[2]))
