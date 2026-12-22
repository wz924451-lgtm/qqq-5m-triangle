"""Research alerts only. No order API."""
from datetime import datetime, timedelta
import json, os, re, sys, math
from pathlib import Path
from urllib.parse import urlencode
from market import OUT, sessions, universe, daily, writecsv, fetch
from atr_alert import compute
from discord_alert import invoke

STATE=Path('.straddle_state')
URL='https://data.alpaca.markets/v1beta1/options/snapshots/'

def chain(sym,spot,end,feed):
    params=dict(feed=feed, limit=1000, strike_price_gte=round(spot*.97,3),
        strike_price_lte=round(spot*1.03,3),expiration_date_gte=str(end.date()+timedelta(days=21)),
        expiration_date_lte=str(end.date()+timedelta(days=30)))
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
        if 21<=(expiry-end.date()).days<=30 and abs(int(m[2])/1000/spot-1)<=.03000001:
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

def pairs(sym,spot,end,quotes,vol):
    strikes={}
    for code,item in quotes.items():
        match=re.fullmatch(re.escape(sym)+r'(\d{6})([CP])(\d{8})',code)
        if not match:
            continue
        exp=datetime.strptime(match[1],'%y%m%d').date()
        k=int(match[3])/1000
        if 21 <= (exp-end.date()).days <= 30 and abs(k/spot-1)<=.02:
            strikes.setdefault(exp,{}).setdefault(k,{})[match[2]]=(item,vol.get(code,0))
    for exp,book in strikes.items():
        k=min(book,key=lambda x:(abs(x-spot),x))
        try:
            legs=[book[k][cp][0] for cp in 'CP']
            cv,pv=[book[k][cp][1] for cp in 'CP']
            if min(cv,pv)<100 or sum(vol.values())<1000:continue
            iv=[float(x['impliedVolatility']) for x in legs]
            q=[x['latestQuote'] for x in legs]
            ts=[datetime.fromisoformat(x['t'].replace('Z','+00:00')) for x in q]
            if not all(0<z<10 for z in iv) or not all(0<=(end-t).total_seconds()<=600 for t in ts):
                continue
            if abs((ts[0]-ts[1]).total_seconds())>120:
                continue
            if not all(0<x['bp']<=x['ap'] and x['as']>=1 and x['bs']>=1 and
                       2*(x['ap']-x['bp'])/(x['ap']+x['bp'])<=.08+1e-12 for x in q):
                continue
            c,p=[x['ap'] for x in q]
            yield dict(call_vol=cv,put_vol=pv,near_vol=sum(vol.values()),exp=str(exp),strike=k,call=c,put=p,cost=100*(c+p)/spot,iv=50*sum(iv))
        except (ValueError,KeyError,TypeError,AttributeError):
            continue

def select(rows):
    pool=[r for r in rows if r['cost']<=8+1e-10 and (r['pct'] is None or r['pct']<=30)]
    return sorted(pool,key=lambda r:(r['cost']>=6,r['pct'] is None,r['cost']/r['atr'],r['cost']))[:5]

