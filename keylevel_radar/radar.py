"""Closed-bar 3-minute key-level research alert. No order execution."""
from __future__ import annotations
import argparse, os, json, math, time, urllib.request, urllib.parse, urllib.error, io
from datetime import datetime, timedelta, time as tm
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import numpy as np
import pandas as pd
from sr_engine import scan
ET=ZoneInfo("America/New_York")
BJ=ZoneInfo("Asia/Shanghai")
HERE=Path(__file__).resolve().parent
DEFAULT="QQQ SPY IWM MU SPCX AMD SOXX NVDA TSLA META MSFT AVGO AAPL AMZN GOOGL ORCL LITE COHR MRVL INTC CRDO LRCX AMAT KLAC NBIS CRWV PLTR MSTR SMH SOXL"
SEMI=set("MU AMD NVDA AVGO LITE COHR MRVL INTC CRDO LRCX AMAT KLAC SOXX SOXL SMH".split())
MARKET={"SPY":"QQQ","QQQ":"SPY","IWM":"SPY","^GSPC":"QQQ"}
MAX_AGE=110
COLS=["open","high","low","close","volume"]
def now(): return datetime.now(ET)
def fetch(symbol, interval, span, prepost=False):
    for n in (1,2):
        try:
            url=f"https://query{n}.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol,safe='')}?"+urllib.parse.urlencode({"interval":interval,"range":span,"includePrePost":str(prepost).lower()})
            with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0"}),timeout=12) as r:
                x=json.load(r)["chart"]["result"][0]
            if x["meta"]["dataGranularity"]!=interval: raise ValueError("granularity")
            f=pd.DataFrame(x["indicators"]["quote"][0],index=pd.to_datetime(x["timestamp"],unit="s",utc=True).tz_convert(ET))
            f=f.reindex(columns=COLS).dropna(subset=COLS[:4]).sort_index()
            return f[~f.index.duplicated(keep="last")]
        except Exception: pass
    raise RuntimeError(f"{symbol} {interval} market data unavailable")
