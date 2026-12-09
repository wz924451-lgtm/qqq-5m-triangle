"""Premarket 135 | Python 3.11+ | read-only market scanner"""
import csv,json,sys,time,os,re,statistics as st
from datetime import datetime,timedelta,time as T
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError
os.chdir(Path(__file__).resolve().parent)
NY=ZoneInfo("America/New_York")
DATA="https://data.alpaca.markets"
API="https://paper-api.alpaca.markets/v2"
C=json.loads(Path("config.json").read_text(encoding="utf-8-sig"))
C.update(key=os.getenv("ALPACA_KEY",C["key"]),secret=os.getenv("ALPACA_SECRET",C["secret"]),discord=os.getenv("DISCORD_WEBHOOK",C["discord"]))
POOL=set(C["symbols"].split())
REF={"QQQ","SMH"}
def now(): return datetime.now(NY)
def dt(s): return datetime.fromisoformat(s.replace("Z","+00:00")).astimezone(NY)
def at(d,h,m=0,s=0): return datetime.combine(d,T(h,m,s),NY)
def api(url,**q):
    req=Request(url+"?"+urlencode(q),headers={"APCA-API-KEY-ID":C["key"],"APCA-API-SECRET-KEY":C["secret"]})
    try:
        with urlopen(req,timeout=12) as f:return json.load(f)
    except HTTPError as e: raise RuntimeError(f"HTTP {e.code} {url} 请检查 Paper 密钥、数据权限及频率") from None
def pages(url,field,**q):
    while True:
        a=api(url,**q)
        yield a[field] or {}
        if not a.get("next_page_token"):break
        q["page_token"]=a["next_page_token"]
def dates(d):
    return [d+timedelta(days=i) for i in range(7) if (d+timedelta(days=i)).weekday() in (0,2,4)]
def eligible(d):
    keep=POOL.copy()
    days=dates(d)
    cal=api(API+"/calendar",start=d,end=d+timedelta(days=21))
    sessions={x["date"] for x in cal}
    if str(d) not in sessions:return set()
    # Skip closed weekdays, but require evidence for every weekday from an open session.
    for day in days:
        while str(day) not in sessions:
            day+=timedelta(days=7)
            if (day-d).days>21:raise ValueError("交易日历不足")
        seen=set()
        for rows in pages(API+"/options/contracts","option_contracts",underlying_symbols=",".join(sorted(keep)),expiration_date=day,status="active",limit=1000):
            seen.update(x["underlying_symbol"] for x in rows if x["expiration_date"]==str(day) and x.get("tradable",True) and x.get("root_symbol",x["underlying_symbol"])==x["underlying_symbol"])
            if seen>=keep:break
        keep &= seen
        print(day,"合格",sorted(keep),flush=True)
        if not keep:break
    return keep
def bars(names,start,end,tf="1Min"):
    out={s:{} for s in names}
    for block in pages(DATA+"/v2/stocks/bars","bars",symbols=",".join(sorted(names)),start=start.isoformat(),end=end.isoformat(),timeframe=tf,feed=C["feed"],adjustment="split",limit=10000):
        for s,items in block.items():
            for b in items:out[s][dt(b["t"])]=b
    return out
def events(d):
    with open("events.csv",encoding="utf-8-sig") as f:
        return [r for r in csv.DictReader(f) if str(d)<=r["date"]<=str(d+timedelta(days=7))]
def headlines(names,t):
    news={}
    for batch in pages(DATA+"/v1beta1/news","news",symbols=",".join(sorted(names)),start=(t-timedelta(hours=24)).isoformat(),end=t.isoformat(),limit=50,sort="desc"):
        for a in batch:
            h=a["headline"]
            if not re.search(r'buy.?back|repurchas|guidance|earnings|forecast|contract|upgrade|downgrade|offering|restriction|acqui|approval|merger|export|raised|lowers|launch',h,re.I):continue
            for s in set(a["symbols"])&names:news.setdefault(s,h[:115])
    return news
def pct(a,b):return 100*(a/b-1)
# Adapted from simonro/edge-scanner scanner/state.py (MIT, see LICENSE-Edge.txt).
class Premarket:
    def __init__(self):
        self._pm_high=self._pm_low=self._pm_last=None
        self._pm_vol=0
    def update(self,high,low,close,vol):
        self._pm_high = high if self._pm_high is None else max(self._pm_high, high)
        self._pm_low = low if self._pm_low is None else min(self._pm_low, low)
        self._pm_vol += vol
        self._pm_last = close
