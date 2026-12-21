"""Research only. Compare stock movement probabilities, without pricing any options."""
import os
import sys
from pathlib import Path
import numpy as np
import pandas as pd

# Reuse only the repository's read-only price feed, exchange calendar and symbol list.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "doji500"))
from market import bars, sessions, universe, valid

OUT = Path("move_results")
WARM = 26
COUNT = 504
HORIZON = 15
GROUPS = ["universe", "atr50", "expansion", "compression", "breakout",
          "atr50_expansion", "atr50_compression", "atr50_breakout"]


def prices(dates, names):
    matrix = {k: np.full((len(dates),len(names)), np.nan) for k in "ohlcvq"}
    key = {d[0]:i for i,d in enumerate(dates)}
    col = {s:i for i,s in enumerate(names)}
    for left in range(0,len(names),160):
        for sym,b in bars(names[left:left+160], "1Day", dates[0][1].replace(hour=0,minute=0), dates[-1][2]):
            d = b["t"][:10]
            if d not in key or not valid(b) or not (b.get("vw") or 0) > 0:
                continue
            row, j = key[d], col[sym]
            for k in "ohlcv":
                matrix[k][row,j]=b[k]
            matrix["q"][row,j]=b["v"]*b["vw"]
        if left%800==0:
            print("Daily bars", min(left+160,len(names)), "/",len(names))
    totals = np.isfinite(matrix["c"]).sum(axis=1)
    print("Valid symbols min/median/latest",min(totals),np.median(totals),totals[-1])
    if totals[-1]<.90*len(names) or min(totals)<max(1000,.80*np.median(totals)):
        raise ValueError("Not enough daily data")
    return matrix


def indicators(p):
    h,l,c,v = (p[k] for k in "hlcv")
    prev=np.roll(c,1,axis=0)
    prev[0,:]=np.nan
    tr=np.maximum(h,prev)-np.minimum(l,prev)
    def roll(a,n,lag=0,method="mean"):
        x=pd.DataFrame(a).rolling(n,min_periods=n)
        return getattr(x,method)().shift(lag).to_numpy()
    # High ATR is a rank by 14-session simple mean true range / closing price.
    at=roll(tr,14)/c
    expansion=roll(tr,5)/roll(tr,20,5)
    volume=v/roll(v,20,1)
    br=((c>roll(h,20,1,"max")) | (c<roll(l,20,1,"min")))&(volume>=2)
    return dict(amt=roll(p["q"],20), atr=at, ratio=expansion, volume=volume, br=br)


def pick(i,f):
    ids=np.argsort(-f["amt"][i],kind="stable")[:500]
    if len(ids)!=500 or not np.isfinite(f["amt"][i,ids]).all():
        raise ValueError("Not enough securities with a trailing 20-day rank")
    a=f["atr"][i,ids]
    if not np.isfinite(a).all():
        raise ValueError("Missing true ranges")
    rank=np.argsort(np.argsort(-a,kind="stable"),kind="stable")+1
    return ids,rank


def outcomes(i,ids,p):
    nxt=np.arange(i+1,i+16)
    entry=p["o"][i+1,ids]
    u=p["h"][np.ix_(nxt,ids)]/entry-1
    d=1-p["l"][np.ix_(nxt,ids)]/entry
    peak=np.maximum(u,d)
    complete=np.isfinite(peak).all(axis=0)
    touched=peak>=.08-1e-12
    first=np.where(touched.any(axis=0),1+touched.argmax(axis=0),0)
    a=np.max(peak[:7],axis=0)
    b=np.max(peak,axis=0)
    r7=p["c"][i+7,ids]/entry-1
    r15=p["c"][i+15,ids]/entry-1
    return complete,first,a,b,r7,r15


