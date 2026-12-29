#!/usr/bin/env python3
"""3m afternoon dynamic two-wave triangle/Pinbar. Read-only market data; alerts only."""
from __future__ import annotations
import argparse
import csv
import io
import json
import math
import os
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, date, timedelta
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo
from statistics import mean

NY, BJ = ZoneInfo("America/New_York"), ZoneInfo("Asia/Shanghai")
STEP = timedelta(minutes=3)
SYMBOLS = ("QQQ","SPY","IWM","MU","SPCX","AMD","SOXX","NVDA","TSLA","META","MSFT","AVGO",
           "AAPL","AMZN","GOOGL","ORCL","LITE","COHR","MRVL","INTC","CRDO","LRCX","AMAT","KLAC",
           "NBIS","CRWV","PLTR","MSTR","SMH","SOXL")
assert len(SYMBOLS) == len(set(SYMBOLS)) == 30 and "SPX" not in SYMBOLS
MAX_SIGNAL_AGE = 115  # seconds after real 3m bar close
SETTLE_SECONDS = 18
LOG = Path("afternoon_radar_events.csv")

@dataclass(frozen=True)
class Bar:
    t: datetime  # NY, opening timestamp
    o: float
    h: float
    l: float
    c: float
    v: float = 0.0

@dataclass(frozen=True)
class Settings:
    pivot: int = 3
    min_convergence: float = .15   # original uses 15% of initial range (not .15%)
    apex_proximity: float = .55
    max_spread_pct: float = .55
    max_body: float = .35
    min_wick: float = .55
    edge_tolerance: float = .25
    narrow_only: bool = True
    narrow_mult: float = .85
    max_waves: int = 2
    cooldown_minutes: int = 20
    am_filter: str = "label"  # off / label / hard
    am_mult: float = 1.0

CFG = Settings()

@dataclass(frozen=True)
class Event:
    symbol: str
    index: int
    time: datetime
    wave: int
    kind: str
    price: float
    spread: float
    spread_pct: float
    ratio: float
    am_ratio: float | None
    upper_anchor: tuple[int,float]
    lower_anchor: tuple[int,float]
    upper: float
    lower: float

    @property
    def key(self):
        return (self.symbol, self.time.isoformat(), self.wave, self.kind)

