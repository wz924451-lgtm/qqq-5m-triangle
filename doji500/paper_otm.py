"""Forward quote simulation only. No trading endpoints or account access."""
import json,os,re,sys
from datetime import datetime,timedelta
from pathlib import Path
from urllib.parse import urlencode
from market import NY,bars,daily,universe,sessions,fetch
from atr_alert import compute

GROUPS=('5','10','15')
FEE=.65
SLIP=.01
MAX_ENTRY_USD=300.00
ROOT='https://data.alpaca.markets/v1beta1/options/snapshots'
OUT=Path('paper')
FILE=OUT/'state.json'

def clock():return datetime.now(NY)
def dt(s):return datetime.fromisoformat(s.replace('Z','+00:00')).astimezone(NY)
def initial():
    return dict(version=1,cash={g:10000 for g in GROUPS},trades=[],checks={},iv={},reports=[])

def chain(sym,spot,day,deadline,feed):
    args=dict(feed=feed,limit=1000,strike_price_gte=round(.83*spot,3),strike_price_lte=round(1.17*spot,3),
              expiration_date_gte=str(max(day+timedelta(days=21),deadline)),
              expiration_date_lte=str(day+timedelta(days=25)))
    out={}
    for _ in range(20):
        page=json.loads(fetch(ROOT+'/'+sym+'?'+urlencode(args),True))
        out.update(page['snapshots'] or {})
        if not page.get('next_page_token'):return out
        args['page_token']=page['next_page_token']
    raise ValueError('option pages')

def volumes(codes,end):
    out={}
    for i in range(0,len(codes),100):
        query=dict(symbols=','.join(codes[i:i+100]),timeframe='1Day',limit=10000,
                   start=end.replace(hour=0,minute=0).isoformat(),end=end.isoformat())
        data=json.loads(fetch('https://data.alpaca.markets/v1beta1/options/bars?'+urlencode(query),True))
        if data.get('next_page_token'):raise ValueError('volume pagination')
        for code,series in (data['bars'] or {}).items():
            for b in series:
                if b['t'][:10]==str(end.date()):out[code]=int(b['v'])
    return out

def quote(item,now,entry):
    try:
        q=item['latestQuote']
        stamp=dt(q['t'])
        if stamp.date()!=now.date() or stamp.hour*60+stamp.minute<570 or not 0<=(now-stamp).total_seconds()<=300:return
        if not 0<q['bp']<=q['ap'] or q['bs']<1:return
        if entry and (q['as']<1 or 2*(q['ap']-q['bp'])/(q['ap']+q['bp'])>.080000001):return
        return dict(t=stamp.isoformat(),bid=q['bp'],ask=q['ap'])
    except (KeyError,TypeError,ValueError,AttributeError):return

def choose(sym,spot,day,deadline,now,snap,vol):
    book={};near=0
    for code,item in snap.items():
        m=re.fullmatch(re.escape(sym)+r'(\d{6})([CP])(\d{8})',code)
        if not m:continue
        exp=datetime.strptime(m[1],'%y%m%d').date()
        if not 21<=(exp-day).days<=25 or exp<deadline:continue
        k=int(m[3])/1000
        dist=round((k/spot-1)*(1 if m[2]=='C' else -1)*100,7)
        n=vol.get(code,0)
        if abs(dist)<=3:near+=n
        q=quote(item,now,True)
        if not q:continue
        try:iv=float(item.get('impliedVolatility'))
        except (TypeError,ValueError):continue
        if not 0<iv<10:continue
        for g in GROUPS:
            if abs(dist-int(g))<=2:
                leg=dict(code=code,k=k,volume=n,iv=iv,dist=dist,**q)
                book.setdefault(str(exp),{}).setdefault(g,{'C':[],'P':[]})[m[2]].append(leg)
    plans={}
    for exp,groups in book.items():
        plans[exp]={}
        for g,legs in groups.items():
            opts=[]
            for c in legs['C']:
                for p in legs['P']:
                    if abs((dt(c['t'])-dt(p['t'])).total_seconds())>120:continue
                    debit=round(c['ask']+p['ask']+2*SLIP,4)
                    paid=round(100*debit+2*FEE,2)
                    distance=max(abs(c['dist']-int(g)),abs(p['dist']-int(g)))
                    opts.append(((paid>MAX_ENTRY_USD,distance,-min(c['volume'],p['volume']),paid),
                        dict(exp=exp,c=c,p=p,paid=paid,iv=(c['iv']+p['iv'])/2,near=near)))
            if opts:plans[exp][g]=min(opts,key=lambda x:x[0])[1]
    if not plans:return {}
    # One expiration per symbol, maximizing cost-eligible coverage, then available groups.
    exp=min(plans,key=lambda e:(-sum(x['paid']<=MAX_ENTRY_USD for x in plans[e].values()),-len(plans[e]),e))
    return plans[exp]