def metrics(b,t):
    seq=sorted((u,v) for u,v in b.items() if at(t.date(),4)<=u<min(t,at(t.date(),9,30)))
    if not seq or (t-seq[-1][0]).total_seconds()>125:return None
    if t>=at(t.date(),9,30) and seq[-1][0]!=at(t.date(),9,29):return None
    pm=Premarket()
    for _,x in seq:pm.update(x.get("h",x["c"]),x.get("l",x["c"]),x["c"],x["v"])
    last=pm._pm_last
    total=sum(x["v"]*x.get("vw",x["c"]) for _,x in seq)
    if total<C["min_dollars"]:return None
    best={}
    for i in range(1,len(seq)):
        for n in (1,2,3,5):
            if i<n:continue
            win=seq[i-n:i+1]
            if (win[-1][0]-win[0][0]).total_seconds()!=60*n:continue
            prices=[x["c"] for _,x in win]
            move=pct(prices[-1],prices[0])
            if abs(move)<C["jump_pct"]:continue
            path=sum(abs(y-x) for x,y in zip(prices,prices[1:]))
            if abs(prices[-1]-prices[0])<.8*path:continue
            base=[x["v"] for _,x in seq[max(0,i-n-19):i-n+1]]
            if len(base)<5:continue
            vol=sum(x["v"] for _,x in win[1:])
            rv=vol/n/max(1,st.median(base))
            if rv<C["burst_ratio"] or vol*prices[-1]<C["burst_dollars"]:continue
            side=1 if move>0 else -1
            hold=(last-prices[0])/(prices[-1]-prices[0])
            quality=abs(move)*max(0,min(1,hold))
            if quality>best.get(side,(-1,))[0]:best[side]=(quality,move,hold,rv,win[1][0].strftime("%H:%M"),n)
    tail=None
    if t>=at(t.date(),9,28):
        anchor=b.get(at(t.date(),9,27))
        if anchor and seq[-1][0]>=at(t.date(),9,28):tail=pct(last,anchor["c"])
    return last,total,best,tail,pm
def report(t,allowed,book,prev,news,ev,stage):
    data={s:m for s,b in book.items() if (m:=metrics(b,t)) and prev.get(s)}
    lines=[f'{t:%m-%d %H:%M:%S} 美东 | {stage} | {C["feed"]}']
    if "QQQ" not in data:return lines+["QQQ数据不足，暂停排名"]
    q=pct(data["QQQ"][0],prev["QQQ"])
    ranks={1:[],-1:[]}
    for s,(p,cash,jumps,tail,pm) in sorted(data.items()):
        gap=pct(p,prev[s])
        rel=gap-q
        valid={k:v for k,v in jumps.items() if v[2]>=.65}
        j=max(valid.values(),default=None)
        info=""
        if j:
            _,move,hold,rv,start,n=j
            info=f" {start}起{n}分{move:+.2f}% 放量{rv:.1f}倍 保留{min(1,hold):.0%}"
        elif jumps:info=" 急动已回吐"
        end="" if t<at(t.date(),9,28) else (" 尾段缺数据" if tail is None else f" 尾段{tail:+.2f}%")
        if s in REF:lines.append(f"参照 {s} {gap:+.2f}%"+info+end)
        if s not in allowed:continue
        value=15*max(-1,min(1,gap/2))+25*max(-1,min(1,rel/1.5))
        if j:value+=(1 if move>0 else -1)*35*min(1,abs(move)/1.2)
        if tail is not None:value+=25*max(-1,min(1,tail/.35))
        if abs(value)<10:continue
        label="延续" if j and tail is not None and move*tail>0 else "反向" if j and tail is not None and move*tail<0 else ""
        remark=f"{s} {value:+.0f}分 昨收比{gap:+.2f}% 对QQQ{rel:+.2f}个百分点"+info+end+label
        remark+=f" 盘前区间{pm._pm_low:.2f}–{pm._pm_high:.2f} 量{pm._pm_vol/10000:.1f}万"
        if s in news:remark+="\n  新闻待核 "+news[s]
        ranks[1 if value>0 else -1].append((abs(value),remark))
    lines.append(f"有效 {len(allowed&data.keys())}/{len(allowed)}")
    for k,title in [(1,"偏强"),(-1,"偏弱")]:
        rows=sorted(ranks[k],reverse=True)
        lines.append(title+" TOP3" if rows else title+" 暂无")
        lines.extend(x for _,x in rows[:3])
    for r in ev:
        if r["symbol"] in allowed:lines.append(f'{r["date"]} {r["symbol"]} {r["event"]}')
    return lines
def emit(lines):
    msg="\n".join(lines)
    print(msg,flush=True)
    with open("signals.log","a",encoding="utf8") as f:f.write(msg+"\n\n")
    hook=C["discord"].strip()
    if hook:
        if not hook.startswith("https://discord.com/api/webhooks/"):raise ValueError("Discord 地址不正确")
        for i in range(0,len(msg),1750):
            try:
                with urlopen(Request(hook,data=json.dumps({"content":msg[i:i+1750],"allowed_mentions":{"parse":[]}}).encode(),headers={"Content-Type":"application/json"}),timeout=5):pass
            except Exception as e:raise RuntimeError("Discord发送失败 "+type(e).__name__) from None
