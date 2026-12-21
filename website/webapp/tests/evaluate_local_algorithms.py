"""Read-only assessment of existing draws; never initializes or migrates a live DB."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3

from webapp.local_algorithms import RULES, load_draws, replay_rows, replay_summary
from webapp.store import default_root


class ReadOnlyDraws:
    def __init__(self, path):
        self.path = Path(path)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro', uri=True)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()


def evaluate(path, limit=5000):
    store = ReadOnlyDraws(path)
    draws = load_draws(store, limit)
    return dict(source='saved_draws_read_only', requested=limit,
                latest=draws[-1]['nbr'] if draws else '',
                earliest=draws[max(0,len(draws)-limit)]['nbr'] if draws else '',
                available=min(len(draws), limit),
                note='固定规则历史复算；前70%和后30%均为历史数据，不代表前瞻验证或未来收益。',
                items=[dict(id=rule.id,name=rule.name,version=rule.version,
                            **replay_summary(replay_rows(rule,draws,limit), min(len(draws),limit)))
                       for rule in RULES])


if __name__ == '__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--database',type=Path,default=default_root()/'website.sqlite3')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    report=evaluate(args.database)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(latest=report['latest'],earliest=report['earliest'],available=report['available'],
        results=[dict(name=row['name'],rate=row['rate'],later=row['later']['rate']) for row in report['items']]),
        ensure_ascii=False))
