"""Draw rows: one normal form, and the fields the frozen condition model reads from a row.

The background statistics that used to live here were retired in R106. The module keeps its name
because condition_universe.py, part of the frozen execution contract, imports ``features`` from it.
"""
from datetime import datetime, timedelta, timezone

ZONE = timezone(timedelta(hours=8))


def draw_time(row):
    value = datetime.fromisoformat(row[1])
    return value.replace(tzinfo=ZONE) if value.tzinfo is None else value


def normalized(row):
    if isinstance(row, dict):
        row = [int(row['nbr']), row['time'], row['number'].split('=')[0], int(row['result'])]
    issue, stamp, number, total = row
    balls = str(number).split('+')
    if (type(issue) is not int or issue < 1 or len(balls) != 3 or
            any(len(v.strip()) != 1 or not v.strip().isascii() or not v.strip().isdigit() for v in balls)
            or sum(map(int, balls)) != total):
        raise ValueError('组合历史开奖格式无效')
    result = [issue, stamp, '+'.join(str(int(v)) for v in balls), int(total)]
    draw_time(result)
    return result


def features(row):
    balls = list(map(int, row[2].split('+')));distinct = len(set(balls));ordered = sorted(balls)
    from .catalog1086 import feature_fields
    return dict(**feature_fields(balls,row[3]),p0=str(balls[0]),p1=str(balls[1]),p2=str(balls[2]),sum=str(row[3]),tail=str(row[3]%10),
                triple=''.join(map(str, balls)),ab=f'{balls[0]}{balls[1]}',ac=f'{balls[0]}{balls[2]}',bc=f'{balls[1]}{balls[2]}',
                shape=('大' if row[3]>=14 else '小')+('单' if row[3]%2 else '双'),
                pattern='对子' if distinct==2 else '豹子' if distinct==1 else '顺子' if ordered[-1]-ordered[0]==2 else '')
