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

def narrow(b):
    if len(b)<18:return False
    w=[x['h']-x['l'] for x in b]
    if not (0<min(w[-3:]) and max(w[-3:])<=.8*sum(w[-18:-3])/15):return
    if not b[-3]['v']>b[-2]['v']>b[-1]['v']:return
    return True

def detect(b):
    if len(b)<50 or not narrow(b):return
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

def hairs(b):
    if len(b)<22:return False
    for i in range(len(b)-3,len(b)):
        x=b[i]
        width=x['h']-x['l']
        if width<=0 or abs(x['c']-x['o'])>.38*width:return False
        atr=sum(max(b[j]['h'],b[j-1]['c'])-min(b[j]['l'],b[j-1]['c']) for j in range(i-13,i+1))/14
        if width>.9*atr or x['v']>.85*sum(t['v'] for t in b[i-19:i+1])/20:return False
    return True

def blocked(b):
    if len(b)<=60 or not hairs(b):return
    # Longest qualifying window first, including the three confirmation bars.
    for n in range(min(len(b),250),60,-1):
        match=fit_blocks(b[-n:])
        if match:return match

def fit_blocks(w):
    n=len(w)
    # Full 5-bar groups only, excluding the last three bars.
    def fit(field,select):
        idx=[select(range(i,i+5),key=lambda j:w[j][field]) for i in range(0,n-7,5)]
        mx=sum(idx)/len(idx)
        my=sum(w[j][field] for j in idx)/len(idx)
        slope=sum((j-mx)*(w[j][field]-my) for j in idx)/sum((j-mx)**2 for j in idx)
        return my-slope*mx,slope
    a,m=fit('h',max)
    low,r=fit('l',min)
    if m>=0 or r<=0 or a<=low:return
    apex=(a-low)/(r-m)
    width=(a-low)+(m-r)*(n-1)
    if not n-1<apex<=n+25 or width<=0 or width>.45*(a-low):return
    tol=.25*width
    if all(low+r*i-tol<=w[i]['c']<=a+m*i+tol for i in range(n-3,n)):
        return n,a,m,-low,-r,apex

def draw(sym,day,b,pattern,method='A'):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    n,a,m,c,k,apex=pattern
    fig,ax=plt.subplots(figsize=(11,5),layout='constrained')
    dark=method=='B'
    if dark:
        fig.set_facecolor('#131722')
        ax.set_facecolor('#131722')
        ax.tick_params(colors='white')
        ax.xaxis.label.set_color('white')
        ax.grid(color='#2a2e39',ls=':')
    ax.axvspan(n-3.5,n-.5,color='#ffb74d' if dark else '#ffedac',alpha=.15 if dark else 1)
    for i,x in enumerate(b[-n:]):
        color='#058376' if x['c']>=x['o'] else '#d94858'
        if dark and i>=n-3:color='#ffb74d'
        ax.vlines(i,x['l'],x['h'],color=color,lw=.9)
        ax.vlines(i,x['o'],x['c'],color=color,lw=320/n)
    for p,r in [(a,m),(-c,-k)]:
        ax.plot([0,apex],[p,p+r*apex],color=('#ff5252' if r<0 else '#00e676') if dark else '#2258ce',ls='--' if dark else '-',lw=1.7)
    for level in [max(x['h'] for x in b[-3:]),min(x['l'] for x in b[-3:])]:
        ax.hlines(level,n-4,apex+2,color='#ffb74d' if dark else '#76530b',linestyles='--')
    ax.set_title(f'{method}  |  {sym}   |   {day} ET   |   {n} bars   |   Last 3 highlighted',loc='left',color='white' if dark else 'black')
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

def signals(b,day,model=detect):
    # At most one new event per symbol and timeframe each day.
    for i in range(len(b),49,-1):
        if not b[i-1]['t'].startswith(day):break
        pat=model(b[:i])
        if pat and not model(b[:i-1]):
            return b[:i],pat

def events(b,day):
    grouped={}
    for tag,model in [('A',detect),('B',blocked)]:
        hit=signals(b,day,model)
        if hit:
            seq,pat=hit
            grouped.setdefault(seq[-1]['t'],(seq,{}))[1][tag]=pat
    return list(grouped.values())

