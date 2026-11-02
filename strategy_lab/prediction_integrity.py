"""Additive validity and trigger evidence; never reconstruct missing past inputs."""
from __future__ import annotations
import hashlib
import json
import re
from datetime import datetime

def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def initialize(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS condition_prediction_validity (
        prediction_id INTEGER PRIMARY KEY REFERENCES condition_predictions(prediction_id),
        validity TEXT NOT NULL CHECK(validity IN ('INVALID','UNVERIFIED')),
        reason TEXT NOT NULL, source_watermark TEXT, original_record TEXT NOT NULL,
        evidence_sha256 TEXT NOT NULL, marked_at TEXT NOT NULL)""")
    connection.execute("""CREATE TABLE IF NOT EXISTS condition_input_snapshots (
        snapshot_sha256 TEXT PRIMARY KEY, input_records TEXT NOT NULL,
        source_version TEXT NOT NULL, source_cutoff TEXT NOT NULL, captured_at TEXT NOT NULL)""")
    connection.execute("""CREATE TABLE IF NOT EXISTS condition_prediction_evidence (
        prediction_id INTEGER PRIMARY KEY REFERENCES condition_predictions(prediction_id),
        condition_params TEXT NOT NULL, snapshot_sha256 TEXT NOT NULL
          REFERENCES condition_input_snapshots(snapshot_sha256),
        target_issue TEXT NOT NULL, captured_at TEXT NOT NULL)""")

def exclusion_sql(connection, condition_expr, issue_expr):
    """Works for read-only legacy DBs too; no creation/migration on read."""
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='condition_prediction_validity'").fetchone():
        return '1=1'
    return ("NOT EXISTS (SELECT 1 FROM condition_prediction_validity v "
            "JOIN condition_predictions vp ON vp.prediction_id=v.prediction_id "
            f"WHERE vp.condition_id={condition_expr} AND vp.issue={issue_expr})")

def validity_records(connection):
    """Read additive evidence without migrating a read-only/legacy database."""
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='condition_prediction_validity'").fetchone():
        return {}
    rows = connection.execute("""SELECT p.condition_id, p.issue, v.validity, v.reason
        FROM condition_prediction_validity v
        JOIN condition_predictions p ON p.prediction_id=v.prediction_id
        ORDER BY v.prediction_id""").fetchall()
    result = {}
    for condition, issue, validity, reason in rows:
        key = (str(condition), str(issue))
        # A condition/issue is excluded if any of its original variants was
        # flagged. INVALID takes precedence, without rewriting raw evidence.
        if key not in result or validity == 'INVALID':
            result[key] = {'validity': validity, 'reason': reason}
    return result

def statistics_source_version(connection, source_version):
    records = validity_records(connection)
    if not records:
        return str(source_version)
    payload = sorted((condition, issue, item['validity'])
                     for (condition, issue), item in records.items())
    revision = hashlib.sha256(canonical(payload).encode()).hexdigest()
    suffix = ':validity:' + revision
    source = str(source_version)
    return source if source.endswith(suffix) else source + suffix

def classify(row):
    text = str(row['source_version'] or '')
    values = re.findall(r'(?:^|:)latest:(\d+)(?=:|$)', text)
    if not values:
        return 'UNVERIFIED', None, 'SOURCE_WATERMARK_MISSING: original input cutoff cannot be proved'
    if len(set(values)) != 1 or not str(row['issue']).isdigit():
        return 'UNVERIFIED', None, 'SOURCE_WATERMARK_AMBIGUOUS'
    watermark = values[0]
    if int(watermark) >= int(row['issue']):
        return 'INVALID', watermark, 'SOURCE_NOT_BEFORE_TARGET: cannot count as a pre-draw prediction'
    return None, watermark, ''

def mark_records(connection, expected_rows):
    """Caller owns transaction; compare original evidence and insert idempotently."""
    initialize(connection)
    counts={'INVALID':0,'UNVERIFIED':0,'already_marked':0}
    for expected in expected_rows:
        row=connection.execute("SELECT * FROM condition_predictions WHERE prediction_id=?",(expected['prediction_id'],)).fetchone()
        if row is None: raise ValueError('prediction disappeared')
        original=dict(row)
        if original != expected: raise ValueError('raw prediction changed since capture')
        validity,watermark,reason=classify(original)
        if not validity: raise ValueError('refusing to quarantine a verifiably earlier source')
        raw=canonical(original); digest=hashlib.sha256(raw.encode()).hexdigest()
        old=connection.execute('SELECT validity,evidence_sha256 FROM condition_prediction_validity WHERE prediction_id=?',(row['prediction_id'],)).fetchone()
        if old:
            if tuple(old)!=(validity,digest): raise ValueError('validity evidence conflict')
            counts['already_marked']+=1; continue
        connection.execute('INSERT INTO condition_prediction_validity VALUES (?,?,?,?,?,?,?)',
            (row['prediction_id'],validity,reason,watermark,raw,digest,datetime.now().astimezone().isoformat()))
        counts[validity]+=1
    return counts

def prepare_input_snapshot(evidence):
    records=list(evidence['records'])
    if not records: raise ValueError('empty input evidence')
    cutoff=str(records[-1].get('issue_no') or '')
    target=str(evidence['target_issue'])
    if not cutoff.isdigit() or not target.isdigit() or int(cutoff)+1!=int(target):
        raise ValueError('evidence target must be cutoff + 1')
    payload=canonical(records)
    source=str(evidence.get('source_version') or '')
    watermarks=re.findall(r'(?:^|:)latest:(\d+)(?=:|$)',source)
    if watermarks and any(int(v)!=int(cutoff) for v in watermarks):
        raise ValueError('input snapshot and source version changed; retry from a consistent snapshot')
    digest=hashlib.sha256(canonical({'records':records,'source_version':source}).encode()).hexdigest()
    return payload,digest,source,cutoff

def save_evidence(connection, prediction_id, evidence, *, prepared=None, store_snapshot=True):
    """Only called immediately after a new prediction insert, in its transaction."""
    payload,digest,source,cutoff=prepared or prepare_input_snapshot(evidence)
    target=str(evidence['target_issue'])
    if not target.isdigit() or int(cutoff)+1!=int(target):raise ValueError('snapshot target mismatch')
    now=datetime.now().astimezone().isoformat()
    if store_snapshot:
        connection.execute('INSERT OR IGNORE INTO condition_input_snapshots VALUES (?,?,?,?,?)',(digest,payload,source,cutoff,now))
    connection.execute('INSERT INTO condition_prediction_evidence VALUES (?,?,?,?,?)',
        (prediction_id,canonical(evidence['condition_params']),digest,target,now))
