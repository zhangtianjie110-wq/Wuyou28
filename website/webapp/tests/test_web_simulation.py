"""Shared historical draw fixture (execution was retired in R81)."""
from webapp.time_utils import now
KEY='sum,sum:9|2'
def draw(store, issue, number='0+1+8=9'):
    row=dict(nbr=str(issue),number=number,time=now().strftime("%Y-%m-%d %H:%M:%S"),combination=('大' if int(number.split('=')[1])>=14 else '小')+('单' if int(number.split('=')[1])%2 else '双'))
    store.save_draws([row])
    store.save('kj',{'limit':1},{'countdown':'02:30','data':[row]})
