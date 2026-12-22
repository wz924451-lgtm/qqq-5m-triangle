"""Research alerts only. No order API."""
from itertools import product
from datetime import datetime, timedelta
import json, os, re, sys, math
from pathlib import Path
from urllib.parse import urlencode
from market import NY, bars, OUT, sessions, universe, daily, writecsv, fetch
from atr_alert import compute
from discord_alert import invoke

STATE=Path('.wide_state')
URL='https://data.alpaca.markets/v1beta1/options/snapshots/'

def chain(sym,spot,end,feed):
    params=dict(feed=feed, limit=1000, strike_price_gte=round(spot*.93,3),
        strike_price_lte=round(spot*1.07,3),expiration_date_gte=str(end.date()+timedelta(days=21)),
        expiration_date_lte=str(end.date()+timedelta(days=25)))
    result={}
    for _ in range(10):
        data=json.loads(fetch(URL+sym+'?'+urlencode(params),True))
        result.update(data['snapshots'] or {})
        if not data.get('next_page_token'):
            return result
        params['page_token']=data['next_page_token']
    raise ValueError('Pagination')

def volumes(sym,spot,end,quotes):
    codes=[]
    for code in quotes:
        m=re.fullmatch(re.escape(sym)+r'(\d{6})[CP](\d{8})',code)
        if not m:continue
        expiry=datetime.strptime(m[1],'%y%m%d').date()
        if abs(int(m[2])/1000/spot-1)<=.070001:
            codes.append(code)
    result={}
    for i in range(0,len(codes),100):
        batch=codes[i:i+100]
        args=dict(symbols=','.join(batch),timeframe='1Day',limit=10000,
                  start=end.replace(hour=0,minute=0).isoformat(),end=end.isoformat())
        for _ in range(10):
            response=json.loads(fetch('https://data.alpaca.markets/v1beta1/options/bars?'+urlencode(args),True))
            for code,items in (response['bars'] or {}).items():
                if code not in batch:continue
                for bar in items:
                    if bar['t'][:10]==str(end.date()) and bar['v']>0:
                        result[code]=int(bar['v'])
            if not response.get('next_page_token'):break
            args['page_token']=response['next_page_token']
        else:raise ValueError('Incomplete option bars')
    return result


def pairs(sym,spot,start,deadline,now,quotes,vol):
    book={}
    near=0
    for code,item in quotes.items():
        m=re.fullmatch(re.escape(sym)+r'(\d{6})([CP])(\d{8})',code)
        if not m:continue
        exp=datetime.strptime(m[1],'%y%m%d').date()
        if not 21<=(exp-start.date()).days<=25:continue
        k=int(m[3])/1000
        if abs(k/spot-1)<=.03000001:near+=vol.get(code,0)
        if exp>=deadline:
            book.setdefault(exp,{'C':{},'P':{}})[m[2]][k]=(item,vol.get(code,0))
    if near<1000:return
    for exp,legs in book.items():
        if not all(legs.values()):continue
        calls=[(k,x) for k,x in legs['C'].items() if 1.03-1e-10<=k/spot<=1.07+1e-10 and x[1]>=100]
        puts=[(k,x) for k,x in legs['P'].items() if .93-1e-10<=k/spot<=.97+1e-10 and x[1]>=100]
        if calls and puts:print('Active legs',sym,exp,len(calls),len(puts))
        for (ck,(c,cv)),(pk,(p,pv)) in product(calls,puts):
            try:
                iv=[float(x['impliedVolatility']) for x in (c,p)]
                q=[x['latestQuote'] for x in (c,p)]
                ts=[datetime.fromisoformat(x['t'].replace('Z','+00:00')).astimezone(NY) for x in q]
                if not all(0<v<10 for v in iv):continue
                if not all(start<=t<=now and (now-t).total_seconds()<=300 for t in ts):continue
                if abs((ts[0]-ts[1]).total_seconds())>120:continue
                if not all(0<x['bp']<=x['ap'] and min(x['bs'],x['as'])>=1 and
                           2*(x['ap']-x['bp'])/(x['ap']+x['bp'])<=.08+1e-12 for x in q):continue
                ca,pa=[x['ap'] for x in q]
                yield dict(exp=str(exp),ck=ck,pk=pk,call=ca,put=pa,cv=cv,pv=pv,near=near,
                           cost=100*(ca+pa)/spot,iv=50*sum(iv),time=min(ts).strftime('%H:%M:%S'),
                           limit=100*min(1.08-ck/spot,pk/spot-.92))
            except (KeyError,TypeError,AttributeError,ValueError):continue

def priority(x):
    return (x['cost']>=x['limit']-1e-9, x['cost']>2,
            -min(x['cv'],x['pv']), -(x['cv']+x['pv']), x['cost'])


def select(rows):
    pool=[r for r in rows if r['cost']<r['limit']-1e-9 and
          (r['pct'] is None or r['pct']<=30)]
    return sorted(pool,key=lambda r:(r['cost']>2,r['pct'] is None,r['cost'],r['rank']))[:5]

