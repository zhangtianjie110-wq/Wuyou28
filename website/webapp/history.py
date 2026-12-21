"""Durable web history. Draws are shared; algorithm archives belong to each account."""
from __future__ import annotations

import hashlib
import json
import time

from app.yu28_openapi import parse_detail


class HistoryStore:
    def init_history(self):
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS history_repairs (
                    issue TEXT PRIMARY KEY, attempts INTEGER NOT NULL, retry_at REAL NOT NULL,
                    error TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS draw_evidence (
                    signature TEXT PRIMARY KEY, source TEXT NOT NULL, payload TEXT NOT NULL,
                    first_seen REAL NOT NULL, last_seen REAL NOT NULL, observations INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS draw_conflicts (
                    issue TEXT NOT NULL, signature TEXT NOT NULL, original TEXT NOT NULL,
                    incoming TEXT NOT NULL, source TEXT NOT NULL, first_seen REAL NOT NULL,
                    last_seen REAL NOT NULL, observations INTEGER NOT NULL,
                    PRIMARY KEY(issue,signature));
                CREATE TABLE IF NOT EXISTS history_recovery_state (
                    name TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS archive_algorithms (
                    algorithm_id INTEGER NOT NULL, version TEXT NOT NULL, name TEXT NOT NULL,
                    category TEXT NOT NULL, updated TEXT NOT NULL,
                    PRIMARY KEY(algorithm_id,version));
                CREATE TABLE IF NOT EXISTS algorithm_history (
                    algorithm_id INTEGER NOT NULL, version TEXT NOT NULL, issue TEXT NOT NULL,
                    prediction TEXT NOT NULL, number TEXT NOT NULL, time TEXT NOT NULL, hit INTEGER,
                    first_seen TEXT NOT NULL, settled_seen TEXT NOT NULL, origin TEXT NOT NULL,
                    conflict INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(algorithm_id,version,issue));
                CREATE INDEX IF NOT EXISTS algorithm_history_order
                    ON algorithm_history(algorithm_id,version,length(issue) DESC,issue DESC);
            ''')
            # Seed once from all remaining cached details without treating returned
            # history as a prediction observed before the draw.
            seeded = db.execute("SELECT value FROM config WHERE key='archive_seed_v1'").fetchone()
            cached = [] if seeded else db.execute(
                "SELECT payload,captured_at FROM responses WHERE key LIKE 'sf:%'").fetchall()
        for row in cached:
            payload = json.loads(row['payload'])
            self.archive_detail(payload, row['captured_at'])
        if not seeded:
            self.put('archive_seed_v1', True)

    def save(self, endpoint, params, payload):
        if endpoint == 'sf':
            parse_detail(payload, params['value'])
        stamp = super().save(endpoint, params, payload)
        if endpoint == 'sf':
            self.archive_detail(payload, stamp)
        return stamp

    def archive_detail(self, payload, stamp):
        payload = parse_detail(payload, payload['id'])
        identity = payload['id']
        # Name/category changes create a new visible series. The upstream does
        # not expose formula versions, so silent formula changes cannot be detected.
        version = hashlib.sha256(json.dumps([payload['name'], payload['category']],
            ensure_ascii=False).encode()).hexdigest()[:12]
        with self.connect() as db:
            db.execute('INSERT INTO archive_algorithms VALUES(?,?,?,?,?) '
                'ON CONFLICT(algorithm_id,version) DO UPDATE SET updated=excluded.updated',
                (identity, version, payload['name'], payload['category'], stamp))
            for row in payload['records']:
                old = db.execute('SELECT * FROM algorithm_history WHERE algorithm_id=? AND version=? AND issue=?',
                                 (identity, version, row['nbr'])).fetchone()
                if old is None:
                    db.execute('INSERT INTO algorithm_history VALUES(?,?,?,?,?,?,?,?,?,?,0)',
                        (identity, version, row['nbr'], row['predict'], row['number'], row['time'],
                         row['hit'], stamp, stamp if row['hit'] is not None else '',
                         'returned_history' if row['hit'] is not None else 'pending_seen'))
                elif old['prediction'] != row['predict'] or (old['hit'] is not None and
                        row['hit'] is not None and (old['hit'] != row['hit'] or old['number'] != row['number'])):
                    # Keep original evidence; inconsistent revisions never enter statistics.
                    db.execute('UPDATE algorithm_history SET conflict=1 WHERE algorithm_id=? AND version=? AND issue=?',
                               (identity, version, row['nbr']))
                elif old['hit'] is None and row['hit'] is not None:
                    db.execute('UPDATE algorithm_history SET number=?,time=?,hit=?,settled_seen=? '
                        'WHERE algorithm_id=? AND version=? AND issue=?',
                        (row['number'], row['time'], row['hit'], stamp, identity, version, row['nbr']))

    def archive_algorithms(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute('''SELECT a.*,
                count(CASE WHEN h.hit IS NOT NULL AND h.conflict=0 THEN 1 END) AS total,
                sum(h.conflict) AS conflicts
                FROM archive_algorithms a LEFT JOIN algorithm_history h
                ON a.algorithm_id=h.algorithm_id AND a.version=h.version
                GROUP BY a.algorithm_id,a.version ORDER BY a.updated DESC,a.algorithm_id''')]

    def history_quality(self, limit=50000):
        with self.connect() as db:
            issues = [int(row[0]) for row in db.execute(
                'SELECT nbr FROM draws ORDER BY length(nbr) DESC,nbr DESC LIMIT ?', (limit,))]
            total = db.execute('SELECT count(*) FROM draws').fetchone()[0]
            retries = db.execute('SELECT count(*) FROM history_repairs WHERE retry_at>?', (time.time(),)).fetchone()[0]
            conflicts = db.execute('SELECT count(DISTINCT issue) FROM draw_conflicts').fetchone()[0]
            conflict_issues = [r[0] for r in db.execute(
                'SELECT DISTINCT issue FROM draw_conflicts ORDER BY length(issue) DESC,issue DESC LIMIT 20')]
            recovery = {r[0]:json.loads(r[1]) for r in db.execute('SELECT name,payload FROM history_recovery_state')}
        missing = sum(max(0, a-b-1) for a, b in zip(issues, issues[1:]))
        gaps = [dict(first=str(b+1), last=str(a-1), count=a-b-1)
                for a, b in zip(issues, issues[1:]) if a>b+1]
        return dict(total=total, sample=len(issues), limit=limit, missing_issues=missing,
                    latest=str(issues[0]) if issues else '', earliest=str(issues[-1]) if issues else '',
                    retry_waiting=retries, gaps=gaps[:20], conflicts=conflicts,
                    conflict_issues=conflict_issues, recovery=recovery)

    def history_blocker(self):
        with self.connect() as db:
            row = db.execute('SELECT issue FROM draw_conflicts ORDER BY length(issue) DESC,issue DESC LIMIT 1').fetchone()
        return ('第 '+row[0]+' 期开奖记录存在冲突，已保留原记录，条件统计和回测等待核实') if row else None

    def recovery_state(self, name, **fields):
        with self.connect() as db:
            db.execute('INSERT INTO history_recovery_state VALUES(?,?) ON CONFLICT(name) '
                       'DO UPDATE SET payload=excluded.payload',
                       (name,json.dumps(dict(checked_at=time.time(),**fields),ensure_ascii=False)))

    def cached_history_draws(self, issue):
        """Previously validated draw evidence, responses and archive; no predictions."""
        with self.connect() as db:
            cached = db.execute("SELECT key,payload FROM responses WHERE key LIKE 'qh:%' OR key LIKE 'kj:%'").fetchall()
            evidence = db.execute("SELECT payload FROM draw_evidence e WHERE "
                "source IN ('rain:kj','rain:qh','rain:saved','rain:stored','pc2868:history',"
                "'pc28fa:kj','pc28fa:qh','kj28:kj') "
                "AND instr(payload,?)>0 AND NOT EXISTS "
                "(SELECT 1 FROM draw_conflicts c WHERE c.signature=e.signature)",
                ('["'+str(issue)+'",',)).fetchall()
        rows = []
        for saved in evidence:
            try:
                for row in json.loads(saved['payload']):
                    if len(row)==5 and str(row[0])==str(issue):
                        rows.append(dict(nbr=row[0],time=row[1],number=row[2],combination=row[3]))
            except (TypeError,ValueError,KeyError):
                continue
        for key,payload in cached:
            try:
                value = json.loads(payload)
                if key.startswith('qh:') and str(json.loads(key.split(':',1)[1]).get('issue')) != str(issue):
                    continue
                rows.extend(r for r in value.get('data',[]) if isinstance(r,dict) and r.get('nbr')==str(issue))
            except (TypeError,ValueError,AttributeError):
                continue
        if self._full_history_ready():
            for raw in self._full_history_rows(start=issue,end=issue):
                row = dict(raw);total=int(row['result'])
                row['combination']=('小' if total<=13 else '大')+('双' if total%2==0 else '单')
                rows.append(row)
        return rows

    def validate_repair_time(self, rows):
        """An internal missing issue must fit between its saved time anchors."""
        from app.yu28 import parse_latest_response
        for raw in rows:
            row = parse_latest_response(dict(countdown='',data=[raw]))
            with self.connect() as db:
                before = db.execute('SELECT time FROM draws WHERE CAST(nbr AS INTEGER)<? '
                    'ORDER BY length(nbr) DESC,nbr DESC LIMIT 1',(int(row.nbr),)).fetchone()
                after = db.execute('SELECT time FROM draws WHERE CAST(nbr AS INTEGER)>? '
                    'ORDER BY length(nbr),nbr LIMIT 1',(int(row.nbr),)).fetchone()
            if ((before and row.time<=before[0]) or (after and row.time>=after[0])):
                raise ValueError('第 '+row.nbr+' 期补齐时间与相邻开奖记录不一致')

    def next_history_gap(self, limit=50000):
        now = time.time()
        with self.connect() as db:
            issues = [int(row[0]) for row in db.execute(
                'SELECT nbr FROM draws ORDER BY length(nbr) DESC,nbr DESC LIMIT ?', (limit,))]
            # Older versions could defer a missing draw for 17 hours. Treat
            # those distant retries as due once, then persist the bounded policy.
            repairs = {r[0]:(r[1],r[2]) for r in db.execute('SELECT issue,attempts,retry_at FROM history_repairs')}
        candidate = None
        for newer, older in zip(issues, issues[1:]):
            for issue in range(newer-1, older, -1):
                attempts,retry = repairs.get(str(issue),(0,0))
                if now < retry <= now+60:
                    continue
                # Try every unseen gap before repeatedly retrying one hot gap.
                if not attempts:
                    return str(issue)
                rank = (attempts,retry,-issue)
                if candidate is None or rank < candidate[0]:
                    candidate = (rank,str(issue))
        return candidate[1] if candidate else None

    def history_repair_result(self, issue, error=''):
        with self.connect() as db:
            if not error:
                db.execute('DELETE FROM history_repairs WHERE issue=?', (issue,))
                return
            row = db.execute('SELECT attempts FROM history_repairs WHERE issue=?', (issue,)).fetchone()
            attempts = (row[0] if row else 0)+1
            delay = min(60, 15*2**min(attempts, 10))
            db.execute('INSERT OR REPLACE INTO history_repairs VALUES(?,?,?,?)',
                       (issue, attempts, time.time()+delay, error[:240]))