def rth(f): return f.between_time("09:30","15:59")
def aggregate(f, step, source=1):
    """RTH, session-aligned and full groups only; timestamp = end."""
    f=rth(f)
    f=f[(f.index.second==0)&(f.index.microsecond==0)]
    g=f.resample(f"{step}min",origin="start_day",offset="9h30min",closed="left",label="right")
    out=g.agg({"open":"first","high":"max","low":"min","close":"last","volume":"sum"})
    return out[g["close"].count()==step//source].dropna(subset=COLS[:4])
def levels(f):
    if len(f)<21:return []
    # Same confirmed pivot 10/10, 20 pivots, 300-bar width 10%, top 5 strength>=2 as Futu.
    f=f.tail(1200)
    return scan(f.high.tolist(),f.low.tolist(),f.open.tolist(),f.close.tolist())[0]
def static_levels(symbol,cutoff):
    result=[]
    for interval,span in [("30m","60d"),("1d","5y")]:
        try:
            f=fetch(symbol,interval,span)
            if interval=="30m":
                f=f[f.index+pd.Timedelta(minutes=30)<=cutoff]
                for name, x in [("30m",rth(f)),("2h",aggregate(f,120,30))]:
                    result += [(v,name) for v in levels(x)]
            else:
                f=f[f.index.date<cutoff.date()]
                result += [(v,"日线") for v in levels(f)]
                for name, freq in [("周线","W-FRI"),("月线","ME")]:
                    try:
                        a=f.resample(freq).agg({"open":"first","high":"max","low":"min","close":"last","volume":"sum"}).dropna(subset=COLS[:4])
                        a=a[a.index.date<cutoff.date()]
                        result += [(v,name) for v in levels(a)]
                    except Exception: pass
        except RuntimeError: pass
    return result
def atr(f):
    tr=pd.concat([f.high-f.low,(f.high-f.close.shift()).abs(),(f.low-f.close.shift()).abs()],axis=1).max(axis=1)
    return tr.ewm(alpha=1/14,adjust=False,min_periods=14).mean()
def pivots(f,p=2):
    a=[]
    for i in range(p,len(f)-p):
        h=f.high.iloc[i];l=f.low.iloc[i]
        if h>=f.high.iloc[i-p:i].max() and h>f.high.iloc[i+1:i+p+1].max():a.append((i,h,1))
        if l<=f.low.iloc[i-p:i].min() and l<f.low.iloc[i+1:i+p+1].min():a.append((i,l,-1))
    return a
def triangle(f,a):
    # Only pivots confirmed BEFORE breakout bar, genuinely converging with declining highs/rising lows.
    if len(f)<12:return None
    x=f.iloc[-26:-1]; ps=pivots(x)
    hi=[(i,v) for i,v,d in ps if d==1];lo=[(i,v) for i,v,d in ps if d==-1]
    if len(hi)<2 or len(lo)<2:return None
    h1,h2=hi[-2:]; l1,l2=lo[-2:]
    if h2[1]>=h1[1] or l2[1]<=l1[1]:return None
    def line(p,q,t):return p[1]+(q[1]-p[1])*(t-p[0])/(q[0]-p[0])
    end=len(x);u=line(h1,h2,end);l=line(l1,l2,end)
    begin=max(h1[0],l1[0]);gap0=line(h1,h2,begin)-line(l1,l2,begin)
    if not (0<u-l<=gap0*.70 and u-l<=2.5*a):return None
    b=f.iloc[-1];prev=f.iloc[-2]
    if b.close>u+.1*a and prev.close<=line(h1,h2,end-1):return 1,u,l,"三角真实收缩突破"
    if b.close<l-.1*a and prev.close>=line(l1,l2,end-1):return -1,l,u,"三角真实收缩跌破"
def pin(b,a,k):
    body=abs(b.close-b.open); up=b.high-max(b.open,b.close);lo=min(b.open,b.close)-b.low
    if body<=0 or b.high-b.low<.6*a:return 0
    if lo>=3*body and lo>=4*up and b.low<=k+.2*a and k<=min(b.open,b.close)+.2*a and b.close>k:return 1
    if up>=3*body and up>=4*lo and b.high>=k-.2*a and k>=max(b.open,b.close)-.2*a and b.close<k:return -1
    return 0
def isolated(f,j,d,a):
    """A sharp local extreme, not a needle within overlapping price bars."""
    if j==0:return True  # opening-bar preview; no same-session prior bars
    q=f.iloc[j]; prior=f.iloc[max(0,j-3):j]
    return (q.low<prior.low.min()-.10*a if d==1 else q.high>prior.high.max()+.10*a)
def impulse(b,d):
    width=b.high-b.low
    return width>0 and d*(b.close-b.open)>=.35*width
def classic_triangle(f,keys,a):
    """Wait for either a held retest or the second directional candle."""
    b=f.iloc[-1]
    for j in range(len(f)-2,max(10,len(f)-6),-1):
        hit=triangle(f.iloc[:j+1],a)
        if not hit:continue
        d,k,_,_=hit
        nearby=[(v,n) for v,n in keys if abs(v-k)<=.35*a]
        if not nearby:continue
        br=f.iloc[j];after=f.iloc[j+1:]
        if any(d*(x-k)<-.20*a for x in after.close):continue
        tip=after.low.min() if d==1 else after.high.max()
        if not impulse(b,d) or d*(b.close-k)<.10*a:continue
        prev=f.iloc[-2]
        touched=abs(tip-k)<=.25*a and d*(tip-k)>=-.20*a
        if touched and d*(b.close-(prev.high if d==1 else prev.low))>0:
            return d,k,tip,"三角突破后回踩确认",min(nearby,key=lambda z:abs(z[0]-k))[1]
        if len(after)==1 and impulse(br,d) and d*(b.close-br.close)>0 and d*(tip-k)>=0:
            return d,k,tip,"三角突破后第二根跟随",min(nearby,key=lambda z:abs(z[0]-k))[1]
    return None
def detect(f,keys,a):
    """Only completed 3m key-level needle confirmation/failure or triangle follow-through."""
    if len(f)<3 or not math.isfinite(a) or a<=0:return None
    b=f.iloc[-1];p=f.iloc[-2]
    for k,name in sorted(keys,key=lambda z:abs(z[0]-b.close)):
        for j in range(max(0,len(f)-7),len(f)-1):
            q=f.iloc[j]
            if name.startswith("首5") and q.name.time()<tm(9,38):continue
            d=pin(q,a,k)
            if not d or not isolated(f,j,d,a):continue
            tip=q.low if d==1 else q.high
            age=len(f)-1-j
            # An immediate close through the needle tip reverses the setup.
            if age==1 and impulse(b,-d) and d*(b.close-tip)<-.05*a:
                stop=b.high if d==1 else b.low
                return -d,k,stop,"针形失效后反向跟随",name
            if age<2:continue
            after=f.iloc[j+1:-1]
            if d==1:
                if after.low.min()<tip or b.low<tip:continue
                depart=after.high>=k+.35*a
                touch=(after.low<=k+.20*a)&(after.close>k)&(after.low>tip)
                confirm=b.close>max(p.high,k) and impulse(b,d)
                next_ok=impulse(p,d) and p.close>q.close
                follow=b.close>max(q.high,p.high)
            else:
                if after.high.max()>tip or b.high>tip:continue
                depart=after.low<=k-.35*a
                touch=(after.high>=k-.20*a)&(after.close<k)&(after.high<tip)
                confirm=b.close<min(p.low,k) and impulse(b,d)
                next_ok=impulse(p,d) and p.close<q.close
                follow=b.close<min(q.low,p.low)
            if age==2 and next_ok and confirm and follow:
                return d,k,tip,"尖针+第二根方向确认",name
            touches=0;armed=False
            for dep,t in zip(depart,touch):
                if t and armed:touches+=1;armed=False
                elif dep and not t:armed=True
            if 1<=touches<=2 and confirm:
                return d,k,tip,f"关键位针形+{touches}次回踩确认",name
    return classic_triangle(f,keys,a)
def process(s,raw,slow,cutoff):
    raw=raw[raw.index+pd.Timedelta(minutes=1)<=cutoff]
    if raw.empty:return
    three=aggregate(raw,3)
    today=three[three.index.date==cutoff.date()]
    if today.empty or today.index[-1]!=cutoff:return
    if len(today)>=7 and any(today.index[-7:].to_series().diff().dropna()!=pd.Timedelta(minutes=3)):return
    past=three[three.index<cutoff]
    if len(past)<30:return
    a=float(atr(past).iloc[-1]); keys=list(slow)
    for n in [3,5,15]:
        f=aggregate(raw,n)
        # All levels in existence before candidate pattern window, not formed using the signal.
        f=f[f.index<=cutoff-pd.Timedelta(minutes=21)]
        keys += [(v,f"{n}m") for v in levels(f)]
    minute=rth(raw);day=minute[minute.index.date==cutoff.date()]
    opening=day.between_time("09:30","09:34")
    if len(opening)==5:keys.extend([(opening.high.max(),"首5分高"),(opening.low.min(),"首5分低")])
    # Previous day's RTH high/low/close. Premarket from separate included minute bars.
    old=minute[minute.index.date<cutoff.date()]
    if not old.empty:
        prev=old[old.index.date==old.index[-1].date()]
        keys += [(prev.high.max(),"昨高"),(prev.low.min(),"昨低"),(prev.close.iloc[-1],"昨收")]
    pm=raw[raw.index.date==cutoff.date()].between_time("04:00","09:29")
    if len(pm)>=10:keys += [(pm.high.max(),"盘前高"),(pm.low.min(),"盘前低")]
    return today,a,keys
def bias(f):
    if len(f)<4:return 0
    close=f.close.iloc[-1]; baseline=f.close.iloc[-4]
    return 1 if close>baseline and close>f.close.iloc[-3:].mean() else -1 if close<baseline and close<f.close.iloc[-3:].mean() else 0
def pin_preview(s,items):
    """Alert on the first completed 3m needle, not on an unfinished candle."""
    if s not in items:return None
    f,a,keys=items[s]
    if f.empty or not math.isfinite(a) or a<=0:return None
    b=f.iloc[-1]
    refs=[MARKET.get(s,"QQQ")]+(["SOXX"] if s in SEMI and s!="SOXX" else [])
    for k,name in sorted(keys,key=lambda z:abs(z[0]-b.close)):
        if name.startswith("首5") and b.name.time()<tm(9,38):continue
        d=pin(b,a,k)
        if not d or not isolated(f,len(f)-1,d,a):continue
        stop=float(b.low if d==1 else b.high)
        if not (0<d*(b.close-stop)<=3*a):continue
        same=[x for x in refs if x in items and bias(items[x][0])==d]
        opposite=[x for x in refs if x in items and bias(items[x][0])==-d]
        return {"stage":"pin","symbol":s,"direction":d,"kind":"首次3分钟Pin Bar","level":float(k),"tf":name,
                "price":float(b.close),"stop":stop,"refs":refs,"same":same,"opposite":opposite,"time":b.name.isoformat()}
def event(s,items):
    if s not in items:return None
    f,a,keys=items[s]; hit=detect(f,keys,a)
    if not hit:return
    d,k,stop,kind,tf=hit;px=float(f.close.iloc[-1])
    # Require synchronized broad market and semiconductor sector for semiconductor names.
    refs=[MARKET.get(s,"QQQ")]+(["SOXX"] if s in SEMI and s!="SOXX" else [])
    if any(x not in items or bias(items[x][0])!=d for x in refs):return
    relative=None
    if s not in MARKET and s not in {"SOXX","SMH","SOXL"}:
        m=items[refs[0]][0]
        relative=(px/f.open.iloc[0]-m.close.iloc[-1]/m.open.iloc[0])*100
        if d*relative<0:return
    risk=d*(px-stop)
    if not (.08*a<=risk<=3*a):return
    targs=sorted(set(v for v,n in keys if d*(v-px)>0),reverse=d==-1)
    # Two actual levels if available; report R benchmarks as such otherwise.
    t1=targs[0] if targs else px+d*risk
    if d*(t1-px)<risk:return
    t2=targs[1] if len(targs)>1 else px+d*max(2*risk,d*(t1-px)+risk)
    return {"stage":"confirmed","symbol":s,"direction":d,"kind":kind,"level":float(k),"tf":tf,"price":px,"stop":float(stop),"target1":float(t1),"target2":float(t2),"target1_source":"关键位" if targs else "1R基准","target2_source":"关键位" if len(targs)>1 else "R基准","refs":refs,"relative":relative,"time":f.index[-1].isoformat()}
def selected_event(e,items):
    """Conservative secondary-watchlist gate; heuristic, not a validated win rate."""
    if not e or e.get("stage")!="confirmed":return False
    d=e["direction"]
    if any(s not in items or bias(items[s][0])!=d for s in ("QQQ","SPY")):return False
    if e.get("relative") is None or d*e["relative"]<.5:return False
    risk=d*(e["price"]-e["stop"])
    if risk<=0 or e["target1_source"]!="关键位" or d*(e["target1"]-e["price"])<2*risk:return False
    # For secondary names require two distinct retests, not just one needle.
    if "2次回踩确认" not in e["kind"]:return False
    return True
def prioritized_events(s,items,focus):
    if not focus or s in focus:
        return [dict(e,tier="core") for e in (pin_preview(s,items),event(s,items)) if e]
    e=event(s,items)
    return [dict(e,tier="selected")] if selected_event(e,items) else []
def render(e,f):
    import matplotlib;matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    f=f.tail(35);fig,ax=plt.subplots(figsize=(10,4.5))
    for i,b in enumerate(f.itertuples()):
        col="#168f70" if b.close>=b.open else "#d95757"
        ax.vlines(i,b.low,b.high,color=col);ax.add_patch(Rectangle((i-.3,min(b.open,b.close)),.6,max(abs(b.close-b.open),b.close*.00002),color=col))
    for k,col,label in [("level","#e39b17","Key"),("price","#2769bb","Entry ref"),("stop","#d75757","Invalidation"),("target1","#229b69","Target 1"),("target2","#438c69","Target 2")]:
        if k in e:ax.axhline(e[k],color=col,ls="--",label=f"{label} {e[k]:.2f}")
    x=list(range(0,len(f),max(1,len(f)//6)));ax.set_xticks(x,[f.index[i].strftime("%H:%M") for i in x]);ax.legend(ncol=2,fontsize=8);ax.grid(alpha=.15)
    ax.set_title(f"{e['symbol']} | 3-minute closed bars | ET {f.index[-1]:%H:%M}")
    fig.tight_layout();buf=io.BytesIO();fig.savefig(buf,format="png",dpi=140);plt.close(fig);return buf.getvalue()
def msg(e):
    t=datetime.fromisoformat(e["time"]);r=abs(e["price"]-e["stop"])
    if e.get("stage")=="pin":
        return (f"【3分钟Pin Bar首次预警｜正股观察】{e['symbol']} {'偏多针' if e['direction']==1 else '偏空针'}\n"
          f"美东 {t:%m/%d %H:%M}｜北京 {t.astimezone(BJ):%m/%d %H:%M}\n"
          f"{e['tf']}关键位 {e['level']:.2f}｜针形收线 {e['price']:.2f}｜针尖失效位 {e['stop']:.2f}\n"
          f"同向：{' / '.join(e['same']) or '暂无'}；反向：{' / '.join(e['opposite']) or '暂无'}。\n"
          "首次针形预警，非入场确认；等待第二根方向确认或明显回踩，破针尖即失效。未回测胜率。")
    return (f"【{'精选｜' if e.get('tier')=='selected' else ''}3分钟关键位共振｜正股观察】{e['symbol']} {'偏多' if e['direction']==1 else '偏空'}\n"
      f"美东 {t:%m/%d %H:%M}｜北京 {t.astimezone(BJ):%m/%d %H:%M}\n"
      f"{e['kind']}｜{e['tf']}关键位 {e['level']:.2f}\n"
      f"入场参考 {e['price']:.2f}｜结构失效 {e['stop']:.2f}｜风险 {r:.2f}\n"
      f"目标1 {e['target1']:.2f}（{e['target1_source']}），目标2 {e['target2']:.2f}（{e['target2_source']}）\n"
      f"同向：{' / '.join(e['refs'])}。上午观察，持有时长及胜率尚未验证。不是期权成交价或自动下单。")
def post(message,png=None):
    import uuid
    url=os.environ.get("KEYLEVEL_DISCORD_WEBHOOK","").strip()
    if not url:
        secret=HERE/".webhook"
        if secret.exists():url=secret.read_text().strip()
    if not url.startswith("https://discord.com/api/webhooks/") or "?" in url:raise RuntimeError("Webhook not configured")
    boundary=uuid.uuid4().hex;payload=json.dumps({"content":message,"allowed_mentions":{"parse":[]}},ensure_ascii=False).encode()
    if png:
        data=(f"--{boundary}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\nContent-Type: application/json\r\n\r\n".encode()+payload+
        f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"signal.png\"\r\nContent-Type: image/png\r\n\r\n".encode()+png+f"\r\n--{boundary}--\r\n".encode())
        typ=f"multipart/form-data; boundary={boundary}"
    else:data=payload;typ="application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url+"?wait=true",data=data,headers={"Content-Type":typ,"User-Agent":"3m Keylevel Research"},method="POST"),timeout=20) as rr:
            x=json.load(rr)
        if not x.get("id") or not x.get("channel_id"):raise RuntimeError("delivery unconfirmed")
        return x["id"],x["channel_id"]
    except urllib.error.HTTPError as ex:raise RuntimeError(f"Discord HTTP {ex.code}") from None
def batch(func,symbols):
    out={}
    with ThreadPoolExecutor(max_workers=8) as pool:
        fut={pool.submit(func,s):s for s in symbols}
        for x in as_completed(fut):
            try:out[fut[x]]=x.result()
            except Exception as exc: print("unavailable:",fut[x],type(exc).__name__,flush=True)
    return out
def scan_closed_bar(symbols,focus,cache,cutoff,primary_pool,secondary_pool,emit):
    """Collect closed bars independently, retry missing priority data within MAX_AGE.

    emit is called at most once per symbol/direction/stage for this cutoff.
    All comparisons use the same closed cutoff, never subsequent minute bars.
    """
    priority=set(focus or symbols)|{"QQQ","SPY","SOXX","^GSPC"}
    eligible=sorted((s for s in symbols if s in cache),key=lambda s:s not in priority)
    items={};pending={};retry_at={};attempted=set()
    expiry=cutoff+timedelta(seconds=MAX_AGE)
    def submit(s):
        pool=primary_pool if s in priority else secondary_pool
        pending[s]=pool.submit(fetch,s,"1m","5d",True)
    if now()>expiry:return items
    for s in eligible:submit(s)
    try:
        while now()<=expiry:
            # Collect priority results, evaluate them, then work on secondary data.
            # A completed secondary request must not postpone a core alert.
            for group in (priority,set(eligible)-priority):
                changed=False
                for s in eligible:
                    if s not in group:continue
                    f=pending.get(s)
                    if f is None or not f.done():continue
                    del pending[s]
                    try:x=process(s,f.result(),cache[s],cutoff)
                    except Exception as exc:
                        print("unavailable:",s,type(exc).__name__,flush=True);x=None
                    if now()>expiry:break
                    if x is not None:
                        items[s]=x;changed=True
                        if s in priority:
                            print(f"{cutoff:%H:%M} ET first complete {s} +{(now()-cutoff).total_seconds():.1f}s at {now().isoformat()}",flush=True)
                    elif s in priority:
                        retry_at[s]=now()+timedelta(seconds=8)
                if changed and now()<=expiry:
                    for s in eligible:
                        if now()>expiry:break
                        for e in prioritized_events(s,items,focus):
                            if not e or now()>expiry:continue
                            key=(s,e["direction"],e["stage"])
                            if key in attempted:continue
                            attempted.add(key)
                            emit(s,e,items[s][0])
            submitted=False
            for s,t in list(retry_at.items()):
                if now()>=t and now()<=expiry:
                    del retry_at[s];submit(s);submitted=True
            if submitted:continue
            if not pending and not retry_at:break
            remaining=(expiry-now()).total_seconds()
            if remaining<=0:break
            time.sleep(min(2,remaining))
    finally:
        for f in pending.values():f.cancel()
    missing=sorted(priority.intersection(symbols)-items.keys())
    print(f"{cutoff:%H:%M} ET closed 3m: {len(items)}/{len(symbols)} fresh; missing priority: {', '.join(missing) or 'none'}",flush=True)
    return items

def morning_alert_allowed(e,cutoff,attempts):
    """One normal confirmed observation; at most one independent exceptional second.
    Attempts count even on ambiguous Discord delivery, so no accidental over-notification.
    """
    if not tm(9,30)<=cutoff.astimezone(ET).time()<tm(12,0):return False
    if e.get("stage")!="confirmed" or len(attempts)>=2:return False
    if not attempts:return True
    prev=attempts[-1]
    if (cutoff-datetime.fromisoformat(prev["time"])).total_seconds()<1200:return False
    indices={"^GSPC","QQQ","SPY","IWM"}
    # A second coincident index signal isn't a separate opportunity.
    same_group=e["symbol"]==prev["symbol"] or {e["symbol"],prev["symbol"]}<=indices
    if same_group and e["direction"]==prev["direction"]:return False
    risk=e["direction"]*(e["price"]-e["stop"])
    if risk<=0 or e.get("target1_source")!="关键位":return False
    return e["direction"]*(e["target1"]-e["price"])>=2*risk

def run(args):
    focus=set(args.focus.split())
    symbols=tuple(dict.fromkeys(args.focus.split()+args.symbols.split()+["QQQ","SPY","SOXX","^GSPC"]))
    current=now();day=current.date()
    if current.weekday()>=5:return print("non-session")
    # No alerts absent same-day fresh bars; exchange holidays/early close also fail closed.
    start=current.replace(hour=9,minute=30,second=0,microsecond=0)
    end=current.replace(hour=12,minute=0,second=0,microsecond=0)
    if current>=end or (args.once and current<start):return print("closed")
    cachefile=HERE/f"levels_{day}.json"
    if cachefile.exists():cache=json.loads(cachefile.read_text())
    else:
        cache=batch(lambda s:static_levels(s,start),symbols)
        cachefile.write_text(json.dumps(cache))
    last=None
    deadline=min(end,now()+timedelta(minutes=args.run_minutes)) if args.run_minutes else end
    statefile=HERE/f"sent_{day}.json"
    seen=json.loads(statefile.read_text()) if statefile.exists() else {}
    attempts=seen.setdefault("_morning_alert_attempts",[])
    def persist():
        tmp=statefile.with_suffix(".tmp");tmp.write_text(json.dumps(seen));tmp.replace(statefile)
    def emit(s,e,f):
        if not morning_alert_allowed(e,cutoff,attempts):
            print("quiet candidate:",s,e.get("stage"),e.get("kind"),flush=True);return
        key=f"{s}:{e['direction']}:{e['stage']}";prev=seen.get(key)
        if prev and (cutoff-datetime.fromisoformat(prev)).total_seconds()<1200:return
        if (now()-cutoff).total_seconds()>MAX_AGE:return
        print(json.dumps(e,ensure_ascii=False),flush=True)
        if args.live:
            try:
                png=render(e,f)
                if (now()-cutoff).total_seconds()>MAX_AGE:return
                # Reserve a slot before external delivery; timeout cannot spend a third slot.
                attempts.append({"time":cutoff.isoformat(),"symbol":s,"direction":e["direction"]})
                persist()
                receipt=post(msg(e)+f"\n本日确认机会 {len(attempts)}/2；上午策略，12:00 ET 停止新信号。",png)
            except Exception as exc:
                # A timeout may have delivered; do not blindly resend the same bar.
                print("delivery unconfirmed:",s,type(exc).__name__,flush=True);return
            seen[key]=cutoff.isoformat()
            persist()
            print("posted",receipt,flush=True)
    with ThreadPoolExecutor(max_workers=8) as primary_pool, ThreadPoolExecutor(max_workers=8) as secondary_pool:
        while now()<deadline:
            if args.live and len(attempts)>=2:return print("morning alert cap reached")
            current=now()
            elapsed=int((current-start-timedelta(seconds=18)).total_seconds()//180)
            if elapsed<1 or elapsed==last:
                if args.once:return print("no closed signal bar yet")
                time.sleep(8);continue
            cutoff=start+timedelta(minutes=3*elapsed)
            last=elapsed
            scan_closed_bar(symbols,focus,cache,cutoff,primary_pool,secondary_pool,emit)
            if args.once:return
            time.sleep(8)
def main():
    p=argparse.ArgumentParser();p.add_argument("--symbols",default=DEFAULT);p.add_argument("--focus",default="",help="Space-separated priority symbols; others require strict confirmed setup");p.add_argument("--live",action="store_true");p.add_argument("--once",action="store_true");p.add_argument("--run-minutes",type=int,default=0);p.add_argument("--test-notification",action="store_true");p.add_argument("--check-data",action="store_true");a=p.parse_args()
    if a.test_notification:print(post("【监控测试｜非交易信号】3分钟关键位回踩/收缩共振雷达已连通；只发已确认信号，不自动下单。"));return
    if a.check_data:
        for s in ["QQQ","SOXX","MU"]:
            f=fetch(s,"1m","5d",True);print(s,len(f),f.index[-1],len(static_levels(s,now())))
        return
    run(a)
if __name__=="__main__":main()