def enter(state,sym,spot,stamp,deadline,feed,plans):
    day=str(stamp.date())
    # Freeze a symbol's comparison at its first valid observation of the day.
    if not plans or any(t['sym']==sym and (t['day']==day or t['status']=='open' or t.get('exit_day')==day) for t in state['trades']):return []
    buys=[]
    for g,x in plans.items():
        track=state['iv'].setdefault(feed+'_'+sym+'_'+g,{})
        prior=[track[d] for d in sorted(track) if d<day][-60:]
        track[day]=x['iv']
        if len(prior)>=20 and sum(v<=x['iv'] for v in prior)/len(prior)>.30:continue
        if x['paid']>MAX_ENTRY_USD or state['cash'][g]<x['paid']:continue
        if sum(t['day']==day and t['group']==g for t in state['trades'])>=5:continue
        state['cash'][g]=round(state['cash'][g]-x['paid'],2)
        buys.append(dict(group=g,day=day,sym=sym,spot=spot,entry=stamp.isoformat(),deadline=str(deadline),
                         feed=feed,status='open',mark=None,**x))
    for t in buys:t['matched']=len(buys)==3
    state['trades'].extend(buys)
    return buys

def scan(state,start,deadline):
    dates=sessions(20)
    if dates[-1][2]>=start:raise ValueError('ranking date')
    hist=daily(universe(),dates)
    ranked=compute(hist,[d[0] for d in dates])[:50]
    names=[r['symbol'] for r in ranked]
    try:
        opens={s:b['o'] for s,b in bars(names,'1Min',start,start+timedelta(seconds=59)) if dt(b['t'])==start and b['o']>0}
        if len(opens)<45:raise ValueError('opening SIP not yet available')
    except (RuntimeError,ValueError) as exc:
        # Test connectivity without replacing the required opening price.
        print('Opening SIP unavailable',str(exc)[:85])
        sym=names[0]
        snap=chain(sym,hist[dates[-1][0]][sym]['c'],start.date(),deadline,'indicative')
        print('Connectivity check only, option snapshots',len(snap),'no entries')
        raise
    feed='opra';counts={g:0 for g in GROUPS};errors=[];eligible=0;fills=[]
    for sym in names:
        spot=opens.get(sym,0)
        if spot<=50:continue
        eligible+=1
        try:
            try:snap=chain(sym,spot,start.date(),deadline,feed)
            except RuntimeError as e:
                if feed!='opra' or not any(str(n) in str(e) for n in [401,403,422]):raise
                feed='indicative'
                snap=chain(sym,spot,start.date(),deadline,feed)
            # Volume is only a tie-breaker. Require fresh two-sided quotes instead.
            try:vol=volumes(list(snap),dates[-1][2])
            except (RuntimeError,ValueError,KeyError,TypeError):vol={}
            stamp=clock()
            if stamp-start>timedelta(minutes=50):break
            plans=choose(sym,spot,start.date(),deadline,stamp,snap,vol)
            for g in plans:counts[g]+=1
            fills+=enter(state,sym,spot,stamp,deadline,feed,plans)
        except (RuntimeError,ValueError,KeyError,TypeError):errors.append(sym)
    print('SCAN',feed,eligible,counts,'errors',errors,'fills',len(fills))
    if eligible and len(errors)==eligible:raise ValueError('no chains')
    state['checks'][start.isoformat()+'-'+clock().strftime('%H%M')]=dict(feed=feed,eligible=eligible,quoted=counts,errors=errors)

