"""2H, 4H and daily post-close contraction. No orders or option account state."""
import os,sys,json,math,uuid,io
from pathlib import Path
from urllib.request import Request,build_opener
from discord_alert import target, NoRedirect
from market import daily,universe,rank,sessions,bars,valid

def edge(y):
    # Translate a least-squares slope to the outer envelope of the pre-signal bars.
    n=len(y)
    slope=sum((i-(n-1)/2)*a for i,a in enumerate(y))*12/(n*(n*n-1))
    return max(a-i*slope for i,a in enumerate(y)),slope

def detect(b):
    if len(b)<50:return
    w=[x['h']-x['l'] for x in b]
    if not (0<min(w[-3:]) and max(w[-3:])<=.8*sum(w[-18:-3])/15):return
    if not b[-3]['v']>b[-2]['v']>b[-1]['v']:return
    for n in range(min(len(b),250),49,-1):
        pre=b[-n:-3]
        h=[x['h'] for x in pre];l=[-x['l'] for x in pre]
        a,m=edge(h);c,k=edge(l)
        if m>=0 or k>=0:continue
        apex=(a+c)/(-m-k)
        if not n-1<apex or (n-3)/apex<.8:continue
        # Both edges must be approached early and late, before the last three bars.
        def supported(y,p,r):
            hits=[i for i,v in enumerate(y) if p+i*r-v<=.1*(a+c+i*(m+k))]
            return hits and hits[0]<=.2*(n-1) and hits[-1]>=.55*(n-1)
        if not supported(h,a,m) or not supported(l,c,k):continue
        if not all(-c-k*i<=x['l']<=x['h']<=a+m*i for i,x in enumerate(b[-3:],n-3)):continue
        return n,a,m,c,k,apex

def draw(sym,day,b,pattern):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    n,a,m,c,k,apex=pattern
    fig,ax=plt.subplots(figsize=(11,5),layout='constrained')
    ax.axvspan(n-3.5,n-.5,color='#ffedac')
    for i,x in enumerate(b[-n:]):
        color='#058376' if x['c']>=x['o'] else '#d94858'
        ax.vlines(i,x['l'],x['h'],color=color,lw=.9)
        ax.vlines(i,x['o'],x['c'],color=color,lw=320/n)
    for p,r in [(a,m),(-c,-k)]:
        ax.plot([0,apex],[p,p+r*apex],color='#2258ce',lw=1.7)
    for level in [max(x['h'] for x in b[-3:]),min(x['l'] for x in b[-3:])]:
        ax.hlines(level,n-4,apex+2,color='#76530b',linestyles='--')
    ax.set_title(f'{sym}   |   {day} ET   |   {n} bars   |   Last 3 highlighted',loc='left')
    ax.set_xlabel('Bars from start')
    stream=io.BytesIO();fig.savefig(stream,dpi=130);plt.close(fig)
    return stream.getvalue()

def send(message,png):
    url,dest=target()
    boundary=uuid.uuid4().hex
    payload=json.dumps(dict(content=message,allowed_mentions=dict(parse=[])))
    data=(f'--{boundary}\r\nContent-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json\r\n\r\n{payload}\r\n--{boundary}\r\nContent-Disposition: form-data; name="files[0]"; filename="daily.png"\r\nContent-Type: image/png\r\n\r\n'.encode()+png+f'\r\n--{boundary}--\r\n'.encode())
    req=Request(url+'?wait=true',data=data,headers={'Content-Type':'multipart/form-data; boundary='+boundary,'User-Agent':'DailyTriangle/1.0'})
    try:
        with build_opener(NoRedirect()).open(req,timeout=25) as res:
            result=json.load(res)
        if str(result['webhook_id'])!=dest or not result['attachments']:raise ValueError()
    except Exception:raise RuntimeError('Discord chart delivery not confirmed') from None

from datetime import datetime,timedelta
from market import NY

def aggregate(parts,dates,hours):
    # Match regular-session candles anchored to the exchange open. Never mix dates.
    out=[]
    step=timedelta(minutes=30)
    for day,start,end in dates:
        while start<end:
            stop=min(start+timedelta(hours=hours),end)
            units=int((stop-start)/step)
            chunk=[parts.get(start+i*step) for i in range(units)]
            if not all(chunk):
                out.clear()
            else:
                out.append(dict(t=stop.strftime('%Y-%m-%d %H:%M'),o=chunk[0]['o'],c=chunk[-1]['c'],
                                h=max(x['h'] for x in chunk),l=min(x['l'] for x in chunk),
                                v=sum(x['v'] for x in chunk)/units))
            start=stop
    return out

def signals(b,day):
    # At most one new event per symbol and timeframe each day.
    for i in range(len(b),49,-1):
        if not b[i-1]['t'].startswith(day):break
        pat=detect(b[:i])
        if pat and not detect(b[:i-1]):
            return b[:i],pat

def run(live):
    dates=sessions(260,live=live)
    if not dates:return
    days=[d[0] for d in dates];day=days[-1]
    recent=daily(universe(),dates[-20:])
    names=[s for s,_ in rank(recent,days[-20:])]
    results=[];usable=dict.fromkeys(['1D','4H','2H'],0)
    for i in range(0,500,40):
        group=names[i:i+40]
        history={s:{} for s in group}
        parts={s:{} for s in group}
        for s,x in bars(group,'1Day',dates[0][1].replace(hour=0,minute=0),dates[-1][2]):
            if valid(x):history[s][x['t'][:10]]=dict(x,t=x['t'][:10])
        for s,x in bars(group,'30Min',dates[-130][1],dates[-1][2]):
            if valid(x):parts[s][datetime.fromisoformat(x['t'].replace('Z','+00:00')).astimezone(NY)]=x
        for s,data in history.items():
            dailybars=[]
            for d in reversed(days):
                if d not in data:break
                dailybars.append(data[d])
            dailybars.reverse()
            for frame,b in [('1D',dailybars),('4H',aggregate(parts[s],dates[-130:],4)),('2H',aggregate(parts[s],dates[-130:],2))]:
                usable[frame]+=len(b)>=50
                event=signals(b,day)
                if not event:continue
                segment,pat=event
                n,*_,apex=pat
                hi=max(x['h'] for x in segment[-3:]);lo=min(x['l'] for x in segment[-3:])
                stamp=segment[-1]['t']
                msg=(f'**{s} · {frame} 三角末端三根毛**  {stamp} 美东\n'
                     f'{segment[-n]["t"]} 起 · {n} 根K线 · 收口进度 {(n-1)/apex:.1%} · 单位时间缩量\n'
                     f'三根上沿 {hi:.4f} ｜ 下沿 {lo:.4f} ｜ 信号形成时方向待确认')
                results.append((s,msg,draw(s+'  '+frame,stamp,segment,pat)))
        print('Checked',min(i+40,500),usable,flush=True)
    print(day,'ranked',len(names),'50+ bars',usable,'fresh',len(results))
    if min(usable.values())<400:raise RuntimeError('Insufficient history')
    for s,msg,png in results:
        print(msg)
        if live:
            send(msg,png)
            import time
            time.sleep(1)

if __name__=='__main__':
    run(sys.argv[1:]==['live'] and os.getenv('GITHUB_EVENT_NAME')=='schedule')
