"""Read existing server databases without application startup, RPCs or migrations.

Run with --full-history for a streaming archive/raw/index replay of one condition.
"""
import argparse
from contextlib import contextmanager,closing
import json
from pathlib import Path
import sqlite3
import time

from app.yu28_store import cache_key
from .combination_runtime import features
from .execution_verification import verify_task
from .execution_audit import timeline
from .history_integrity import check_history
from .draw_execution import order_select,comparison_problem,refund_evidence


class AuditFailure(Exception):
    def __init__(self,stage,error):
        self.stage,self.error=stage,error
        super().__init__(stage)


@contextmanager
def step(stage):
    try:yield
    except AuditFailure:raise
    except Exception as error:raise AuditFailure(stage,error) from error


def failure(error):
    """Report operation and OS codes, never exception text or private paths."""
    stage=error.stage if isinstance(error,AuditFailure) else 'audit'
    error=error.error if isinstance(error,AuditFailure) else error
    result=dict(error=type(error).__name__,stage=stage)
    for name in ('errno','winerror','sqlite_errorname'):
        value=getattr(error,name,None)
        if isinstance(value,(int,str)):result[name]=value
    frame=error.__traceback__
    while frame:
        path=Path(frame.tb_frame.f_code.co_filename)
        if path.parent.name=='webapp' and path.suffix=='.py':
            result['location']=path.name+':'+str(frame.tb_lineno)
        frame=frame.tb_next
    return result


@contextmanager
def readonly(path):
    path=Path(path).resolve()
    if not path.is_file():raise ValueError('Database not found')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=30)) as db:
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA query_only=ON');db.execute('BEGIN')
        yield db


class Ledger:
    def __init__(self,path):self.path=Path(path)
    def connect(self):return readonly(self.path)
    def cached(self,endpoint,**params):
        with self.connect() as db:
            row=db.execute('SELECT payload,captured_at FROM responses WHERE key=?',(cache_key(endpoint,params),)).fetchone()
        return (json.loads(row[0]),row[1]) if row else (None,'')
    def draws(self,*,issue='',page_size=1):
        with self.connect() as db:
            rows=db.execute('SELECT * FROM draws'+(' WHERE nbr=?' if issue else '')+
                            ' ORDER BY length(nbr) DESC,nbr DESC LIMIT ?',
                            (str(issue),page_size) if issue else (page_size,)).fetchall()
        return dict(items=[dict(row) for row in rows])


def full_history(store,archive,key,*,notify=None):
    """Replay immutable completed occurrences, not historical bet decisions."""
    with step('history_model_read'):
        model=json.loads(Path(__file__).with_name('combination_model.json').read_text(encoding='utf-8'))
    config=next((r['config'] for r in model['routes'] if r['config']['key']==key),None)
    if config is None:raise ValueError('Unknown condition')
    result=dict(key=key,read_only=True,errors=[],error_count=0)
    def fault(code,issue=None):
        result['error_count']+=1
        if len(result['errors'])<20:result['errors'].append(dict(code=code,issue=issue))
    with step('history_replay'),store.connect() as db,readonly(archive) as source:
        first,last,count=db.execute('SELECT min(issue),max(issue),count(*) FROM occurrence_draws').fetchone()
        a_first,a_last,a_count=source.execute('SELECT min(CAST(issue AS INTEGER)),max(CAST(issue AS INTEGER)),count(*) FROM draws').fetchone()
        if not count or first!=1 or count!=last-first+1:fault('RAW_HISTORY_INCOMPLETE')
        if not a_count or a_first!=1 or a_count!=a_last-a_first+1:fault('ARCHIVE_HISTORY_INCOMPLETE')
        if not count or not a_count:return dict(result,ok=False)
        common=min(last,a_last)
        declared=next(row['type'] for row in source.execute('PRAGMA table_info(draws)') if row['name']=='issue')
        order='issue' if 'INT' in declared.upper() else 'CAST(issue AS INTEGER)'
        raw_rows=db.execute('SELECT issue,time,number,total FROM occurrence_draws ORDER BY issue')
        archive_rows=iter(source.execute('SELECT issue,number,total FROM draws WHERE '+order+'<=? ORDER BY '+order,(common,)))
        checkpoint=db.execute('SELECT state FROM occurrence_checkpoints WHERE key=?',(key,)).fetchone()
        state=json.loads(checkpoint[0]) if checkpoint else None
        if state is None:fault('INDEX_NOT_BUILT')
        indexed=iter(db.execute('SELECT ordinal,issue,start,end,gap FROM occurrence_hits WHERE key=? ORDER BY issue',(key,)))
        ordinal=0;previous=None;leg=0;start=None;indexed_seen=0;raw_seen=0;prior_issue=None
        for record in raw_rows:
            row=list(record);raw_seen+=1
            if notify and raw_seen%500000==0:notify('history_replay',processed=raw_seen,total=count)
            if prior_issue is not None and row[0]!=prior_issue+1:fault('RAW_GAP',row[0])
            prior_issue=row[0]
            if row[0]<=common:
                other=next(archive_rows,None)
                if other is None or (row[0],row[2],row[3])!=(int(other[0]),str(other[1]).split('=')[0].replace(' ',''),other[2]):
                    fault('ARCHIVE_RAW_MISMATCH',row[0])
            # The first source row is the predecessor, not an observed round.
            if row[0]==first:continue
            if leg==0:start=row
            hit=features(row)[config['types'][leg]]==str(config['seq'][leg])
            if hit and leg==len(config['types'])-1:
                ordinal+=1;gap=row[0]-previous[0] if previous else None
                if state and row[0]<=state['last'][0]:
                    actual=next(indexed,None);indexed_seen+=1
                    expected=(ordinal,row[0],start,row,gap)
                    if actual is None or (actual[0],actual[1],json.loads(actual[2]),json.loads(actual[3]),actual[4])!=expected:
                        fault('REPLAY_INDEX_MISMATCH',row[0])
                previous=row;leg=0
            elif hit:leg+=1
            else:leg=0
        if next(archive_rows,None) is not None:fault('ARCHIVE_RAW_MISMATCH')
        if state and (next(indexed,None) is not None or indexed_seen!=state['hits']):fault('INDEX_TOTAL_MISMATCH')
        result.update(ok=result['error_count']==0,raw_rows=raw_seen,last_issue=last,archive_last=a_last,
                      compared_through=common,indexed_through=state['last'][0] if state else None,
                      indexed_total=state['hits'] if state else None,replayed_total=ordinal,last_completion=previous)
    return result


