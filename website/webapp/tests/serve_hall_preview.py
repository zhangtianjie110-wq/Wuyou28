"""Isolated, deterministic hall data for functional browser checks."""
from pathlib import Path
import tempfile
from urllib.parse import parse_qs, urlsplit

from webapp.server import create_app
from webapp.vault import MemoryVault
from .samples import KEY, PASSWORD, SampleClient, algorithm, detail, draw


CATEGORIES = ['big_small','odd_even','combo_predict','kill_group']


def hall_detail(identity):
    category = CATEGORIES[(identity-1001)//100]
    result = detail(identity)
    result.update(category=category, name='示例算法 '+str(identity),
                  hit20=f'{identity%19+1}/20',hit100=f'{identity%57+21}/100',
                  predict={'big_small':'大','odd_even':'单','combo_predict':'大单','kill_group':'杀小双'}[category])
    return result


class HallClient(SampleClient):
    def _request_json(self,url):
        parsed=urlsplit(url)
        params={k:v[0] for k,v in parse_qs(parsed.query).items()}
        endpoint=parsed.path.rsplit('/',1)[-1].split('.')[0]
        if endpoint=='dt':
            page,size=int(params['page']),int(params['pageSize'])
            category=params.get('category','big_small')
            start=1001+CATEGORIES.index(category)*100
            items=[hall_detail(identity) for identity in range(start,start+45)]
            window=int(params['window'])
            items.sort(key=lambda row:int(row['hit'+str(window)].split('/')[0]),reverse=params['sort'].endswith('desc'))
            return dict(items=items[(page-1)*size:page*size],page=page,pageSize=size,total=len(items),sort=params['sort'])
        if endpoint=='sf':
            return hall_detail(int(params['id']))
        return super()._request_json(url)


if __name__=='__main__':
    import uvicorn
    app=create_app(Path(tempfile.mkdtemp(prefix='w28-hall-qa-')),vault=MemoryVault(KEY),
                   client_factory=HallClient,background=False)
    app.state.store.set_password(PASSWORD)
    app.state.store.save_draws([draw(n) for n in range(1,102)])
    app.state.store.save('kj',{'limit':1},{'countdown':'02:40','data':[draw()]})
    for identity in (1001,1002,1101):
        sample=hall_detail(identity)
        app.state.store.watch(sample,min_rate=70,window=20)
        app.state.store.save('sf',{'value':identity},sample)
    uvicorn.run(app,host='127.0.0.1',port=8788,access_log=False)