def scan(mode):
    dates=sessions(20,live=mode=='scheduled')
    if not dates:return
    days=[d[0] for d in dates]
    day,end=days[-1],dates[-1][2]
    data=daily(universe(),dates)
    top=compute(data,days)
    writecsv('atr500.csv',top,list(top[0]))
    stocks=[(r,data[day][r['symbol']]['c']) for r in top[:20] if data[day][r['symbol']]['c']>50]
    feed='opra'
    hist=STATE/'iv.json'
    history=json.loads(hist.read_text()) if hist.exists() else {}
    rows=[]
    errors=[]
    checked=0
    covered=0
    for r,spot in stocks:
        sym=r['symbol']
        try:
            try:
                quotes=chain(sym,spot,end,feed)
            except RuntimeError as exc:
                if feed!='opra' or not any(str(n) in str(exc) for n in [401,403,422]):
                    raise
                feed='indicative'
                quotes=chain(sym,spot,end,feed)
            vol=volumes(sym,spot,end,quotes)
            checked+=bool(quotes)
            covered+=bool(vol)
            valid=list(pairs(sym,spot,end,quotes,vol))
            print('Volume check',sym,'near',sum(vol.values()),'qualifying pairs',len(valid))
        except (RuntimeError,ValueError,KeyError,TypeError):
            errors.append(sym)
            continue
        if not valid:continue
        best=min(valid,key=lambda x:x['cost'])
        key=feed+'_'+sym
        track=history.setdefault(key,{})
        prior=[track[d] for d in sorted(track) if d<day][-60:]
        pct=100*sum(v<=best['iv'] for v in prior)/len(prior) if len(prior)>=20 else None
        track[day]=best['iv']
        rows.append(dict(symbol=sym,spot=spot,atr=r['atr_pct'],rank=r['atr_rank'],feed=feed,pct=pct,**best))
    print('Options',feed,'eligible',len(stocks),'quoted',len(rows),'errors',errors)
    if checked and not covered:raise RuntimeError('No current option volumes available')
    if stocks and len(errors)==len(stocks):raise RuntimeError('Option chain requests failed')
    if rows:writecsv('quotes.csv',rows,list(rows[0]))
    picks=select(rows)
    lines=[f"**双买观察 ｜ {day} 美东收盘 · {len(picks)} 只**",
        "成交额前500 → 相对波幅前20 → 股价>$50 · 21–30天平值跨式",
        "按两腿卖价合计，优先低于6%，上限8%。每腿买卖价差≤中间价8%。",
        "当日成交量 · 21–30天内行权价距现价±3%合计≥1000张，所选C/P各≥100张。",
        f"通过股价筛选 {len(stocks)} 只，合格报价 {len(rows)} 只，接口失败 {len(errors)} 只。"]
    if feed=='indicative':lines.append('⚠ 含延迟或调整的参考报价，须在券商核价。')
    for x in picks:
        ivtag='IV历史不足' if x['pct'] is None else f"IV分位 {x['pct']:.0f}%"
        lines.append(f"**{x['symbol']}** 股价 {x['spot']:.2f} · 波幅 {x['atr']:.2f}% · 成本 {x['cost']:.2f}%\n"
            f"成交量 C {x['call_vol']} / P {x['put_vol']} · 近价合计 {x['near_vol']} 张\n"
            f"{x['exp']} 同行权价 {x['strike']:g} C {x['call']:.2f} + P {x['put']:.2f} ≈ ${(x['call']+x['put'])*100:.0f}/组 · IV {x['iv']:.1f}% · {ivtag}")
    if not picks:lines.append('今日无通过全部筛选的候选。' if covered else '无合格行情。')
    lines+=['历史波幅前50组从次日开盘起触及±8%：7交易日90.69%，15交易日98.12%。',
            '截至2026-12-21，样本有重叠。仅为原股票组统计，未验证本筛选的期权收益。']
    msg='\n'.join(lines)
    (OUT/'preview.txt').write_text(msg)
    (OUT/'screen.json').write_text(json.dumps(dict(day=day,msg=msg,history=history,count=len(picks),incomplete=bool(errors or (stocks and not checked)))))
    with open(os.environ['GITHUB_OUTPUT'],'a') as f:print('day='+day,file=f)

def send(mode):
    s=json.loads((OUT/'screen.json').read_text())
    STATE.mkdir(exist_ok=True)
    (STATE/'iv.json').write_text(json.dumps(s['history']))
    receipt=STATE/(s['day']+'.ok')
    if receipt.exists():return
    if not s['count'] and mode!='launch':
        if s['incomplete']:raise RuntimeError('Incomplete option coverage; retry at next check')
        print('No matches. No alert.')
        return
    invoke(s['msg'])
    receipt.write_text('confirmed')
    print('Discord confirmed',s['day'],s['count'])

if __name__=='__main__':
    mode=sys.argv[1]
    if mode in ('send','launch'):send(mode)
    else:scan(mode)