def mark(t,items,now):
    q=[quote(items.get(t[k]['code']),now,False) for k in ('c','p')]
    if not all(q) or abs((dt(q[0]['t'])-dt(q[1]['t'])).total_seconds())>120:return None
    if any(dt(x['t'])<=dt(t['entry']) for x in q):return None
    return dict(value=round(sum(max(0,x['bid']-SLIP)*100 for x in q)-2*FEE,2),quotes=q,at=now.isoformat())

def settle(state,t,m,now):
    if t['status']!='open' or not t.get('reason') or m is None:return
    if any(dt(x['t'])<dt(t['trigger']) for x in m['quotes']):return
    t.update(status='closed',exit_day=str(now.date()),exit=m,pnl=round(m['value']-t['paid'],2))
    g=t['group']
    state['cash'][g]=round(state['cash'][g]+m['value'],2)

def monitor(state,now,calendar):
    for t in state['trades']:
        if t['status']!='open':continue
        if t['deadline'] not in calendar:
            t['status']='unpriced'
            continue
        end=calendar[t['deadline']][1]
        if now>=end:
            # No retrospective fill. Retain the debit as reserved capital.
            t['status']='unpriced'
            continue
        try:
            if not t.get('reason'):
                # Use only complete minutes following simulated entry. The SIP feed may be delayed.
                begin=dt(t.get('cursor',t['entry'])).replace(second=0,microsecond=0)+timedelta(minutes=1)
                last=now.replace(second=0,microsecond=0)-timedelta(minutes=1)
                if begin<=last:
                    def collect(until):
                        if until<begin:return []
                        return list(bars([t['sym']],'1Min',begin,until))
                    try:series=collect(last)
                    except RuntimeError:series=collect(last-timedelta(minutes=16))
                    for _,b in series:
                        ts=dt(b['t'])
                        hours=calendar.get(str(ts.date()))
                        if not hours or not hours[0]<=ts<hours[1]:continue
                        t['cursor']=ts.isoformat()
                        if b['h']>=round(1.15*t['spot'],8) or b['l']<=round(.85*t['spot'],8):
                            t.update(reason='touch',trigger=(ts+timedelta(minutes=1)).isoformat())
                            break
                if not t.get('reason') and now>=end-timedelta(minutes=20):
                    t.update(reason='time',trigger=(end-timedelta(minutes=20)).isoformat())
            codes=','.join(t[k]['code'] for k in ('c','p'))
            items=json.loads(fetch(ROOT+'?'+urlencode(dict(symbols=codes,feed=t['feed'])),True))['snapshots']
            m=mark(t,items or {},clock())
            if m is not None:t['mark']=m
            if clock()<end:settle(state,t,m,clock())
        except (RuntimeError,ValueError,KeyError,TypeError):
            print('Missing update',t['sym'],t['group'])

