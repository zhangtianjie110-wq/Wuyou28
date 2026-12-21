"""Distinguish lazy checkpoints from corruption, and replay without database writes."""
import json
import sqlite3
import sys

import pytest

from webapp.history_integrity import check_history
from webapp.readonly_audit import full_history,Ledger,inspect,AuditFailure,failure
from webapp.tests.test_combination_occurrences import source,rows


def test_lazy_checkpoint_is_reported_as_lagging_not_corrupt(source):
    config,data,store,runtime,create=source
    index=create();index.build(config)
    assert check_history(store)['ok']
    data.append(rows(['1+0+0'],108)[0]);index.sync_source()
    report=check_history(store)
    assert report['ok'] and report['lagging']==1
    assert index.result(config,100)['last'][0]==107


@pytest.mark.parametrize('fault',['missing_hit','duplicate_ordinal','checkpoint_total','source_revision'])
def test_corrupt_index_is_reported_and_cannot_serve_plausible_incomplete_chart(source,fault):
    config,data,store,runtime,create=source
    index=create();index.build(config)
    with store.connect() as db:
        if fault=='missing_hit':db.execute('DELETE FROM occurrence_hits WHERE ordinal=2')
        elif fault=='duplicate_ordinal':db.execute('UPDATE occurrence_hits SET ordinal=1 WHERE ordinal=2')
        elif fault=='source_revision':db.execute("UPDATE occurrence_draws SET number='2+0+0',total=2 WHERE issue=106")
        else:
            state=json.loads(db.execute('SELECT state FROM occurrence_checkpoints').fetchone()[0]);state['hits']+=1
            db.execute('UPDATE occurrence_checkpoints SET state=?',(json.dumps(state),))
    report=check_history(store)
    assert not report['ok'] and report['failure_count']>0
    with pytest.raises(ValueError,match='不一致'):index.result(config,100)


def test_full_replay_matches_archive_and_indexes_without_startup_or_writes(source,tmp_path):
    config,data,store,runtime,create=source
    config.update(key='triple:902',types=['triple'],seq=['902'],theory=.001)
    data[:]=rows(['0+0+0','9+0+2','0+0+0','9+0+2','0+0+0'],1)
    index=create();index.build(config)
    archive=tmp_path/'archive.sqlite3'
    with sqlite3.connect(archive) as db:
        db.execute('CREATE TABLE draws(issue INTEGER PRIMARY KEY,draw_time TEXT,number TEXT,total INTEGER)')
        db.executemany('INSERT INTO draws VALUES(?,?,?,?)',data)
    readonly=Ledger(store.path)
    def dump():
        with store.connect() as db:return list(db.iterdump())
    before=dump()
    report=full_history(readonly,archive,config['key'])
    assert report['ok'] and report['indexed_total']==report['replayed_total']==2
    assert report['last_completion'][0]==4
    assert inspect(store.root,archive=archive,key=config['key'],deep=True)['read_only']
    assert dump()==before
    with sqlite3.connect(archive) as db:db.execute("UPDATE draws SET number='1+0+0',total=1 WHERE issue=3")
    report=full_history(readonly,archive,config['key'])
    assert not report['ok'] and report['errors'][0]==dict(code='ARCHIVE_RAW_MISMATCH',issue=3)
    assert dump()==before


def test_readonly_audit_never_creates_missing_database(tmp_path):
    root=tmp_path/'missing'
    with pytest.raises(AuditFailure):inspect(root)
    assert not root.exists()


def test_model_read_failure_reports_stage_and_os_codes_without_private_text(source,tmp_path,monkeypatch,capsys):
    from webapp import readonly_audit
    config,data,store,runtime,create=source
    index=create();index.build(config)
    original=readonly_audit.Path.read_text
    def unavailable(path,*args,**kwargs):
        if path.name=='combination_model.json':
            raise OSError(22,'secret-token-and-account-content',r'\\tsclient\C\private\combination_model.json')
        return original(path,*args,**kwargs)
    monkeypatch.setattr(readonly_audit.Path,'read_text',unavailable)
    monkeypatch.setattr(sys,'argv',['audit','--data',str(store.root),'--archive',str(tmp_path/'archive.sqlite3'),'--full-history'])
    assert readonly_audit.main()==1
    output=capsys.readouterr().out;report=json.loads(output)
    assert report['stage']=='history_model_read' and report['error']=='OSError' and report['errno']==22
    assert report['location'].startswith('readonly_audit.py:')
    assert 'secret-token' not in output and 'tsclient' not in output


def test_os_error_in_workspace_discovery_is_not_reported_as_success(source,monkeypatch):
    config,data,store,runtime,create=source
    index=create();index.build(config)
    def unavailable(*args,**kwargs):raise PermissionError(13,'private error')
    monkeypatch.setattr(Ledger,'connect',unavailable)
    with pytest.raises(AuditFailure) as caught:inspect(store.root)
    report=failure(caught.value)
    assert report['stage']=='history_metadata' and report['errno']==13


@pytest.mark.parametrize('corrupt',[False,True])
def test_command_distinguishes_consistent_history_from_unresolved_check(source,monkeypatch,capsys,corrupt):
    from webapp.readonly_audit import main
    config,data,store,runtime,create=source
    data[:]=rows(['0+0+0']+['1+0+0']*7,1)
    index=create();index.build(config)
    if corrupt:
        with store.connect() as db:db.execute('DELETE FROM occurrence_hits WHERE ordinal=2')
    with store.connect() as db:before=list(db.iterdump())
    monkeypatch.setattr(sys,'argv',['audit','--data',str(store.root)])
    assert main()==(2 if corrupt else 0)
    report=json.loads(capsys.readouterr().out)
    assert report['ok'] is not corrupt and report['read_only'] and not report['betting_authorized']
    assert report['checks']['history'] is not corrupt
    with store.connect() as db:assert list(db.iterdump())==before