def screen(p,days,names):
    f=indicators(p)
    syms=np.array(names)
    samples=[]
    for i in list(range(WARM,WARM+COUNT))+[len(days)-1]:
        ids,rank=pick(i,f)
        a=rank<=50
        ratio=f["ratio"][i,ids]
        e=ratio>=1.5
        s=ratio<=.65
        b=f["br"][i,ids]
        mask=(np.ones(500,dtype=bool),a,e,s,b,a&e,a&s,a&b)
        if i==len(days)-1:
            snap=pd.DataFrame(dict(day=days[i],symbol=syms[ids],dollar_rank=np.arange(1,501),atr_rank=rank,
                    atr_pct=f["atr"][i,ids]*100,range_ratio=ratio,volume_ratio=f["volume"][i,ids],
                    expansion=e,compression=s,breakout=b))
            snap.sort_values("atr_rank").to_csv(OUT/"latest.csv",index=False,float_format="%.5f")
            continue
        good,first,hi7,hi15,ret7,ret15=outcomes(i,ids,p)
        flags=sum((2**j)*m.astype(int) for j,m in enumerate(mask))
        block=pd.DataFrame(dict(day=days[i],symbol=syms[ids],amt_rank=np.arange(1,501),atr_rank=rank,flags=flags,
                  valid=good.astype(int),first8=np.where(good,first,-1),peak7=hi7*100,peak15=hi15*100,
                  close7=ret7*100,close15=ret15*100))
        block.loc[~good,["peak7","peak15","close7","close15"]]=np.nan
        samples.append(block)
    return pd.concat(samples,ignore_index=True)


def run():
    OUT.mkdir(exist_ok=True)
    dates=sessions(WARM+COUNT+HORIZON)
    days=[d[0] for d in dates]
    names=universe()
    results=screen(prices(dates,names),days,names)
    results.to_csv(OUT/"observations.csv.gz",index=False,float_format="%.8f",compression="gzip")
    assert len(results)==COUNT*500
    pd.DataFrame(dict(day=days[WARM:-15],entry=days[WARM+1:-14],end7=days[WARM+7:-8],
                      end15=days[WARM+15:])).to_csv(OUT/"dates.csv",index=False)
    print("Entry / exit sessions",days[WARM+1],days[-1],"missing",int((results.valid==0).sum()))
    def pct(x):
        return round(100*x.mean(),3)
    report=[]
    for label,block in [("earlier",results.iloc[:252*500]),("latest",results.iloc[252*500:]),("both",results)]:
        for j,name in enumerate(GROUPS):
            group=block[(block["flags"]&(1<<j))>0]
            q=group[group.valid==1]
            if q.empty:
                continue
            report.append(dict(period=label,group=name,n=len(q),missing=len(group)-len(q),
                hit7=pct(q.first8.between(1,7)),hit15=pct(q.first8>0),
                first7to15=pct(q.first8.between(7,15)),end7=pct(q.close7.abs()>=8-1e-10),
                end15=pct(q.close15.abs()>=8-1e-10),hit10in15=pct(q.peak15>=10-1e-10)))
    frame=pd.DataFrame(report)
    frame.to_csv(OUT/"rates.csv",index=False)
    print(frame.to_string(index=False))
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"],"a",encoding="utf8") as file:
            print("### 未来 7 至 15 个交易日的股价波动",file=file)
            print(f"信号日 {days[WARM]} 至 {days[-16]}。前 500 名每日按 20 日均成交额滚动重排。"
                  "使用当前在市名单，存在幸存者偏差。以次日开盘为基准，向任一方向触及 8% 记一次。"
                  "样本按股票和信号日计，窗口重叠。数据来自拆股调整的 SIP 日线。仅统计股价，无期权盈亏和通知。",file=file)
            print("\n|规则|样本|7 日触及|15 日触及|第 15 日收盘仍达到|\n|---|---:|---:|---:|---:|",file=file)
            for item in report:
                if item["period"]=="both":
                    print(f'|{item["group"]}|{item["n"]}|{item["hit7"]:.2f}%|{item["hit15"]:.2f}%|{item["end15"]:.2f}%|',file=file)
    if results.valid.mean()<.95:
        raise ValueError("Less than 95% with usable future prices")


if __name__=="__main__":
    run()
