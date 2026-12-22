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
    params=dict(feed=feed, limit=1000, strike_price_gte=round(spot*.89,3),
        strike_price_lte=round(spot*1.11,3),expiration_date_gte=str(end.date()+timedelta(days=7)),
        expiration_date_lte=str(end.date()+timedelta(days=14)))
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
        if abs(int(m[2])/1000/spot-1)<=.110001:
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
        if not 7<=(exp-start.date()).days<=14:continue
        k=int(m[3])/1000
        if abs(k/spot-1)<=.03000001:near+=vol.get(code,0)
        if exp>=deadline:
            book.setdefault(exp,{'C':{},'P':{}})[m[2]][k]=(item,vol.get(code,0))
    if near<1000:return
    for exp,legs in book.items():
        if not all(legs.values()):continue
        groups=[[],[],[],[]]
        for side in 'CP':
            for k,(item,n) in legs[side].items():
                distance=round((k/spot-1)*(1 if side=='C' else -1),9)
                if n<100:continue
                if .03<=distance<=.07:idx=0 if side=='C' else 1
                elif .09<=distance<=.11:idx=2 if side=='C' else 3
                else:continue
                groups[idx].append((k,item,n))
        if not all(groups):continue
        print('Active four',sym,exp,[len(g) for g in groups])
        usable=[[],[],[],[]]
        for i,group in enumerate(groups):
            for k,item,n in group:
                try:
                    q=item['latestQuote']
                    t=datetime.fromisoformat(q['t'].replace('Z','+00:00')).astimezone(NY)
                    if not start<=t<=now or (now-t).total_seconds()>300:continue
                    if not 0<q['bp']<=q['ap'] or min(q['bs'],q['as'])<1:continue
                    if 2*(q['ap']-q['bp'])/(q['ap']+q['bp'])>.08+1e-12:continue
                    iv=float(item['impliedVolatility']) if i<2 else 0
                    if i<2 and not 0<iv<10:continue
                    usable[i].append((k,n,t,q['ap'] if i<2 else q['bp'],iv))
                except (KeyError,ValueError,TypeError,AttributeError):continue
        for combo in product(*usable):
            (ck,pk,sc,sp),counts,ts,(ca,pa,cb,pb),iv=zip(*combo)
            if (max(ts)-min(ts)).total_seconds()>120:continue
            debit=round(ca+pa-cb-pb,6)
            if not 0<debit<min(sc-ck,pk-sp):continue
            yield dict(exp=str(exp),ck=ck,pk=pk,sc=sc,sp=sp,call=ca,put=pa,
                       sell_call=cb,sell_put=pb,debit=debit,near=near,
                       cv=counts[0],pv=counts[1],scv=counts[2],spv=counts[3],
                       cost=100*debit/spot,iv=50*sum(iv),time=min(ts).strftime('%H:%M:%S'),
                       limit=100*min(1.08-ck/spot,pk/spot-.92,(sc-ck)/spot,(pk-sp)/spot))

def priority(x):
    volume=[x[k] for k in ('cv','pv','scv','spv')]
    return (x['cost']>=x['limit']-1e-9,x['cost']>2,-min(volume),-sum(volume),x['cost'])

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
    deadline=start.date()+timedelta(days=7)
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
            best=min(pairs(sym,spot,start,deadline,close if preview else datetime.now(NY),quotes,vol),key=priority,default=None)
        except (RuntimeError,ValueError,KeyError,TypeError):
            errors.append(sym)
            continue
        if best is None:continue
        print('Best four',sym,best['ck'],best['pk'],best['sc'],best['sp'],round(best['cost'],3))
        track=history.setdefault('four_'+feed+'_'+sym,{})
        prior=[track[d] for d in sorted(track) if d<day][-60:]
        pct=100*sum(v<=best['iv'] for v in prior)/len(prior) if len(prior)>=20 else None
        if not preview:track[day]=best['iv']
        rows.append(dict(symbol=sym,spot=spot,rank=rank,pct=pct,feed=feed,**best))
    print('Options',feed,'eligible',eligible,'chains',chains,'volume',covered,'pairs',len(rows),'errors',errors)
    if eligible and not covered:raise RuntimeError('No verified prior option volume')
    if rows:writecsv('quotes.csv',rows,list(rows[0]))
    picks=select(rows)
    print('Picks',len(picks))
    lines=[('收盘报价测试' if preview else '双向价差观察')+f' · {day} 美东 · {len(picks)}只',
           '相对波幅前50 · 7–14自然日 · 每腿1张 · 买虚3%–7% / 卖虚9%–11%',
           '触及±8%复核四腿平仓净报价，未触及也须关注到期前平仓及提前指派风险。仅提示，不监控或下单。',
           '参考报价，须在券商核价。' if feed=='indicative' else 'OPRA快照，成交前需复核。']
    for x in picks:
        s=x['spot']
        ivtag='IV历史不足' if x['pct'] is None else f"IV分位{x['pct']:.0f}%"
        lines.append(f"**{x['symbol']}** 开盘{s:.2f} · 观察↑{s*1.08:.2f} ↓{s*.92:.2f} · {x['time']} ET\n"
            f"{x['exp']} 买{x['ck']:g}C 卖{x['sc']:g}C ｜ 买{x['pk']:g}P 卖{x['sp']:g}P\n"
            f"净支出 ${100*x['debit']:.2f}/组 · {x['cost']:.2f}% {'优先' if x['cost']<=2 else '备选'} · 买腿IV{x['iv']:.1f}% · {ivtag}\n"
            f"到期盈亏平衡 {x['pk']-x['debit']:.2f} / {x['ck']+x['debit']:.2f}（未扣费）")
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