def render(s,frame,segment,patterns):
    hi=max(x['h'] for x in segment[-3:]);lo=min(x['l'] for x in segment[-3:])
    stamp=segment[-1]['t']
    lines=[f'**{s} · {frame} 三角末端三根毛 · {"+".join(patterns)}**  {stamp} 美东']
    images=[]
    for tag,pat in patterns.items():
        n,*_,apex=pat
        label='A 包络线' if tag=='A' else 'B 每5根取高低点'
        lines.append(f'{label} · {n}根 · 收口 {(n-1)/apex:.1%} · 距交点 {apex-(n-1):.1f}根')
        images.append(draw(s+'  '+frame,stamp,segment,pat,tag))
    lines.append(f"收盘 {segment[-1]['c']:.4f} ｜ 三根上沿 {hi:.4f} ｜ 下沿 {lo:.4f} ｜ 方向待确认")
    png=images[0]
    if len(images)>1:
        from PIL import Image
        panels=[Image.open(io.BytesIO(x)).convert('RGB') for x in images]
        combined=Image.new('RGB',(panels[0].width,sum(p.height for p in panels)))
        combined.paste(panels[0]);combined.paste(panels[1],(0,panels[0].height))
        buf=io.BytesIO();combined.save(buf,format='PNG');png=buf.getvalue()
    return s,chr(10).join(lines),png

def run(live):
    dates=sessions(260,live=live)
    if not dates:return
    days=[d[0] for d in dates];day=days[-1]
    recent=daily(universe(),dates[-22:])
    names=[s for s,_ in rank(recent,days[-20:])]
    from concurrent.futures import ThreadPoolExecutor
    results=[]
    def intra(group,count):
        parts={s:{} for s in group}
        for s,x in bars(group,'30Min',dates[-count][1],dates[-1][2]):
            if valid(x):parts[s][datetime.fromisoformat(x['t'].replace('Z','+00:00')).astimezone(NY)]=x
        return parts
    def shortlist(group):
        parts=intra(group,15)
        pairs=[];ok=0
        for s in group:
            sample=[recent[d][s] for d in days[-22:] if s in recent[d]]
            if narrow(sample) or hairs(sample):pairs.append((s,'1D'))
            for h in [2,4]:
                b=aggregate(parts[s],dates[-15:],h)
                ok+=len(b)>=18
                if any(narrow(b[:i]) or hairs(b[:i]) for i in range(len(b),17,-1) if b[i-1]['t'].startswith(day)):
                    pairs.append((s,str(h)+'H'))
        return pairs,ok
    def full(group):
        daily_names=[s for s in group if (s,'1D') in candidates]
        intraday_names=[s for s in group if (s,'2H') in candidates or (s,'4H') in candidates]
        history={s:{} for s in daily_names}
        if daily_names:
            for s,x in bars(daily_names,'1Day',dates[0][1].replace(hour=0,minute=0),dates[-1][2]):
                if valid(x):history[s][x['t'][:10]]=dict(x,t=x['t'][:10])
        parts=intra(intraday_names,130) if intraday_names else {}
        rows=[]
        for s in group:
            for frame in ['1D','4H','2H']:
                if (s,frame) not in candidates:continue
                if frame=='1D':
                    b=[]
                    for d in reversed(days):
                        if d not in history[s]:break
                        b.append(history[s][d])
                    b.reverse()
                else:b=aggregate(parts[s],dates[-130:],int(frame[0]))
                for event in events(b,day):rows.append((s,frame,event))
        return rows
    with ThreadPoolExecutor(max_workers=8) as pool:
        checks=list(pool.map(shortlist,[names[i:i+20] for i in range(0,len(names),20)]))
        candidates={p for pairs,_ in checks for p in pairs}
        eligible=[s for s in names if any(p[0]==s for p in candidates)]
        ok=sum(k for _,k in checks)
        print('Checked 500, intraday series with 18+ candles',ok,'preselected',len(eligible),flush=True)
        if ok<900:raise RuntimeError('Insufficient recent history')
        jobs=list(pool.map(full,[eligible[i:i+3] for i in range(0,len(eligible),3)]))
    counts={'A':0,'B':0,'both':0}
    for rows in jobs:
        for s,frame,(segment,patterns) in rows:
            for tag in patterns:counts[tag]+=1
            counts['both']+=int(len(patterns)==2)
            results.append(render(s,frame,segment,patterns))
    print('Independent triggers',counts)
    print(day,'ranked',len(names),'fresh',len(results))
    for s,msg,png in results:
        print(msg)
        if live:
            send(msg,png)
            import time
            time.sleep(1)

if __name__=='__main__':
    run(sys.argv[1:]==['live'] and os.getenv('GITHUB_EVENT_NAME')=='schedule')
