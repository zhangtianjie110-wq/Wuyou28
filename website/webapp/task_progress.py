"""Read-only progress cache, invalidated transactionally by ledger changes."""
from copy import deepcopy
import json

from .combination_execution import progress
from .draw_execution import order_select


def install(db):
    db.execute('''CREATE TABLE IF NOT EXISTS web_progress_revision(
        task_id INTEGER PRIMARY KEY, revision INTEGER NOT NULL)''')
    def bump(task):
        return ('INSERT INTO web_progress_revision VALUES(' + task + ',1) '
                'ON CONFLICT(task_id) DO UPDATE SET revision=revision+1; ')
    # Include old receipts and frozen draw corrections, not just appended orders.
    for event in ('INSERT', 'UPDATE', 'DELETE'):
        refs = ('NEW',) if event == 'INSERT' else ('OLD',) if event == 'DELETE' else ('OLD', 'NEW')
        body = ''.join(bump(ref + '.task_id') for ref in refs)
        fields = ('task_id','run_id','issue','delivery','acceptance','pnl','outcome',
                  'amount','legs','actual','actual_rule','settlement_rule','note',
                  'settled_at','message_id','bot_receipt_id')
        when = (' WHEN ' + ' OR '.join('OLD.' + field + ' IS NOT NEW.' + field for field in fields)
                if event == 'UPDATE' else '')
        db.execute('CREATE TRIGGER IF NOT EXISTS progress_order_' + event.lower() +
                   ' AFTER ' + event + ' ON web_task_orders' + when + ' BEGIN ' + body + 'END')
        # Orphaned draw evidence is not a task; avoid creating a synthetic row.
        body = ''.join('INSERT INTO web_progress_revision SELECT task_id,1 FROM web_task_orders '
                       'WHERE id=' + ref + '.order_id '
                       'ON CONFLICT(task_id) DO UPDATE SET revision=revision+1; ' for ref in refs)
        db.execute('CREATE TRIGGER IF NOT EXISTS progress_draw_' + event.lower() +
                   ' AFTER ' + event + ' ON web_task_draw_results BEGIN ' + body + 'END')


def current(store):
    """Recompute only changed current runs; caches are private to each store.

    Revisions, settings and orders share one SQLite read snapshot. A correction
    committed while this response is built is seen on the next read. The cache
    is disposable and never supplies decisions to the execution engine.
    """
    with store._progress_lock, store.connect() as db:
        db.execute('BEGIN')
        runs = {row['task_id']: dict(row) for row in db.execute(
            'SELECT r.*,coalesce(v.revision,0) AS progress_revision FROM web_task_runs r '
            'JOIN tasks t ON t.id=r.task_id '
            "LEFT JOIN web_progress_revision v ON v.task_id=r.task_id WHERE t.state!='deleted'")}
        tokens = {identity: (run['run_id'], run['settings'], run['progress_revision'])
                  for identity, run in runs.items()}
        changed = [identity for identity, token in tokens.items()
                   if store._progress_cache.get(identity, (None,))[0] != token]
        orders = {}
        if changed:
            placeholders = ','.join('?' for _ in changed)
            for row in db.execute(order_select() + 'WHERE task_id IN (' + placeholders + ') '
                                  "AND run_id IN (SELECT run_id FROM web_task_runs) "
                                  "AND delivery!='NOT_SENT' ORDER BY id", changed):
                orders.setdefault(row['run_id'], []).append(dict(row))
        for identity in changed:
            run = runs[identity]
            config = json.loads(run['settings']).get('combination')
            state = {}
            if config:
                try:
                    state = progress(config, orders.get(run['run_id'], []))
                except ValueError as error:
                    state = {'note': str(error)}
            store._progress_cache[identity] = (tokens[identity], state)
        # Keep at most the current run of each task, including after restarts.
        store._progress_cache = {identity: store._progress_cache[identity] for identity in runs}
        return {identity: deepcopy(value[1]) for identity, value in store._progress_cache.items()}
