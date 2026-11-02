"""Transactional settlement repair. Raw predictions/draws stay immutable.

Business callers must stop writers and create a verified online backup first.
Each derived-field correction retains its original complete row and evidence.
"""
from __future__ import annotations
import hashlib
import json
from datetime import datetime
from pathlib import Path
from .stats import evaluate_combo_prediction, normalize_result

SEMANTICS = 'single-combination-diagonal-v1'

def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))

def initialize(connection):
    connection.execute('''CREATE TABLE IF NOT EXISTS settlement_repair_journal (
        repair_key TEXT PRIMARY KEY, table_name TEXT NOT NULL, key_json TEXT NOT NULL,
        original_row TEXT NOT NULL, changes_json TEXT NOT NULL, evidence_json TEXT NOT NULL,
        semantics TEXT NOT NULL, applied INTEGER NOT NULL CHECK(applied IN (0,1)),
        recorded_at TEXT NOT NULL)''')

def _change(connection,table,key,row,changes,evidence):
    changes={k:v for k,v in changes.items() if row[k]!=v}
    if not changes: return False
    initialize(connection)
    signature=hashlib.sha256(canonical({'table':table,'key':key,'semantics':SEMANTICS}).encode()).hexdigest()
    existing=connection.execute('SELECT * FROM settlement_repair_journal WHERE repair_key=?',(signature,)).fetchone()
    payload={'key':key,'original':row,'changes':changes,'evidence':evidence}
    if existing:
        if existing['applied']: raise ValueError('previous repair no longer matches effective settlement')
        if existing['original_row']!=canonical(row) or existing['changes_json']!=canonical(changes):
            raise ValueError('repair evidence conflict')
        connection.execute('UPDATE settlement_repair_journal SET applied=1 WHERE repair_key=?',(signature,))
    else:
        connection.execute('INSERT INTO settlement_repair_journal VALUES (?,?,?,?,?,?,?,?,?)',
            (signature,table,canonical(key),canonical(row),canonical(changes),canonical(evidence),SEMANTICS,1,datetime.now().astimezone().isoformat()))
    # Identifiers are solely internal allowlisted call sites, values always parameters.
    where=' AND '.join(f'"{k}"=?' for k in key)
    sql=f'UPDATE "{table}" SET '+','.join(f'"{k}"=?' for k in changes)+' WHERE '+where
    cursor=connection.execute(sql,(*changes.values(),*key.values()))
    if cursor.rowcount!=1: raise ValueError('repair row disappeared')
    return True

def repair_production_issue(connection,issue,prediction_path,outcome_path):
    prediction=json.loads(Path(prediction_path).read_text(encoding='utf-8-sig'))
    outcome=json.loads(Path(outcome_path).read_text(encoding='utf-8-sig'))
    issue=str(issue)
    if str(prediction['issue'])!=issue or str(outcome['issue'])!=issue: raise ValueError('issue mismatch')
    period=connection.execute('SELECT * FROM production_periods WHERE issue=?',(int(issue),)).fetchone()
    if period is None: raise ValueError('missing original production period')
    if period['actual_result']!=outcome['number']: raise ValueError('outcome mismatch')
    digits,total=outcome['number'].split('=')
    actual=sum(int(v) for v in digits.split('+'))
    if len(digits.split('+'))!=3 or actual!=int(total) or any(not 0<=int(v)<=9 for v in digits.split('+')):
        raise ValueError('invalid raw draw')
    actual_combo=normalize_result(actual)
    if actual_combo!=period['actual_combination']: raise ValueError('actual classification mismatch')
    for field,path in [('prediction_sha256',prediction_path),('outcome_sha256',outcome_path)]:
        if period[field]!=hashlib.sha256(Path(path).read_bytes()).hexdigest(): raise ValueError('original file hash mismatch')
    if prediction['algorithm_hash']!=period['algorithm_set_sha256']: raise ValueError('algorithm hash mismatch')
    rows=prediction['records']
    if len(rows)!=100 or len({r['algorithm_id'] for r in rows})!=100: raise ValueError('incomplete raw prediction batch')
    stored={r['algorithm_id']:dict(r) for r in connection.execute('SELECT * FROM production_predictions WHERE issue=?',(int(issue),))}
    if len(stored)!=100: raise ValueError('incomplete stored batch')
    hits=misses=changed=0
    for record in rows:
        row=stored[record['algorithm_id']]
        value=record['local_prediction']
        if isinstance(value,bool) or not isinstance(value,int) or not 0<=value<=27: raise ValueError('invalid raw prediction')
        combo=normalize_result(value)
        if row['prediction']!=value or row['formula']!=record['formulaText'] or combo!=record['combination']:
            raise ValueError('raw prediction identity mismatch')
        result=evaluate_combo_prediction(combo,actual_combo)
        if result is None: raise ValueError('unjudgeable validated prediction')
        hits+=int(result); misses+=int(not result)
        changed+=int(_change(connection,'production_predictions',{'issue':int(issue),'algorithm_id':record['algorithm_id']},row,{'hit':int(result)},
            {'prediction_sha256':period['prediction_sha256'],'outcome_sha256':period['outcome_sha256'],'actual_result':outcome['number']}))
    return {'issue':issue,'valid':hits+misses,'hits':hits,'misses':misses,'changed':changed}

