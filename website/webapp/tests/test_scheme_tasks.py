from .vip_support import grant_vip
import sqlite3

import pytest
from fastapi.testclient import TestClient

from webapp.store import WebStore
from .samples import PASSWORD, SampleClient
from .test_website import site, login


BODY = {'name': ' 组合与尾数 ', 'selection': ['combo:big-odd', 'tail:9', 'sum:0']}






def test_create_and_add_rolls_back_scheme_if_task_insert_fails(tmp_path):
    store = WebStore(tmp_path/'atomic')
    with store.connect() as db:
        db.execute("CREATE TRIGGER reject_task BEFORE INSERT ON tasks BEGIN SELECT RAISE(ABORT, 'test failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        store.add_scheme_task(name='不能留半成品', selection=['sum:0'])
    assert store.schemes() == [] and store.tasks() == []


def test_legacy_task_migration_preserves_task_records_and_ids(tmp_path):
    root = tmp_path/'legacy'
    root.mkdir()
    with sqlite3.connect(root/'website.sqlite3') as db:
        db.execute('''CREATE TABLE tasks(id INTEGER PRIMARY KEY AUTOINCREMENT, algorithm_id INTEGER NOT NULL,
            name TEXT NOT NULL,min_rate INTEGER NOT NULL,window INTEGER NOT NULL,state TEXT NOT NULL,created REAL NOT NULL)''')
        db.execute("INSERT INTO tasks VALUES(7,909,'原算法',70,20,'paused',123)")
        db.execute('''CREATE TABLE task_records(task_id INTEGER NOT NULL,issue TEXT NOT NULL,prediction TEXT NOT NULL,
            captured REAL NOT NULL,hit INTEGER,number TEXT NOT NULL DEFAULT '',PRIMARY KEY(task_id,issue))''')
        db.execute("INSERT INTO task_records VALUES(7,'1000','大',124,1,'1+6+7=14')")
    store = WebStore(root)
    assert store.tasks()[0]['id'] == 7 and store.tasks()[0]['algorithm_id'] == 909
    assert store.tasks()[0]['scheme_id'] is None
    assert store.task_records(7)[0]['hit'] == 1
    created = store.add_scheme_task(name='新方案', selection=['tail:9'])
    assert created['id'] > 7
    reopened = WebStore(root)
    assert len(reopened.tasks()) == 2 and reopened.task_records(7)[0]['issue'] == '1000'
