"""Read the historical archive and current website draws without modifying either."""
from __future__ import annotations

import os
from contextlib import closing
from pathlib import Path
import sqlite3


def archive_path():
    configured = os.environ.get('WUYOU28_FULL_HISTORY_DB', '').strip()
    if not configured and os.name == 'nt':
        import winreg
        for hive, key in ((winreg.HKEY_CURRENT_USER, 'Environment'),
                          (winreg.HKEY_LOCAL_MACHINE,
                           r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment')):
            try:
                with winreg.OpenKey(hive, key) as handle:
                    configured = str(winreg.QueryValueEx(handle, 'WUYOU28_FULL_HISTORY_DB')[0]).strip()
            except OSError:
                continue
            if configured:
                break
    return (Path(configured).expanduser().resolve() if configured else
            Path(__file__).resolve().parents[1] / 'data' / 'yu28_history_full.sqlite3')


def _read(path, sql, params):
    # URI mode prevents SQLite from creating a new empty database at a bad path.
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql, params)]


def rows(store, limit=None, start=None, end=None):
    archive = archive_path()
    archive_where, cache_where, params = '', '', []
    if start:
        params = [str(start) + ' 00:00:00', str(end or start) + ' 99:99:99']
        archive_where = ' WHERE draw_time>=? AND draw_time<=?'
        cache_where = ' WHERE time>=? AND time<=?'
    tail = ''
    if limit is not None:
        tail = ' LIMIT ?'
        params.append(int(limit))
    recent = _read(store.path,
                   'SELECT nbr,time,number,result FROM draws' + cache_where +
                   ' ORDER BY length(nbr) DESC,nbr DESC' + tail, params)
    if archive.is_file():
        historic = _read(archive,
                        'SELECT CAST(issue AS TEXT) AS nbr,draw_time AS time,'
                        "number || '=' || CAST(total AS TEXT) AS number,total AS result"
                        ' FROM draws' + archive_where + ' ORDER BY issue DESC' + tail, params)
    else:
        historic = []
    # Prefer the live cache on overlapping issues; never freeze the latest draw
    # at the archive's last incremental update.
    merged = {int(row['nbr']): row for row in historic}
    merged.update((int(row['nbr']), row) for row in recent)
    ordered = [merged[key] for key in sorted(merged, reverse=True)]
    return ordered if limit is None else ordered[:limit]


def statistics(store, limit=500, start=None, end=None):
    from .statistics import summarize
    return summarize(rows(store, None if start else limit, start, end), None)


def omission(store, limit=1000, dimension='number'):
    if limit == 0:
        from .all_omission import all_omission
        result = all_omission(store)
        if dimension == 'all':
            return result
        return {key: value for key, value in result.items() if key != 'dimensions'} | {
            'dimension': dimension, 'items': result['dimensions'][dimension]}
    from .statistics import summarize_omission
    return summarize_omission(rows(store, limit), limit, dimension)