def scan(mode):
    import pandas_market_calendars as mcal
    now=datetime.now(NY)
    preview=mode=='preview'
    dates=sessions(21)
    if preview:
        day,start,close=dates.pop()
    else:
        day=str(now.date())
        today=mcal.get_calendar('NYSE').schedule(start_date=day,end_date=day)
        if today.empty:return
        start=today.iloc[0].market_open.to_pydatetime().astimezone(NY)
        if not 1<=(now-start).total_seconds()/60<=50:return
        dates=dates[-20:]
    cal=mcal.get_calendar('NYSE').schedule(start_date=day,end_date=start.date()+timedelta(days=40))
    deadline=cal.index[14].date()
    prev=dates[-1][2]
    if prev.date()>=start.date():raise ValueError('Lookahead')
    data=daily(universe(),dates)
    top=compute(data,[d[0] for d in dates])
    writecsv('atr500.csv',top,list(top[0]))
    names=[r['symbol'] for r in top[:50]]
    opens={s:b['o'] for s,b in bars(names,'1Min',start,start+timedelta(seconds=59))
           if datetime.fromisoformat(b['t'].replace('Z','+00:00'))==start and b['o']>0}
    print('Opening SIP',day,len(opens),'deadline',deadline)
    if len(opens)<45:raise RuntimeError('Opening SIP coverage below 90%, no alert')
    hist=STATE/'iv.json'
    history=json.loads(hist.read_text()) if hist.exists() else {}
    feed='opra'
    rows=[]
    errors=[]
    chains=covered=eligible=0
    for rank,sym in enumerate(names,1):
        spot=opens.get(sym,0)
        if spot<=50:continue
        eligible+=1
        try:
            try:quotes=chain(sym,spot,start,feed)
            except RuntimeError as exc:
                if feed!='opra' or not any(str(n) in str(exc) for n in [401,403,422]):raise
                feed='indicative'
                quotes=chain(sym,spot,start,feed)
            vol=volumes(sym,spot,prev,quotes)
            chains+=bool(quotes)
            covered+=bool(vol)
            options=list(pairs(sym,spot,start,deadline,close if preview else datetime.now(NY),quotes,vol))
        except (RuntimeError,ValueError,KeyError,TypeError):
            errors.append(sym)
            continue
        if not options:continue
        best=min(options,key=priority)
        print('Best active pair',sym,best['ck'],best['pk'],best['cv'],best['pv'],round(best['cost'],3))
        track=history.setdefault(feed+'_'+sym,{})
        prior=[track[d] for d in sorted(track) if d<day][-60:]
        pct=100*sum(v<=best['iv'] for v in prior)/len(prior) if len(prior)>=20 else None
        if not preview:track[day]=best['iv']
        rows.append(dict(symbol=sym,spot=spot,rank=rank,pct=pct,feed=feed,**best))
    print('Options',feed,'eligible',eligible,'chains',chains,'volume',covered,'pairs',len(rows),'errors',errors)
    if eligible and not covered:raise RuntimeError('No verified prior option volume')
    if rows:writecsv('quotes.csv',rows,list(rows[0]))
    picks=select(rows)
    print('Picks',len(picks))
    lines=[('仅用收盘报价测试，非开盘结果' if preview else '开盘双买观察')+f' · {day} 美东 · {len(picks)}只',
           '前日相对波幅前50 · 开盘>$50 · 21–25自然日到期 · 上下各虚3%–7% · 优先活跃合约',
           f'第15个交易日 {deadline}。正股首次触及任一目标时观察两腿同时平仓，未触发则第15日退出。仅提示价位，不监控或下单。',
           '参考报价，务必在券商复核。' if feed=='indicative' else 'OPRA快照，成交前需复核。']
    for x in picks:
        s=x['spot']
        ivtag='IV历史不足' if x['pct'] is None else f"IV分位{x['pct']:.0f}%"
        lines.append(f"**{x['symbol']}** 开盘{s:.2f} · 目标↑{s*1.08:.2f} ↓{s*.92:.2f} · {x['time']} ET\n"
            f"{x['exp']} {x['ck']:g}C {x['call']:.2f} + {x['pk']:g}P {x['put']:.2f} · ${100*(x['call']+x['put']):.2f}/组 · {x['cost']:.2f}%"
            f" {'优先' if x['cost']<=2 else '备选'}\n前日量C/P {x['cv']}/{x['pv']} · IV{x['iv']:.1f}% · {ivtag}")
    lines.append('原波幅前50组7/15交易日触及±8%为90.69%/98.12%（截至2026-12-21），非期权胜率。')
    msg='\n'.join(lines)
    (OUT/'preview.txt').write_text(msg)
    (OUT/'screen.json').write_text(json.dumps(dict(day=day,msg=msg,history=history,count=len(picks),preview=preview)))
    with open(os.environ['GITHUB_OUTPUT'],'a') as f:print('day='+day,file=f)

def send():
    s=json.loads((OUT/'screen.json').read_text())
    if s['preview'] or s['day']!=str(datetime.now(NY).date()):raise ValueError('Preview or stale')
    STATE.mkdir(exist_ok=True)
    (STATE/'iv.json').write_text(json.dumps(s['history']))
    receipt=STATE/(s['day']+'.ok')
    if not s['count'] or receipt.exists():return
    invoke(s['msg'])
    receipt.write_text('confirmed')
    print('Discord confirmed',s['day'],s['count'])

if __name__=='__main__':
    if sys.argv[1]=='send':send()
    else:scan(sys.argv[1])
