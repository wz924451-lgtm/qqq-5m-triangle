from tail50 import detect,draw
def sample(n):
    return [dict(h=120-i*.36,l=80+i*.36,o=99.9,c=100.1,v=200-i) for i in range(n-3)]+[dict(h=101,l=99,o=99.8,c=100.1,v=v) for v in [100,90,80]]
assert not detect(sample(49))
b=sample(50)
assert detect(b)[0]==50
assert draw('TEST','2026-12-21',b,detect(b)).startswith(b'\x89PNG')
for key,value in [('v',100),('h',103),('l',90)]:
    b=sample(50);b[-1][key]=value
    assert not detect(b)
b=sample(50)
for x in b[:-3]:x['h']+=10;x['l']-=10
assert not detect(b)
print('Daily pattern checks passed')
from tail50 import aggregate,signals,datetime,timedelta,NY
start=datetime(2026,12,21,9,30,tzinfo=NY)
parts={start+timedelta(minutes=i*30):dict(h=2,l=1,o=1,c=2,v=50) for i in range(14)}
for hours,expected in [(4,['13:30','16:00']),(2,['11:30','13:30','15:30','16:00'])]:
    rows=aggregate(parts,[('2026-12-21',start,start+timedelta(minutes=390))],hours)
    assert [x['t'][-5:] for x in rows]==expected and all(x['v']==50 for x in rows)
    assert not aggregate(parts,[('2026-12-21',start,start+timedelta(minutes=390))],hours)[-1]['t'].endswith('16:30')
    assert len(aggregate(parts,[('2026-12-21',start,start+timedelta(minutes=210))],hours))==len(expected)//2
b=sample(50)
for x in b:x['t']='2026-12-21'
assert signals(b,'2026-12-21') and not signals(b,'2026-12-22')
print('2H/4H/1D checks passed')
