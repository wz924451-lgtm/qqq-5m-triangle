from datetime import datetime,timedelta
from unittest.mock import patch
import paper_otm as p

t=datetime(2026,12,22,9,48,tzinfo=p.NY)
dl=datetime(2027,1,13).date()
items={}
for cp in 'CP':
    for d in [0,5,10,15]:
        k=100+(d if cp=='C' else -d)
        code=f'ABC270115{cp}{k*1000:08}'
        items[code]=dict(impliedVolatility=.6,latestQuote=dict(t=t.isoformat(),ap=1.48,bp=1.45,bs=1,**{'as':1}))
v={k:1000 for k in items}
def test():
    state=p.initial()
    plans=p.choose('ABC',100,t.date(),dl,t,items,v)
    assert set(plans)=={'5','10','15'}
    assert not p.choose('ABC',100,t.date(),dl,t+timedelta(minutes=6),items,v)
    unh={k.replace('ABC','UNH'):dict(v,latestQuote=v['latestQuote'].copy()) for k,v in items.items()}
    for vol in ({},{k:1 for k in unh}):
        assert set(p.choose('UNH',100,t.date(),dl,t,unh,vol))==set(p.GROUPS)
    for item in unh.values():item['latestQuote']['bp']=1.20
    assert not p.choose('UNH',100,t.date(),dl,t,unh,{})
    fills=p.enter(state,'ABC',100,t,dl,'indicative',plans)
    assert len(fills)==3 and all(x['matched'] and x['paid']==299.30 for x in fills)
    assert not p.enter(state,'ABC',100,t,dl,'indicative',plans)
    assert p.mark(fills[0],{},t) is None
    now=t+timedelta(minutes=20)
    for item in items.values():item['latestQuote'].update(t=now.isoformat(),bp=2.,ap=2.1)
    bars=[('ABC',dict(h=115.1,l=99,t=(t+timedelta(minutes=2)).isoformat()))]
    assert not p.mark(fills[0],items,now+timedelta(minutes=6))
    hours={str(dl):(t,now+timedelta(days=22)),str(t.date()):(t,now+timedelta(hours=4))}
    with patch.object(p,'clock',return_value=now),patch.object(p,'fetch',return_value=p.json.dumps(dict(snapshots=items))),patch.object(p,'bars',return_value=bars):
        p.monitor(state,now,hours)
        p.monitor(state,now,hours)
    assert all(x['status']=='closed' and x['reason']=='touch' and x['pnl']==97.4 for x in fills)
    assert all(c==10097.4 for c in state['cash'].values())
    assert '均已平仓 1' in p.report(state,str(t.date()))
    state=p.initial()
    plans['5']['paid']=300.01
    plans['10']['paid']=300.00
    fills=p.enter(state,'ABC',100,t,dl,'indicative',plans)
    assert {x["group"] for x in fills}=={"10","15"} and len(fills)==2 and not any(x['matched'] for x in fills)
    hours[str(dl)]=(t,now+timedelta(minutes=10))
    with patch.object(p,'clock',return_value=now),patch.object(p,'fetch',return_value=p.json.dumps(dict(snapshots=items))),patch.object(p,'bars',return_value=[]):
        p.monitor(state,now,hours)
    assert all(x['reason']=='time' and x['status']=='closed' for x in fills)
    print('Offline tests passed')
if __name__=='__main__':test()