def report(state,day):
    lines=[f'**虚拟双买对比 · {day} 美东**',f'每笔双买含费 ≤ ${MAX_ENTRY_USD:.0f} ｜ 每组初始 $10,000 ｜ 参考报价模拟，未下单']
    for g in GROUPS:
        a=[t for t in state['trades'] if t['group']==g]
        closed=[t for t in a if t['status']=='closed']
        live=[t for t in a if t['status']=='open']
        missing=sum(t['status']=='unpriced' for t in a)
        new=[t['sym'] for t in a if t['day']==day]
        realized=sum(t['pnl'] for t in closed)
        marked=[t['mark']['value']-t['paid'] for t in live if t.get('mark') and t['mark']['at'][:10]==day]
        floating=f"浮动 ${sum(marked):+.2f}" if len(marked)==len(live) else "浮动待核价"
        wins=sum(t['pnl']>0 for t in closed)
        equity=f"${state['cash'][g]+sum(t['mark']['value'] for t in live):,.2f}" if not missing and len(marked)==len(live) else '待核'
        lines.append(f"虚{g}% · 新开 {','.join(new) or '无'} · 持仓 {len(live)} · 已平 {len(closed)}（盈利{wins}） · 权益 {equity} · 累计已实现 ${realized:+.2f} · {floating} · 到期未核价 {missing}")
    common={}
    for t in state['trades']:
        if t['matched'] and t['status']=='closed':common.setdefault((t['day'],t['sym']),{})[t['group']]=t['pnl']
    complete=[x for x in common.values() if len(x)==3]
    lines.append(f'三组同标的同期且均已平仓 {len(complete)} 次')
    if complete:lines.append('配对净盈亏  '+' / '.join(f"{g}% ${sum(x[g] for x in complete):+.2f}" for g in GROUPS))
    lines.append('以开盘价为基准，入场后触及±15%或第15交易日收盘前20分钟触发。按后续可用报价模拟退出，可能延迟。')
    return '\n'.join(lines)

def run():
    import pandas_market_calendars as mcal
    now=clock();day=str(now.date())
    cal=mcal.get_calendar('NYSE').schedule(start_date=now.date()-timedelta(days=50),end_date=now.date()+timedelta(days=40))
    hours={str(t.date()):(r.market_open.to_pydatetime().astimezone(NY),r.market_close.to_pydatetime().astimezone(NY)) for t,r in cal.iterrows()}
    if day not in hours:return
    start,end=hours[day]
    if now<start:return
    state=json.loads(FILE.read_text()) if FILE.exists() else initial()
    assert state['version']==1
    monitor(state,now,hours)
    if now>=end and not any(t['status']=='open' for t in state['trades']) and day in state['reports']:return
    if timedelta(minutes=2)<=now-start<=timedelta(minutes=45):
        deadline=list(hours)[list(hours).index(day)+14]
        try:scan(state,start,datetime.fromisoformat(deadline).date())
        except (RuntimeError,ValueError) as e:
            print('::warning::Entry data unavailable',type(e).__name__)
            state['checks'][now.isoformat()]={'failed':True}
    OUT.mkdir(exist_ok=True)
    msg=report(state,day)
    checks=[v for k,v in state['checks'].items() if k.startswith(day)]
    if checks:
        print('Today checks',checks)
    if any('quoted' in v for v in checks):
        linescan=[v for v in checks if 'quoted' in v][-1]
        msg+='\n最近一轮合格报价（成本过滤前） '+ ' / '.join(f"{g}%组 {linescan['quoted'][g]}只" for g in GROUPS)
    if not any('quoted' in v for v in checks):msg+='\n今日未获得有效开仓扫描，不能认定没有机会。'
    elif any(v.get('errors') for v in checks):msg+='\n部分期权链缺失。'
    with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f:print(msg,file=f)
    deliver=now>=end and day not in state['reports'] and os.getenv('SCHEDULED')=='true'
    if deliver:
        Path('daily.txt').write_text(msg)
        with open(os.environ['GITHUB_OUTPUT'],'a') as f:print('report=yes',file=f)
    FILE.write_text(json.dumps(state,ensure_ascii=False,allow_nan=False))
    with open(os.environ['GITHUB_OUTPUT'],'a') as f:print('save=yes',file=f)

if __name__=='__main__':
    if sys.argv[1:]==['report']:
        from discord_alert import invoke
        invoke(Path('daily.txt').read_text())
        state=json.loads(FILE.read_text())
        state['reports'].append(str(clock().date()))
        FILE.write_text(json.dumps(state,ensure_ascii=False))
    else:run()