def inspect(data,*,archive=None,key='triple:902',deep=False,notify=None):
    with step('data_root'):
        root=Path(data).resolve();central=Ledger(root/'website.sqlite3')
    if notify:notify('history_metadata')
    with step('history_metadata'):
        result=dict(read_only=True,checked_at=time.time(),history=check_history(central,requires_full=True),workspaces=[])
    if deep:
        if archive is None:raise ValueError('Full history comparison requires archive')
        if notify:notify('history_replay')
        result['history_replay']=full_history(central,archive,key,notify=notify)
    with step('workspace_discovery'):
        paths=[central.path]+sorted((root/'users').glob('*/website.sqlite3'))
    if notify:notify('task_verification',workspaces=len(paths))
    for path in paths:
        store=Ledger(path)
        with step('workspace_summary'),store.connect() as db:
            task_ids=[row[0] for row in db.execute("SELECT t.id FROM tasks t JOIN web_task_runs r ON t.id=r.task_id WHERE json_extract(r.settings,'$.combination') IS NOT NULL ORDER BY t.id")]
            pending=db.execute("SELECT count(*) FROM web_task_orders WHERE pnl IS NULL AND delivery!='NOT_SENT' AND acceptance!='REJECTED'").fetchone()[0]
            active=db.execute('SELECT count(*) FROM web_task_runs WHERE armed=1').fetchone()[0]
            tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            unresolved=[dict(row) for row in db.execute('''SELECT o.id,o.task_id,o.issue,o.delivery,o.acceptance,
                o.amount AS amount_cents,o.outcome,o.pnl AS pnl_cents,
                o.settlement_rule,o.actual_rule,
                CASE WHEN o.bot_receipt_id>0 OR EXISTS(SELECT 1 FROM config WHERE key='web_recent_accept:'||o.id) THEN 1 ELSE 0 END AS has_acceptance_evidence,
                d.outcome AS draw_outcome,d.pnl AS draw_pnl_cents,d.actual AS draw_actual,
                CASE WHEN o.run_id=r.run_id THEN 1 ELSE 0 END AS in_saved_run
                FROM web_task_orders o LEFT JOIN web_task_runs r ON o.task_id=r.task_id
                LEFT JOIN web_task_draw_results d ON d.order_id=o.id
                WHERE o.pnl IS NULL AND o.delivery!='NOT_SENT' AND o.acceptance!='REJECTED'
                ORDER BY o.id LIMIT 50''')]
            problems=[];problem_count=0;refunds=[];refund_count=0
            for row in db.execute(order_select()+"WHERE EXISTS (SELECT 1 FROM web_task_draw_results WHERE order_id=web_task_orders.id) ORDER BY id"):
                proof=refund_evidence(dict(row))
                if proof:
                    refund_count+=1
                    if len(refunds)<50:refunds.append(proof)
                problem=comparison_problem(dict(row))
                if problem:
                    problem_count+=1
                    if len(problems)<50:problems.append(problem)
        workspace=dict(database=path.relative_to(root).as_posix(),active_runs=active,unresolved_orders=pending,
                       unresolved_items=unresolved,comparison_problem_count=problem_count,comparison_problems=problems,
                       recorded_refund_count=refund_count,recorded_refunds=refunds,
                       timeline_available='web_execution_events' in tables,tasks=[])
        for identity in task_ids:
            try:
                item=verify_task(store,central,identity)
                if workspace['timeline_available']:item['timeline']=timeline(store,central,identity,limit=50)
                workspace['tasks'].append(item)
            except Exception as error:workspace['tasks'].append(dict(task_id=identity,**failure(error)))
        result['workspaces'].append(workspace)
    result['checks']=dict(history=result['history']['ok'],
        history_replay=result.get('history_replay',{'ok':True})['ok'],
        tasks_paused=all(not w['active_runs'] for w in result['workspaces']),
        settlements=all(not w['unresolved_orders'] for w in result['workspaces']),
        ledger_comparison=all(not w['comparison_problem_count'] for w in result['workspaces']),
        task_evaluation=all(not t.get('error') and t.get('decision')!='review' for w in result['workspaces'] for t in w['tasks']))
    result['ok']=all(result['checks'].values())
    result['betting_authorized']=False
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',required=True);parser.add_argument('--archive')
    parser.add_argument('--key',default='triple:902');parser.add_argument('--full-history',action='store_true')
    parser.add_argument('--progress',action='store_true')
    args=parser.parse_args()
    def notify(stage,**values):
        print('READ-ONLY PROGRESS: '+json.dumps(dict(stage=stage,**values)),flush=True)
    try:report=inspect(args.data,archive=args.archive,key=args.key,deep=args.full_history,notify=notify if args.progress else None)
    except Exception as error:
        print(json.dumps(dict(read_only=True,**failure(error))));return 1
    print(json.dumps(report,ensure_ascii=True,indent=2));return 0 if report['ok'] else 2


if __name__=='__main__':raise SystemExit(main())