def run(d):
    allowed=eligible(d)
    if not allowed:
        print("休市或没有满足三种到期日的标的");return
    names=allowed|REF
    day=bars(names,at(d,0)-timedelta(days=12),at(d,0)-timedelta(seconds=1),"1Day")
    prev={s:b[max(b)]["c"] for s,b in day.items() if b}
    ev=events(d)
    book={s:{} for s in names}
    cursor=at(d,4)
    finish=at(d,9,30)
    news={}; updated=None; sent=set(); lastminute=None
    while now()<finish+timedelta(seconds=45):
        t=now()
        if t<at(d,4,5):time.sleep(5);continue
        minute=t.replace(second=0,microsecond=0)
        fast=t>=at(d,9,28) and t<finish
        final=t>=finish
        if not fast and (minute==lastminute or t.second<4):time.sleep(.5);continue
        try:
            if not updated or ((t-updated).total_seconds()>300 or (t>=at(d,9,27) and updated<at(d,9,27))) and t<at(d,9,28):
                try:news=headlines(names,t)
                except Exception as e:print("新闻读取失败",type(e).__name__);news={}
                updated=t
            cut=min(minute,finish)
            if lastminute!=minute or (fast and t.second<6):
                fresh=bars(names,cursor,cut-timedelta(microseconds=1))
                for s in names:book[s].update(fresh[s])
                cursor=max(at(d,4),cut-timedelta(minutes=3))
            view={s:b.copy() for s,b in book.items()}
            if fast:
                trades=api(DATA+"/v2/stocks/trades/latest",symbols=",".join(sorted(names)),feed=C["feed"])["trades"]
                for s,x in trades.items():
                    u=dt(x["t"])
                    if minute<=u<finish and (now()-u).total_seconds()<20:
                        view[s][minute]={"c":x["p"],"v":0}
                if now()>=finish:continue
                for s in names:
                    if minute not in view[s]:view[s]={}
            stamp=finish if final else now()
            phase="完整两分钟复核" if final else "尾段实时预览" if fast else "盘前"
            lines=report(stamp,allowed,view,prev,news,ev,phase)
            alarms=[]
            for s,b in book.items():
                m=metrics(b,stamp)
                if not m:continue
                for side,j in m[2].items():
                    key=(s,side,j[4])
                    if j[2]>=.65 and key not in sent:
                        sent.add(key)
                        alarms.append(f"{s} {j[4]}起{j[5]}分{j[1]:+.2f}% 放量{j[3]:.1f}倍 保留{min(j[2],1):.0%}")
            key=(minute,t.second//10)
            push=final or lastminute is None or (fast and key not in sent and (t.second//10 in (2,5))) or (not fast and minute.minute==0) or (t.hour==9 and t.minute in (25,28,29) and lastminute!=minute)
            if push:
                if not fast and not final:
                    lines.extend("新闻待核 "+s+" "+h for s,h in news.items() if s in allowed and not any(h in row for row in lines))
                emit(lines+alarms[:10]);sent.add(key)
            elif alarms:emit([f"{stamp:%H:%M} 盘前急动（含指数参照）"]+alarms)
            lastminute=minute
            if final:return
            time.sleep(2 if fast else 1)
        except Exception as e:
            print("更新失败",str(e),flush=True);time.sleep(4)
def demo():
    d=datetime(2026,12,9).date()
    t=at(d,9,30)
    def series(direction,fade=False):
        result={}
        for i in range(330):
            p=100+direction*(1.2*min(1,max(0,(i-240)/3)) + (.2 if i>=328 else 0))
            if fade and i>250:p=100
            result[at(d,4)+timedelta(minutes=i)]={"c":p,"v":50000 if 241<=i<=243 else 5000}
        return result
    b={"SMH":series(1),"QQQ":series(0),"MU":series(1),"AMD":series(-1),"TEST":series(1,True)}
    assert metrics(b["TEST"],t)[2][1][2]<.65
    assert metrics(b["MU"],t)[3]>0 and metrics(b["AMD"],t)[3]<0
    assert [x.weekday() for x in dates(d)]==[2,4,0]
    b["MU"][t]={"c":1,"v":999999}
    assert metrics(b["MU"],t)[0]>100
    lines=report(t,{"MU","AMD","TEST"},b,{s:102 if s=="SMH" else 100 for s in b},{},events(d),"模拟数据 · 不推送")
    assert any(x.startswith("MU +") for x in lines) and any(x.startswith("AMD -") for x in lines)
    print("\n".join(lines))
if __name__=="__main__":
    if "--demo" in sys.argv:demo();sys.exit()
    if not C["key"] or not C["secret"]:sys.exit("请先填写 config.json 的 Alpaca Paper 密钥")
    if "--check" in sys.argv:
        print("交易日历",api(API+"/calendar",start=now().date(),end=now().date()+timedelta(days=4)))
        print("QQQ 最新成交",api(DATA+"/v2/stocks/trades/latest",symbols="QQQ",feed=C["feed"]))
        print("新闻连接成功",len(headlines({"MU"},now())))
        sys.exit()
    print("等待美东每个交易日盘前，Ctrl+C 退出",flush=True)
    done=None
    while True:
        t=now();d=t.date()
        if d!=done and d.weekday() in (0,2,4) and at(d,4)<=t<at(d,9,30):
            try:run(d);done=d
            except Exception as e:print("启动失败，60秒后重试",str(e),flush=True);time.sleep(60)
        else:time.sleep(10)
