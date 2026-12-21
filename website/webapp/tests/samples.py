"""Synthetic data for isolated web tests and visual QA, never real tasks."""
from copy import deepcopy
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from app.yu28 import BEIJING_TIME, YU28Error
from app.yu28_openapi import RainClient

KEY = 'yu28_0123456789abcdef'
PASSWORD = 'Web-QA-Only-2026!'


def algorithm(identity=909):
    return dict(id=identity, name='均衡观察 '+str(identity), category='big_small', author='示例作者',
                hit20='15/20',hit100='62/100',streak=3,miss=0,maxStreak=9,maxMiss=5)


def draw(issue=101):
    total=8+issue%10
    return dict(nbr=str(issue),time=f'2026-11-08 10:{issue%60:02}:00',
                number=f'4+4+{issue%10}={total}',combination=('大' if total>=14 else '小')+('双' if total%2==0 else '单'))


def detail(identity=909):
    return dict(algorithm(identity), predict='大',predictNbr='102',records=[
        dict(nbr='102',time='',predict='大',number='',hit=None),
        dict(nbr='101',time='2026-11-08 10:01:00',predict='大',number='4+4+1=9',hit=False)])


class SampleClient(RainClient):
    calls = []
    failure = None

    def _request_json(self, url):
        if self.failure:
            raise self.failure
        u=urlsplit(url)
        p={k:v[0] for k,v in parse_qs(u.query).items()}
        endpoint=u.path.split('/')[-1].split('.')[0]
        type(self).calls.append((endpoint,p))
        if endpoint in ('kj','qh'):
            issue=int(p['nbr']) if endpoint=='qh' else 101
            rows=[draw(issue-i) for i in range(int(p.get('nbr',1)) if endpoint=='kj' else 1)]
            return dict(countdown='02:40',data=rows)
        if endpoint=='keno':
            return {'data':[dict(nbr='101',time=draw()['time'],nbrs=','.join(map(str,range(1,21))))]}
        if endpoint=='yk':
            identity={'from':p['from'],'to':p['to']} if 'from' in p else {'date':p.get('date',datetime.now(BEIJING_TIME).date().isoformat())}
            return dict(identity,data={'大':47,'小':53,'单':51,'双':49,'大单':22,'大双':25,'小单':29,'小双':24})
        if endpoint=='yl':
            return {'data':{'大':2,'小':0,'单':0,'双':3,'大单':5,'大双':2,'小单':0,'小双':3}}
        if endpoint=='cl':
            return {'data':[dict(type='大小',content='小',status='进行中',count=4,start='98',current='101')]}
        if endpoint=='dt':
            page,size=int(p['page']),int(p['pageSize'])
            return dict(items=[algorithm(909+i+(page-1)*size) for i in range(size)],page=page,pageSize=size,total=82,category=p.get('category',''),sort=p['sort'])
        if endpoint=='sf':
            return deepcopy(detail(int(p['id'])))
        raise YU28Error('未知接口',404)
