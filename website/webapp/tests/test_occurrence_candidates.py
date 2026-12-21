"""Independent scalar alignment, incremental checkpoints and exact fallback."""
from itertools import product
import random,sqlite3
import pytest
from webapp.occurrence_candidates import verified_candidates
from .test_combination_occurrences import rows,source


def scalar(data,matches,reference=None):
    first=data[0];reference=first[0] if reference is None else reference
    state=dict(reference=reference,last=first,leg=0,start=None,previous=None,hits=0);ends=[]
    for row in data[1:]:
        if state['leg']==0:state['start']=row
        if row[2] in matches[state['leg']]:
            state['leg']+=1
            if state['leg']==len(matches):
                state['leg']=0;state['hits']+=1;state['previous']=row;ends.append(row[0])
        else:state['leg']=0
        state['last']=row
    return state,ends


def database(data):
    db=sqlite3.connect(':memory:');db.execute('CREATE TABLE occurrence_draws(issue INTEGER PRIMARY KEY,time TEXT,number TEXT,total INTEGER)')
    db.execute('CREATE INDEX occurrence_draw_number ON occurrence_draws(number,issue)')
    db.executemany('INSERT INTO occurrence_draws VALUES(?,?,?,?)',data)
    return db


def test_exhaustive_overlap_and_every_short_checkpoint():
    checked=0
    for length in range(1,8):
        for bits in product(('0+0+0','1+0+0'),repeat=length):
            data=rows(bits,1)
            with database(data) as db:
                for sets in (({'0+0+0'},{'1+0+0'}),({'0+0+0'},{'0+0+0'}),({'0+0+0','1+0+0'},{'1+0+0'})):
                    expected,ends=scalar(data,sets)
                    for cut in range(length):
                        saved,_=scalar(data[:cut+1],sets)
                        result=verified_candidates(db,sets,saved,data[-1][0])
                        if result is not None:
                            assert result==( [end for end in ends if end>saved['last'][0]],(expected['leg'],expected['start'][0] if expected['start'] else None))
                            checked+=1
            db.close()
    assert checked>3000


def test_random_three_leg_anchors_sparse_gaps_and_partial_snapshots():
    rng=random.Random(20261122);numbers=['0+0+0','1+0+0','2+0+0','3+0+0']
    for _ in range(40):
        data=rows([rng.choice(numbers) for _ in range(120)],101)
        matches=tuple(set(rng.sample(numbers,rng.randrange(1,5))) for _ in range(3))
        expected,ends=scalar(data,matches)
        with database(data) as db:
            for cut in (0,1,2,3,8,31,117,119):
                saved,_=scalar(data[:cut+1],matches)
                result=verified_candidates(db,matches,saved,data[-1][0])
                if result is not None:
                    assert result==([end for end in ends if end>saved['last'][0]],(expected['leg'],expected['start'][0] if expected['start'] else None))
        db.close()


def test_ambiguous_repeating_alignment_uses_full_replay():
    data=rows(['1+0+0']*800,1);matches=({'1+0+0'},{'1+0+0'})
    with database(data) as db:
        saved,_=scalar(data[:1],matches)
        assert verified_candidates(db,matches,saved,data[-1][0]) is None
    db.close()


def test_candidate_volume_limit_falls_back_without_partial_results():
    data=rows(['0+0+0']+['1+0+0','2+0+0','0+0+0']*50001,1)
    matches=({'1+0+0'},{'2+0+0'})
    with database(data) as db:
        saved,_=scalar(data[:1],matches)
        assert verified_candidates(db,matches,saved,data[-1][0]) is None
    db.close()


def test_fast_builder_and_restart_preserve_all_checkpoint_fields(source):
    config,data,store,runtime,create=source
    config['research1086']=True
    # A repeated pattern forces fallback; a separating mismatch proves fast alignment.
    data[:]=rows(['0+0+0']+(['1+0+0','1+0+0','0+0+0']*40),1)
    matches=({'1+0+0'},{'1+0+0'})
    index=create();expected,ends=scalar(data,matches);actual=index.build(config)
    assert actual==expected
    data.extend(rows(['1+0+0'],data[-1][0]+1));expected,_=scalar(data,matches)
    assert create().build(config)==expected
    data.extend(rows(['1+0+0'],data[-1][0]+1));expected,ends=scalar(data,matches)
    index=create();assert index.build(config)==expected
    with store.connect() as db:
        assert [r[0] for r in db.execute('SELECT issue FROM occurrence_hits WHERE key=? ORDER BY issue',(config['key'],))]==ends
    assert index.result(config,100)['total']==len(ends)
