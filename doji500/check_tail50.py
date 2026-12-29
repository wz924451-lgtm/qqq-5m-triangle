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
from tail50 import blocked,hairs,events,render
from PIL import Image
import io
b=sample(61)
for i,x in enumerate(b):
    x['t']=str(i)
    if i<58:x.update(h=120-.30*i,l=80+.30*i)
b[-4]['v']=95
assert hairs(b[-22:]) and not hairs(b[-21:])
assert blocked(b)[0]==61 and not blocked(b[1:])
assert detect(b)
both=events(b,'60')
assert len(both)==1 and set(both[0][1])=={'A','B'}
_,msg,png=render('TEST','4H',*both[0])
assert 'A+B' in msg and Image.open(io.BytesIO(png)).height==1300
b[-1]['v']=95
assert set(events(b,'60')[0][1])=={'B'}
b[-1].update(v=80,o=99.1,c=100.9)
assert set(events(b,'60')[0][1])=={'A'}
b[-1].update(o=100,c=100,v=400)
assert not events(b,'60')
print('A/B and combined chart passed')

for n in (62,83,120,250,251):
    seq=sample(n)
    for i,x in enumerate(seq[:-3]):
        radius=20*(1-i/(n+8))
        x.update(h=100+radius,l=100-radius,v=200)
    assert blocked(seq)[0]==min(n,250)
b[-1].update(o=99.9,c=100.1,v=80)
assert blocked([dict(b[0],h=10000)]+b)[0]==61
print('B dynamic window checks passed')
from tail50 import diagnose
b=sample(61)
for i,x in enumerate(b):
    x['t']=str(i)
    if i<58:x.update(h=120-.30*i,l=80+.30*i)
b[-4]['v']=95
for flags in diagnose(b,'60').values():
    assert flags=={'eligible','triangle','end','hairs','match'}
b[-1]['v']=400
for flags in diagnose(b,'60').values():
    assert flags=={'eligible','triangle','end'}
for x in b[:-3]:x['h']+=20;x['l']-=20
for flags in diagnose(b,'60').values():
    assert flags=={'eligible','triangle'}
print('Independent stage tests passed')