def at(day: date, hhmm: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{hhmm}:00").replace(tzinfo=NY)

def clock() -> datetime:
    return datetime.now(NY)

def am_range(bars: list[Bar], day: date) -> float | None:
    m = [b for b in bars if at(day,"09:30") <= b.t < at(day,"13:00")]
    # Real data quality, not a strategy threshold: history requires >=90% of 70 morning bars.
    if len(m) < 63 or m[0].t > at(day,"09:33") or m[-1].t < at(day,"12:54"):
        return None
    lo, hi = min(b.l for b in m), max(b.h for b in m)
    return (hi-lo)/lo*100 if lo > 0 else None

def indicators(bars: list[Bar], prior: list[Bar]):
    """SMA(range,14) and Wilder ATR; history seeds ATR without lookahead."""
    a = prior + bars
    rngs, atrs = [], []
    tr_seed=[]; atr=None
    for i,b in enumerate(a):
        r=b.h-b.l
        tr=max(r,abs(b.h-a[i-1].c),abs(b.l-a[i-1].c)) if i else r
        if atr is None:
            tr_seed.append(tr)
            if len(tr_seed)==14: atr=mean(tr_seed)
        else: atr=(atr*13+tr)/14
        rngs.append(r); atrs.append(atr)
    offset=len(prior)
    return [(mean(rngs[j-13:j+1]) if j>=13 else None, atrs[j]) for j in range(offset,len(a))]

def pivot(bars, i, p, high=True):
    j=i-p
    if j-p<0: return None
    data=[b.h if high else b.l for b in bars[j-p:i+1]]
    x=data[p]
    # Pine-style tie: most recent equal extremum within the confirmed window.
    if high:
        ok=all(x>=q for q in data[:p]) and all(x>q for q in data[p+1:])
    else:
        ok=all(x<=q for q in data[:p]) and all(x<q for q in data[p+1:])
    return (j,x) if ok else None

def scan(symbol: str, bars: list[Bar], past_am: list[float], prior: list[Bar] | None = None, cfg=CFG):
    """Replay only already-closed bars of one session; deterministic Pine state machine.
    No future bars used. One observation and one Pinbar per wave. Same-bar Pinbar takes priority.
    """
    if not bars: return []
    day=bars[0].t.date()
    if any(b.t.date()!=day for b in bars): raise ValueError("scan expects one session")
    if am_range(bars,day) is None: return []
    prior=prior or []
    stats=indicators(bars,prior)
    am_end=at(day,"13:00"); pm_end=at(day,"15:55")
    ah=al=None; pmh=pml=None; wstart=None; wave=1
    watch=buy=False; buy_t=None; reset=None
    day_h=day_l=None; events=[]
    am_avg=mean(past_am[-20:]) if len(past_am)>=5 else None
    for i,b in enumerate(bars):
        if at(day,"09:30")<=b.t<am_end:
            if ah is None or b.h>ah[1]: ah=(i,b.h)
            if al is None or b.l<al[1]: al=(i,b.l)
            day_h=ah[1]; day_l=al[1]; wstart=i
            continue
        if not am_end<=b.t<pm_end or ah is None or al is None: continue
        ph,pl=pivot(bars,i,cfg.pivot),pivot(bars,i,cfg.pivot,False)
        if ph and ph[0]>wstart and ph[1]<ah[1] and (not pmh or ph[1]<pmh[1]): pmh=ph
        if pl and pl[0]>wstart and pl[1]>al[1] and (not pml or pl[1]>pml[1]): pml=pl
        ar=ah[1]-al[1]
        has_u=pmh is not None and ah[1]-pmh[1]>=ar*cfg.min_convergence
        has_l=pml is not None and pml[1]-al[1]>=ar*cfg.min_convergence
        valid=ar>0 and (has_u or has_l) and b.h<=ah[1]*1.003 and b.l>=al[1]*.997
        u=l=w=None
        if valid:
            def project(anchor, second):
                return anchor[1]+(second[1]-anchor[1])/max(1,second[0]-anchor[0])*(i-anchor[0])
            u=project(ah,pmh if has_u else (i,ah[1]))
            l=project(al,pml if has_l else (i,al[1]))
            if u>l: w=u-l
        wz=w is not None and w/ar<=cfg.apex_proximity and w/b.c*100<=cfg.max_spread_pct
        day_pct=(day_h-day_l)/day_l*100
        amr=day_pct/am_avg if am_avg and am_avg>0 else None
        am_ok=cfg.am_filter!="hard" or amr is None or amr>=cfg.am_mult
        avgrng,atr=stats[i]
        evt=None
        if wz and not watch:
            watch=True
            if am_ok: evt="WATCH"
        rng=b.h-b.l
        narrow=(not cfg.narrow_only) or (avgrng is not None and rng<=avgrng*cfg.narrow_mult)
        pin_body=rng>0 and abs(b.c-b.o)/rng<=cfg.max_body
        bear=pin_body and (b.h-max(b.o,b.c))/rng>=cfg.min_wick
        bull=pin_body and (min(b.o,b.c)-b.l)/rng>=cfg.min_wick
        tol=w*cfg.edge_tolerance if w is not None else 0
        upper=wz and b.h>=u-tol and b.c<=u+tol*.5 and bear and narrow
        lower=wz and not upper and b.l<=l+tol and b.c>=l-tol*.5 and bull and narrow
        if (upper or lower) and not buy:
            buy=True; buy_t=b.t
            if am_ok: evt="A+" if upper else "A"
        if evt:
            events.append(Event(symbol,i,b.t,wave,evt,b.c,w,w/b.c*100,w/ar,amr,ah,al,u,l))
        broken=valid and atr is not None and (b.c>u+atr*.15 or b.c<l-atr*.15)
        cooled=buy_t is not None and (b.t-buy_t)>=timedelta(minutes=cfg.cooldown_minutes)
        if buy and wave<cfg.max_waves and (broken or cooled) and (reset is None or i-reset>=4):
            recent=range(max(0,i-14),i+1)
            hi=max(recent,key=lambda j:(bars[j].h,j))
            # For equal low select latest, as Pine lowestbars.
            lo=min(recent,key=lambda j:(bars[j].l,-j))
            ah=(hi,bars[hi].h); al=(lo,bars[lo].l)
            wstart=i; pmh=pml=None; wave+=1; watch=buy=False; buy_t=None; reset=i
    return events

def get_json(url, params):
    key=os.getenv("ALPACA_API_KEY","").strip()
    secret=os.getenv("ALPACA_SECRET_KEY","").strip()
    if not key or not secret: raise RuntimeError("缺少 Alpaca API Secrets")
    req=Request(url+"?"+urlencode(params), headers={"APCA-API-KEY-ID":key,"APCA-API-SECRET-KEY":secret,"Accept":"application/json"})
    for attempt in range(3):
        try:
            with urlopen(req,timeout=20) as res: return json.load(res)
        except HTTPError as e:
            if e.code not in (429,500,502,503,504) or attempt==2: raise RuntimeError(f"Alpaca HTTP {e.code}") from None
        except (URLError,TimeoutError):
            if attempt==2: raise RuntimeError("Alpaca network failure") from None
        time.sleep(2**attempt)
    raise RuntimeError("Alpaca failed")

def calendar(day):
    x=get_json("https://paper-api.alpaca.markets/v2/calendar",
               {"start":str(day-timedelta(days=45)),"end":str(day)})
    return x

def get_bars(start,end,feed):
    params={"symbols":",".join(SYMBOLS),"timeframe":"3Min","feed":feed,"adjustment":"raw",
            "start":start.isoformat(),"end":end.isoformat(),"limit":10000}
    by={s:{} for s in SYMBOLS}
    seen=set()
    while True:
        p=get_json("https://data.alpaca.markets/v2/stocks/bars",params)
        if not isinstance(p,dict) or "bars" not in p: raise RuntimeError("Alpaca bars response invalid")
        for sym, records in (p["bars"] or {}).items():
            if sym not in by: continue
            for r in records:
                t=datetime.fromisoformat(r["t"].replace("Z","+00:00")).astimezone(NY)
                b=Bar(t,*[float(r[k]) for k in ("o","h","l","c","v")])
                if start<=t<end and (t-start)%STEP==timedelta(0) and all(math.isfinite(x) for x in (b.o,b.h,b.l,b.c,b.v)) and 0<b.l<=min(b.o,b.c)<=max(b.o,b.c)<=b.h and b.v>=0:
                    by[sym][t]=b
        token=p.get("next_page_token")
        if not token: break
        if token in seen: raise RuntimeError("Alpaca pagination loop")
        seen.add(token); params["page_token"]=token
    return {s:sorted(xs.values(),key=lambda b:b.t) for s,xs in by.items()}

def latest_closed_start(now, start, end):
    elapsed=(min(now-timedelta(seconds=SETTLE_SECONDS),end)-start)//STEP
    return start+(elapsed-1)*STEP

def message(e,feed):
    stamp=e.time+STEP
    am="样本不足" if e.am_ratio is None else ("高波动" if e.am_ratio>=CFG.am_mult else "偏低")+f"({e.am_ratio:.2f}x)"
    label={"WATCH":"👀 观察就绪","A+":"🔥 A+ 上轨窄幅Pinbar · 形态确认","A":"⚡ A级 下轨窄幅Pinbar · 形态确认"}[e.kind]
    return (f"[3m午后收口] **{e.symbol}** (${e.price:.2f}) [W{e.wave}] | {label}\n"
            f"北京 {stamp.astimezone(BJ):%m-%d %H:%M} / 美东 {stamp:%H:%M} K线收盘\n"
            f"轨距 ${e.spread:.2f} ({e.spread_pct:.2f}%) | 初始轨距比 {e.ratio:.0%} | 上午{am}\n"
            f"上轨 {e.upper:.2f} · 下轨 {e.lower:.2f} | {feed.upper()} | 仅形态预警，不下单")

def render(e,bars,demo=False):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    bars=bars[:e.index+1]
    fig,ax=plt.subplots(figsize=(10,5.3),dpi=125)
    fig.patch.set_facecolor("#101828"); ax.set_facecolor("#101828")
    for i,b in enumerate(bars):
        color="#2dd4bf" if b.c>=b.o else "#fb7185"
        ax.vlines(i,b.l,b.h,color=color,linewidth=.8)
        ax.add_patch(Rectangle((i-.31,min(b.o,b.c)),.62,max(abs(b.c-b.o),b.c*.00003),facecolor=color,edgecolor=color,linewidth=.4))
    for anchor,value,col in [(e.upper_anchor,e.upper,"#fb7185"),(e.lower_anchor,e.lower,"#38bdf8")]:
        ax.plot([anchor[0],e.index],[anchor[1],value],color=col,linewidth=2)
    ax.scatter([e.index],[e.price],marker="D",color="#facc15",s=40,zorder=8)
    ax.axvline(e.index,color="#facc15",linestyle=":",alpha=.6)
    ticks=list(range(0,len(bars),max(1,len(bars)//7)))
    ax.set_xticks(ticks,[bars[i].t.astimezone(BJ).strftime("%H:%M") for i in ticks])
    ax.tick_params(colors="#cbd5e1"); ax.grid(alpha=.17,color="#94a3b8")
    for spine in ax.spines.values(): spine.set_color("#334155")
    ax.set_title(f"{'SIMULATED / ' if demo else ''}{e.symbol} | 3m | W{e.wave} {e.kind} | {e.price:.2f} | gap {e.spread:.2f}",color="white")
    ax.set_xlabel("Beijing time (UTC+8)",color="#cbd5e1")
    fig.tight_layout()
    out=io.BytesIO();fig.savefig(out,format="png",facecolor=fig.get_facecolor());plt.close(fig)
    return out.getvalue()

def send_discord(msg,png):
    url=os.getenv("AFTERNOON_RADAR_WEBHOOK","").strip()
    p=urlsplit(url)
    if (p.scheme!="https" or p.hostname not in ("discord.com","discordapp.com") or p.query or p.fragment
        or p.username or p.password or not re.fullmatch(r"/api/(?:v\d+/)?webhooks/\d+/[A-Za-z0-9_.-]+",p.path)):
        raise RuntimeError("未配置有效的 AFTERNOON_RADAR_WEBHOOK Secret")
    boundary="----radar"+uuid.uuid4().hex
    payload=json.dumps({"content":msg,"allowed_mentions":{"parse":[]},"attachments":[{"id":0,"filename":"triangle.png"}]},ensure_ascii=False).encode()
    data=b"".join([f"--{boundary}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\nContent-Type: application/json\r\n\r\n".encode(),payload,b"\r\n",
    f"--{boundary}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"triangle.png\"\r\nContent-Type: image/png\r\n\r\n".encode(),png,
    f"\r\n--{boundary}--\r\n".encode()])
    req=Request(url+"?wait=true",data=data,headers={"Content-Type":f"multipart/form-data; boundary={boundary}",
        "User-Agent":"DiscordBot (https://github.com/wz924451-lgtm/qqq-5m-triangle, 1.0)"},method="POST")
    for attempt in range(3):
        try:
            with urlopen(req,timeout=15) as res:
                if not json.load(res).get("id"): raise RuntimeError("Discord未确认消息ID")
            return
        except HTTPError as err:
            if err.code!=429 or attempt==2:
                # Log only numeric API error code, without URL/key or raw HTML.
                try: api_code=json.load(err).get("code")
                except Exception: api_code=None
                extra=f" (Discord API code {api_code})" if isinstance(api_code,int) else ""
                raise RuntimeError(f"Discord HTTP {err.code}"+extra) from None
            try: delay=min(10,float(json.load(err).get("retry_after",2)))
            except Exception: delay=2
            time.sleep(delay)
        except (URLError,TimeoutError): raise RuntimeError("Discord连接异常；请查看频道是否收到") from None

def log_event(e,status):
    new=not LOG.exists()
    with LOG.open("a",newline="",encoding="utf-8") as f:
        writer=csv.writer(f)
        if new:writer.writerow(["symbol","bar_close_et","wave","kind","price","spread","am_ratio","status"])
        writer.writerow([e.symbol,(e.time+STEP).isoformat(),e.wave,e.kind,e.price,e.spread,e.am_ratio,status])

def run(mode):
    feed=os.getenv("ALPACA_FEED","iex").strip().lower()
    if feed not in ("iex","sip"): raise RuntimeError("仅允许实时 IEX/SIP")
    day=clock().date(); sessions=calendar(day)
    today=next((s for s in sessions if s["date"]==str(day)),None)
    if not today: print("非交易日，退出");return
    start,end=at(day,today["open"]),at(day,today["close"])
    if start.hour!=9 or start.minute!=30: raise RuntimeError("非标准开盘时间")
    if end<=at(day,"13:00") or clock()>=end+timedelta(seconds=SETTLE_SECONDS+20):
        print("无午后交易时段 / 已收盘，退出");return
    print("Alpaca feed:",feed,"symbols:",len(SYMBOLS),flush=True)
    hist={s:[] for s in SYMBOLS}; pri={s:[] for s in SYMBOLS}
    normal=[s for s in sessions if s["date"]<str(day) and s["close"]>="13:00"][-20:]
    for h in normal:
        d=date.fromisoformat(h["date"])
        try: data=get_bars(at(d,h["open"]),at(d,h["close"]),feed)
        except RuntimeError as ex: print("历史样本获取失败:",str(ex),flush=True);continue
        for s,bs in data.items():
            val=am_range(bs,d)
            if val is not None: hist[s].append(val)
            # Keep last session's final 150 bars for Wilder warmup and SMA.
            if bs: pri[s]=bs[-150:]
    print("历史样本数:",{s:len(x) for s,x in hist.items()},flush=True)
    if mode=="live" and not os.getenv("AFTERNOON_RADAR_WEBHOOK","").strip():
        raise RuntimeError("缺少 AFTERNOON_RADAR_WEBHOOK")
    seen=set(); last=None; was_missing=set(); last_err=None
    while True:
        now=clock()
        if now.date()!=day or now>end+timedelta(seconds=SETTLE_SECONDS+20): break
        expected=latest_closed_start(now,start,end)
        if expected>=start and (last!=expected or was_missing):
            try: data=get_bars(start,expected+STEP,feed)
            except RuntimeError as ex:
                print("本轮未获取行情:",str(ex),flush=True)
                last_err=str(ex)
                if mode=="dry-run": raise
                time.sleep(15);continue
            new_missing=set(); available=0
            for s,bs in data.items():
                if not bs or bs[-1].t!=expected:
                    new_missing.add(s); continue
                available+=1
                if expected<at(day,"13:00"):continue
                if am_range(bs,day) is None: new_missing.add(s); continue
                for e in scan(s,bs,hist[s],pri[s]):
                    if e.key in seen: continue
                    # Never send retrospective or incomplete signals. At first run, only latest closed bar.
                    if e.time!=expected or not 0<=(clock()-(e.time+STEP)).total_seconds()<=MAX_SIGNAL_AGE:
                        seen.add(e.key);continue
                    msg=message(e,feed)
                    print(msg.replace("\n"," | "),flush=True)
                    if mode=="live":
                        try: send_discord(msg,render(e,bs))
                        except RuntimeError as ex:
                            print("发送失败",s,str(ex),flush=True);log_event(e,"send_failed");raise
                    log_event(e,"sent" if mode=="live" else "dry-run");seen.add(e.key)
            print(f"{expected:%H:%M} ET 已收盘3m | 行情 {available}/{len(SYMBOLS)} | 不足/未更新: {','.join(sorted(new_missing)) or '-'}",flush=True)
            last_err=None;last=expected;was_missing=new_missing
            if mode=="dry-run":
                if not available: raise RuntimeError("无最新行情，不能验证")
                return
        if mode=="dry-run": print("尚未有收盘K线");return
        time.sleep(12 if was_missing else 8)
    if last_err: raise RuntimeError("收盘前最终行情获取失败: "+last_err)
    print("午后监控结束",flush=True)

def demo_bars():
    d=date(2026,12,28); start=at(d,"09:30")
    # Intentional deterministic simulated pattern (not market data).
    bs=[Bar(start+i*STEP,100,100.2,99.8,100,1000) for i in range(70)]
    bs[0]=Bar(bs[0].t,100,104,96,100,1000)
    # Confirm lower high and higher low on different bars after AM.
    levels=[(100.25,99.85),(100.32,99.84),(100.42,99.82),(100.5,99.82),(100.38,99.68),(100.28,99.65),
            (100.25,99.7),(100.22,99.76),(100.17,99.8),(100.15,99.83),(100.12,99.9),(100.1,99.95)]
    for h,l in levels:
        mid=(h+l)/2;bs.append(Bar(start+len(bs)*STEP,mid,h,l,mid,1000))
    # At next bar after WATCH, upper-edge narrow bearish pin.
    bs[79]=Bar(bs[79].t,100.02,100.20,99.99,100.03,1000)
    return bs

def demo(notify=False):
    bs=demo_bars()
    # Use actual engine with same defaults, extend moving range until watch.
    ev=scan("DEMO",bs,[2.5]*20)
    if not ev:
        raise RuntimeError("模拟数据未触发原始规则，测试失败")
    e=ev[0];png=render(e,bs,True);Path("afternoon_radar_demo.png").write_bytes(png)
    print("模拟测试:",e.kind,e.wave,e.spread)
    if notify:send_discord("【模拟测试，非真实行情】\n"+message(e,"demo"),png)

def main():
    p=argparse.ArgumentParser();p.add_argument("--mode",choices=["live","dry-run","demo","test-notification"],default="demo")
    a=p.parse_args()
    if a.mode in ("demo","test-notification"):demo(a.mode=="test-notification")
    else:run(a.mode)

if __name__=="__main__":main()
