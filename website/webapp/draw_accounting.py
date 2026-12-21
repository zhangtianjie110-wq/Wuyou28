"""Local result evidence and preserved historical evidence keys."""
import json


PREFIX = 'web_draw_accounting:'
HELD = {'CANCEL_RESERVED','CANCEL_UNKNOWN','CANCEL_SENT','REBUILDING','REVIEW'}


def saved(db, identity):
    row=db.execute('SELECT value FROM config WHERE key=?',(PREFIX+str(identity),)).fetchone()
    return json.loads(row[0]) if row else None


def save(db, identity, evidence):
    db.execute('INSERT OR REPLACE INTO config(key,value) VALUES(?,?)',
               (PREFIX+str(identity),json.dumps(evidence,ensure_ascii=False,sort_keys=True)))