def repair_reconstructed_issue(connection,issue):
    run=connection.execute('SELECT * FROM vip100_reconstructed_runs WHERE target_issue=?',(int(issue),)).fetchone()
    if run is None: return {'issue':str(issue),'valid':0,'changed':0,'reason':'NOT_PRESENT'}
    actual=normalize_result(run['actual_combination'])
    hits=misses=changed=0
    for record in connection.execute('SELECT * FROM vip100_reconstructed_predictions WHERE target_issue=?',(int(issue),)).fetchall():
        row=dict(record); combo=normalize_result(row['combination'])
        result=evaluate_combo_prediction(combo,actual)
        if result is not None: hits+=int(result); misses+=int(not result)
        changed+=int(_change(connection,'vip100_reconstructed_predictions',{'target_issue':int(issue),'algorithm_id':row['algorithm_id']},row,{'hit':None if result is None else int(result)},
            {'actual_result':run['actual_result'],'actual_combination':run['actual_combination'],'input_snapshot_hash':run['input_snapshot_hash']}))
    return {'issue':str(issue),'valid':hits+misses,'hits':hits,'misses':misses,'changed':changed}

def repair_local_issue(connection,issue):
    draw=connection.execute('SELECT * FROM yu28_draws WHERE nbr=?',(str(issue),)).fetchone()
    if draw is None: raise ValueError('missing authoritative draw')
    actual=normalize_result(draw['combination'])
    results=[]
    for record in connection.execute('SELECT * FROM predictions WHERE issue_no=?',(str(issue),)).fetchall():
        row=dict(record)
        counts={c:row[k] for c,k in [('大单','big_single'),('大双','big_double'),('小单','small_single'),('小双','small_double')]}
        valid=not row['is_invalid'] and actual is not None and all(isinstance(n,int) and n>=0 for n in counts.values())
        hits=sum(n for c,n in counts.items() if evaluate_combo_prediction(c,actual)) if valid else None
        total=sum(counts.values()) if valid else None
        changes={'correct_count':hits,'wrong_count':total-hits if valid else None}
        changed=_change(connection,'predictions',{'id':row['id']},row,changes,{'draw':dict(draw),'valid_count':total})
        results.append({'issue':str(issue),'valid':total,'hits':hits,'misses':changes['wrong_count'],'changed':changed})
    return results

def rollback(connection):
    """Restore only journalled derived fields; refuse if later data changed."""
    initialize(connection); count=0
    for entry in connection.execute('SELECT * FROM settlement_repair_journal WHERE applied=1').fetchall():
        row=json.loads(entry['original_row']); changes=json.loads(entry['changes_json']); key=json.loads(entry['key_json'])
        table=entry['table_name']
        allowed={'production_predictions':{'issue','algorithm_id'},'vip100_reconstructed_predictions':{'target_issue','algorithm_id'},'predictions':{'id'}}
        if table not in allowed or set(key)!=allowed[table] or not set(changes).issubset({'hit','correct_count','wrong_count'}): raise ValueError('invalid repair journal')
        where=' AND '.join(f'"{k}"=?' for k in key)
        current=connection.execute(f'SELECT * FROM "{table}" WHERE '+where,tuple(key.values())).fetchone()
        expected={**row,**changes}
        if current is None or dict(current)!=expected: raise ValueError('row changed after repair; rollback refused')
        connection.execute(f'UPDATE "{table}" SET '+','.join(f'"{k}"=?' for k in changes)+' WHERE '+where,(*[row[k] for k in changes],*key.values()))
        connection.execute('UPDATE settlement_repair_journal SET applied=0 WHERE repair_key=?',(entry['repair_key'],)); count+=1
    return count
