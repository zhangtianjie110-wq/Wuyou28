"""Snapshot checks for persisted occurrence indexes. No rebuilding or trading."""
import json
import time


def index_faults(db,key,state):
    faults=[]
    try:
        count,low,high,distinct,last=db.execute('SELECT count(*),min(ordinal),max(ordinal),count(DISTINCT ordinal),max(issue) FROM occurrence_hits WHERE key=?',(key,)).fetchone()
        if count!=state['hits'] or (count and (low!=1 or high!=count or distinct!=count)):
            faults.append('OCCURRENCE_ORDINAL_MISMATCH')
        checkpoint=state['last']
        source=db.execute('SELECT issue,time,number,total FROM occurrence_draws WHERE issue=?',(checkpoint[0],)).fetchone()
        if source is None or list(source)!=checkpoint:faults.append('CHECKPOINT_SOURCE_MISMATCH')
        if last is not None:
            latest=db.execute('SELECT end,gap FROM occurrence_hits WHERE key=? ORDER BY issue DESC LIMIT 1',(key,)).fetchone()
            if last>checkpoint[0] or json.loads(latest[0])!=state['previous']:
                faults.append('LATEST_COMPLETION_MISMATCH')
            actual=db.execute('SELECT issue,time,number,total FROM occurrence_draws WHERE issue=?',(last,)).fetchone()
            if actual is None or list(actual)!=state['previous']:faults.append('COMPLETION_SOURCE_MISMATCH')
        elif state['previous'] is not None:faults.append('LATEST_COMPLETION_MISSING')
    except (KeyError,ValueError,TypeError,IndexError):
        faults.append('CHECKPOINT_INVALID')
    return list(dict.fromkeys(faults))


def check_history(store,*,requires_full=False):
    """Every existing index is checked; a lazily built older index is not corrupt."""
    result=dict(ok=True,checked_at=time.time(),indexed=0,lagging=0,failures=[])
    with store.connect() as db:
        if not db.in_transaction:db.execute('BEGIN')
        tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'occurrence_draws','occurrence_hits','occurrence_checkpoints'}<=tables:
            return dict(result,ok=False,state='not_initialized')
        first,last,count=db.execute('SELECT min(issue),max(issue),count(*) FROM occurrence_draws').fetchone()
        result['raw']=dict(first=first,last=last,count=count)
        if not count or count!=last-first+1 or (requires_full and first!=1):
            result['failures'].append(dict(code='RAW_HISTORY_INCOMPLETE'))
        for key,raw in db.execute('SELECT key,state FROM occurrence_checkpoints'):
            result['indexed']+=1
            try:
                state=json.loads(raw);faults=index_faults(db,key,state)
                if last is not None and state['last'][0]<last:result['lagging']+=1
                if first is not None and state['reference']!=first:faults.append('REFERENCE_REQUIRES_REBUILD')
            except (KeyError,ValueError,TypeError,IndexError):faults=['CHECKPOINT_INVALID']
            result['failures'].extend(dict(key=key,code=code) for code in faults)
    result['failure_count']=len(result['failures'])
    result['failures']=result['failures'][:30]
    result['ok']=result['failure_count']==0
    result['state']='consistent' if result['ok'] else 'inconsistent'
    return result
