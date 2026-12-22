from urllib.parse import urlsplit, parse_qs
import time

from .samples import draw
from .serve_hall_preview import HallClient, hall_detail, CATEGORIES
from .test_website import site, login


class RecentHallClient(HallClient):
    calls=[]

    def _request_json(self,url):
        parsed=urlsplit(url)
        params={k:v[0] for k,v in parse_qs(parsed.query).items()}
        type(self).calls.append((parsed.path,params))
        if parsed.path.endswith('/dt.json'):
            start=1001+CATEGORIES.index(params.get('category','big_small'))*100
            rows=[hall_detail(n) for n in range(start,start+65)]
            rows.sort(key=lambda r:int(r['hit'+params['window']].split('/')[0]),
                      reverse=params['sort'].endswith('desc'))
            page,size=int(params['page']),int(params['pageSize'])
            return dict(items=rows[(page-1)*size:page*size],total=65,page=page,pageSize=size,sort=params['sort'])
        if parsed.path.endswith('/sf.json'):
            identity=int(params['id'])
            row=hall_detail(identity)
            wins=((identity-1001)%100*7)%51
            row.update(predictNbr='1001',records=[
                dict(nbr='1001',predict=row['predict'],time='',number='',hit=None),
                *[dict(nbr=str(n),predict=row['predict'],time=draw(n)['time'],number=draw(n)['number'],
                       hit=n<951 or n<951+wins) for n in range(1000,900,-1)]])
            return row
        return super()._request_json(url)




