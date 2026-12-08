#!/usr/bin/env python3
"""QQQ/IWM 5/10/15-minute Stock-Pattern adapter. Alerts only; no orders.
Original detector: Benny Thadikaran's Stock-Pattern, GPL-3.0.
See README-QQQ.md and LICENSE-Stock-Pattern.txt.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import sys
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import qqq_stock_pattern_utils as upstream

SYMBOL = "QQQ"  # Legacy default for existing calls/state
SYMBOLS = ("QQQ", "IWM")
NY = ZoneInfo("America/New_York")
STEP = pd.Timedelta(minutes=5)
TIMEFRAMES = (5, 10, 15)
WARN_MINUTES = 8.0
BAR_SETTLE_SECONDS = 15
# Confirmed pivots only. The upstream CLI default is 6/6; 2/2 is
# intentionally configured for intraday. The pivot implementation is unchanged.
PIVOT_LEFT = PIVOT_RIGHT = 2
WINDOWS = (60, 48, 36, 24, 18)
MIN_BARS = 12
STATE_PATH = Path(__file__).resolve().parent / "qqq_intraday_state.json"
LABELS = {"Symmetric": "对称三角", "Ascending": "上升三角", "Descending": "下降三角"}


def clock() -> pd.Timestamp:
    return pd.Timestamp.now(tz=NY)


def api_headers() -> dict[str, str]:
    key = os.getenv("ALPACA_API_KEY", "").strip()
    secret = os.getenv("ALPACA_SECRET_KEY", "").strip()
    if not key or not secret:
        raise RuntimeError("缺少 ALPACA_API_KEY 或 ALPACA_SECRET_KEY")
    return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret,
            "Accept": "application/json", "User-Agent": "QQQ-Stock-Pattern/1.0"}


def get_json(base: str, params: dict) -> object:
    req = Request(base + "?" + urlencode(params), headers=api_headers())
    try:
        with urlopen(req, timeout=25) as resp:
            return json.load(resp)
    except HTTPError as exc:
        raise RuntimeError(f"Alpaca HTTP {exc.code}，检查API权限和行情feed") from None
    except (URLError, TimeoutError):
        raise RuntimeError("Alpaca网络请求失败") from None


def trading_session(now: pd.Timestamp):
    """Alpaca's actual US trading calendar handles holidays and early closes."""
    if now.weekday() >= 5:
        return None
    day = now.strftime("%Y-%m-%d")
    data = get_json("https://paper-api.alpaca.markets/v2/calendar",
                    {"start": day, "end": day})
    if not isinstance(data, list):
        raise RuntimeError("交易日历格式异常")
    if not data:
        return None
    item = data[0]
    if item["date"] != day:
        raise RuntimeError("交易日历日期不匹配")
    start = pd.Timestamp(f"{day} {item['open']}", tz=NY)
    end = pd.Timestamp(f"{day} {item['close']}", tz=NY)
    return start, end


def latest_closed_start(now: pd.Timestamp, start: pd.Timestamp) -> pd.Timestamp:
    elapsed = (now - pd.Timedelta(seconds=BAR_SETTLE_SECONDS) - start) // STEP
    return start + (elapsed - 1) * STEP


def parse_bars(records: list, start: pd.Timestamp, expected: pd.Timestamp, symbol: str = SYMBOL) -> pd.DataFrame:
    """Use complete, real 5m bars only; do not manufacture missing OHLC."""
    if not records:
        raise RuntimeError(f"没有取得{symbol} 5分钟行情")
    raw = pd.DataFrame(records)
    if not {"t", "o", "h", "l", "c", "v"}.issubset(raw.columns):
        raise RuntimeError("行情字段缺失")
    raw.index = pd.DatetimeIndex(pd.to_datetime(raw["t"], utc=True)).tz_convert(NY)
    raw = raw.rename(columns={"o":"Open","h":"High","l":"Low","c":"Close","v":"Volume"})
    df = raw.loc[:, ["Open","High","Low","Close","Volume"]].sort_index()
    df = df[~df.index.duplicated(keep="last")]
    df = df.loc[(df.index >= start) & (df.index <= expected)]
    if df.empty or df.index[-1] != expected:
        raise RuntimeError("最新5分钟K线尚未到达或行情延迟；本次不发预警")
    if not ((df.index - start) % STEP == pd.Timedelta(0)).all():
        raise RuntimeError("行情时间未对齐5分钟")
    df = df.apply(pd.to_numeric, errors="raise")
    if not np.isfinite(df.to_numpy(dtype=float)).all():
        raise RuntimeError("行情有非有限数值")
    if ((df["Low"] <= 0) | (df["High"] < df[["Open","Close","Low"]].max(axis=1))
            | (df["Low"] > df[["Open","Close"]].min(axis=1)) | (df["Volume"] < 0)).any():
        raise RuntimeError("OHLC数据异常")
    # Avoid extrapolating across missing bars. Retain last uninterrupted segment.
    gaps = np.flatnonzero(np.diff(df.index.asi8) != STEP.value)
    if len(gaps):
        df = df.iloc[gaps[-1]+1:]
        print("行情中有缺失K线；仅扫描末尾连续行情")
    return df


def get_bars(start: pd.Timestamp, expected: pd.Timestamp, feed: str, symbol: str = SYMBOL) -> pd.DataFrame:
    params = {
        "symbols": symbol, "timeframe": "5Min", "feed": feed,
        "adjustment": "raw", "start": start.tz_convert("UTC").isoformat(),
        "end": (expected + STEP).tz_convert("UTC").isoformat(), "limit": 10000,
    }
    payload = get_json("https://data.alpaca.markets/v2/stocks/bars", params)
    if not isinstance(payload, dict) or "bars" not in payload:
        raise RuntimeError("Alpaca行情响应异常")
    if payload.get("next_page_token"):
        raise RuntimeError(f"{symbol}单日行情出现意外分页，本次拒绝不完整数据")
    return parse_bars((payload["bars"] or {}).get(symbol, []), start, expected, symbol)


def aggregate(df: pd.DataFrame, minutes: int, session_start: pd.Timestamp) -> pd.DataFrame:
    if minutes == 5:
        return df
    if minutes not in TIMEFRAMES:
        raise ValueError("Unsupported timeframe")
    n=minutes//5
    group=df.resample(f"{minutes}min",origin=session_start,label="left",closed="left")
    out=group.agg({"Open":"first","High":"max","Low":"min","Close":"last","Volume":"sum"})
    out=out.loc[group["Close"].count()==n].dropna()
    step=pd.Timedelta(minutes=minutes)
    gaps=np.flatnonzero(np.diff(out.index.asi8)!=step.value)
    if len(gaps):
        out=out.iloc[gaps[-1]+1:]
    return out


def candidate(result: dict, df: pd.DataFrame, session_end: pd.Timestamp, symbol: str = SYMBOL, minutes: int = 5):
    """Project the ORIGINAL detector's lines to their intersection.
    This is an alert-timing filter, not a new triangle detector.
    """
    step = pd.Timedelta(minutes=minutes)
    if result.get("pattern") != "TRNG" or result.get("alt_name") not in LABELS:
        return None
    if pd.Timestamp(result["end"]) != df.index[-1]:
        return None
    extra = result["extra_points"]
    up = float(extra["upper_end"][1])
    low = float(extra["lower_end"][1])
    mu = float(result["slope_upper"])
    ml = float(result["slope_lower"])
    if not all(math.isfinite(v) for v in (up, low, mu, ml)):
        return None
    if not (up > low and ml > mu):
        return None
    # Slopes are price per bar, coordinates refer to bar START timestamps.
    # "now" is checked against actual wall-clock time later, not stale bar time.
    distance = (up - low) / (ml - mu)
    if not math.isfinite(distance) or not 0 < distance <= 78:
        return None
    apex = df.index[-1] + distance * step
    if not df.index[-1] + step < apex <= session_end:
        return None
    if not low <= float(df["Close"].iloc[-1]) <= up:
        return None
    anchors = {p: pd.Timestamp(result["points"][p][0]).isoformat() for p in "ABCD"}
    return {
        "symbol": symbol, "minutes":minutes, "kind": result["alt_name"], "apex": apex, "up": up, "low": low,
        "mu": mu, "ml": ml, "anchors": anchors, "result": result,
        "bar": df.index[-1], "price": float(df["Close"].iloc[-1]),
    }


def scan(df: pd.DataFrame, session_end: pd.Timestamp, symbol: str = SYMBOL, minutes: int = 5) -> list[dict]:
    """Invoke upstream get_max_min / find_triangles; do not re-fit its lines."""
    if len(df) < MIN_BARS:
        return []
    if not (np.diff(df.index.asi8) == pd.Timedelta(minutes=minutes).value).all():
        raise ValueError("scan requires a contiguous timeframe")
    if len(set(df.index.date)) != 1:
        raise ValueError("scan requires one trading session")
    # Full session plus selected trailing windows so later, separate formations
    # can still be seen. No new recognition rules are introduced.
    lengths = sorted({len(df), *(n for n in WINDOWS if n < len(df))}, reverse=True)
    found, errors, completed = [], [], 0
    for n in lengths:
        sub = df.tail(n)
        try:
            pivots = upstream.get_max_min(sub, barsLeft=PIVOT_LEFT,
                                           barsRight=PIVOT_RIGHT, pivot_type="both")
            result = upstream.find_triangles(symbol, sub, pivots, {}) if len(pivots) >= 5 else None
            item = candidate(result, sub, session_end, symbol, minutes) if result else None
            completed += 1
            if item is not None and not any(same_shape(item, x) for x in found):
                found.append(item)
        except Exception as exc:
            # Some upstream corner cases can fail; never replace them with our own detector.
            errors.append(type(exc).__name__)
            print(f"上游窗口 {n} 根发生异常: {type(exc).__name__}")
    if errors and completed == 0:
        raise RuntimeError("所有原版检测窗口执行失败：" + ",".join(errors))
    return sorted(found, key=lambda x: (x["apex"], x["anchors"]["A"]))


def same_shape(x: dict, y: dict) -> bool:
    # Old records without a symbol belong to QQQ; never deduplicate IWM against them.
    if (x.get("symbol", SYMBOL),x.get("minutes",5)) != (y.get("symbol", SYMBOL),y.get("minutes",5)):
        return False
    matches = sum(x["anchors"].get(k) == y["anchors"].get(k) for k in "ABCD")
    if matches >= 3:
        return True
    return matches >= 2 and abs((pd.Timestamp(x["apex"]) - pd.Timestamp(y["apex"])).total_seconds()) <= 600


def eligible(item: dict, now: pd.Timestamp, end: pd.Timestamp) -> bool:
    remaining = (item["apex"] - now).total_seconds() / 60
    # Refuse delayed alerts even if they once met the condition on a past bar.
    step = pd.Timedelta(minutes=item.get("minutes",5))
    stale = now >= item["bar"] + 2 * step + pd.Timedelta(seconds=BAR_SETTLE_SECONDS)
    return (0 < remaining <= WARN_MINUTES and not stale
            and item["bar"] + step <= now < end)


def load_state(day: str, path: Path = STATE_PATH) -> dict:
    if not path.exists():
        return {"date": day, "sent": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("sent"), list):
        raise RuntimeError("去重状态文件损坏；为防重复通知，本次停止")
    if data.get("date") != day:
        return {"date": day, "sent": []}
    for row in data["sent"]:
        if not isinstance(row, dict) or not {"anchors","apex"}.issubset(row):
            raise RuntimeError("去重记录损坏")
    return data


def save_state(state: dict, path: Path = STATE_PATH) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def record(item: dict, state: dict, path: Path = STATE_PATH):
    state["sent"].append({
        "symbol": item.get("symbol", SYMBOL), "minutes":item.get("minutes",5), "anchors": item["anchors"], "kind": item["kind"], "apex": item["apex"].isoformat(),
        "alert_bar": item["bar"].isoformat(), "sent_at": clock().isoformat(),
    })
    save_state(state, path)


def render_chart(df: pd.DataFrame, item: dict, demo_only: bool = False) -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    end_i = len(df) - 1
    a_i = int(df.index.get_loc(pd.Timestamp(item["anchors"]["A"])))
    b_i = int(df.index.get_loc(pd.Timestamp(item["anchors"]["B"])))
    start_i = max(0, min(a_i,b_i)-3)
    apex_i = end_i + (item["apex"]-item["bar"])/pd.Timedelta(minutes=item.get("minutes",5))
    fig, (ax, vol) = plt.subplots(2, 1, figsize=(10.6,6.0), sharex=True,
        gridspec_kw={"height_ratios":[4,1]})
    fig.subplots_adjust(left=.085,right=.975,bottom=.115,top=.88,hspace=.06)
    bg, panel, fg, blue = "#111827", "#172033", "#e5e7eb", "#60a5fa"
    fig.patch.set_facecolor(bg)
    for axis in (ax, vol):
        axis.set_facecolor(panel)
        axis.tick_params(colors=fg, labelsize=9)
        axis.grid(axis="y", color="#334155", linewidth=.55)
        for spine in axis.spines.values():
            spine.set_color("#334155")

    visible = df.iloc[start_i:]
    for i, (_, row) in enumerate(visible.iterrows(), start_i):
        o,h,l,c,v = (float(row[k]) for k in ["Open","High","Low","Close","Volume"])
        color = "#22c55e" if c>=o else "#f87171"
        ax.vlines(i,l,h,color=color,linewidth=1.3)
        ax.add_patch(Rectangle((i-.28,min(o,c)),.56,max(abs(c-o),.001),color=color))
        vol.bar(i,v,width=.58,color=color,alpha=.85)
    for side, i, y, slope in [("upper",a_i,item["up"],item["mu"]),("lower",b_i,item["low"],item["ml"])]:
        y0=y+slope*(i-end_i)
        y_apex=y+slope*(apex_i-end_i)
        ax.plot([i,end_i],[y0,y],color=blue,linewidth=2.2)
        ax.plot([end_i,apex_i],[y,y_apex],color=blue,linewidth=1.7,linestyle="--")
    ap_y=item["up"]+item["mu"]*(apex_i-end_i)
    ax.scatter([apex_i],[ap_y],color="#fbbf24",s=42,zorder=5)
    ax.axvline(apex_i,color="#fbbf24",alpha=.7,linestyle=":",linewidth=1)
    ax.annotate("Apex "+item["apex"].strftime("%H:%M:%S"),(apex_i,ap_y),
                xytext=(-5,16),textcoords="offset points",ha="right",color="#fbbf24",fontsize=10)
    ax.set_xlim(start_i-1,max(end_i+1,apex_i+1))
    ax.set_title(f"{item.get('symbol', SYMBOL)}  |  {item.get('minutes',5)}m  |  {item['kind']} triangle  |  Stock-Pattern" + ("  |  DEMO" if demo_only else ""),
                 loc="left", color=fg, fontsize=15, fontweight="bold",pad=13)
    ax.set_ylabel("USD",color=fg)
    vol.set_ylabel("Volume",color=fg,fontsize=9)
    tick_step=max(1,math.ceil((end_i-start_i+1)/8))
    ticks=list(range(start_i,end_i+1,tick_step))
    if ticks[-1] != end_i:
        ticks.append(end_i)
    vol.set_xticks(ticks, [df.index[i].strftime("%H:%M") for i in ticks])
    fig.text(.975,.025,"Blue: original trendlines | Dashed: projected | Times ET",ha="right",color="#94a3b8",fontsize=8)
    buf=io.BytesIO()
    fig.savefig(buf,format="png",dpi=125,facecolor=bg)
    plt.close(fig)
    return buf.getvalue()


def send_discord(message: str, png: bytes, symbol: str = SYMBOL):
    """Upload a single Discord message + chart; never log or persist secrets."""
    url = os.getenv("DISCORD_WEBHOOK", "").strip()
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname not in {"discord.com","discordapp.com"}
        or not re.fullmatch(r"/api/(?:v\d+/)?webhooks/\d+/[A-Za-z0-9_.-]+",parts.path)
        or parts.query or parts.fragment or parts.username or parts.password):
        raise RuntimeError("请在Secret DISCORD_WEBHOOK填入完整的Discord webhook地址")
    boundary = "----qqq" + uuid.uuid4().hex
    filename = f"{symbol.lower()}_triangle.png"
    payload = json.dumps({"content":message, "allowed_mentions":{"parse":[]},
                          "attachments":[{"id":0,"filename":filename}]},ensure_ascii=False).encode()
    body = b"".join([
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\nContent-Type: application/json\r\n\r\n".encode(), payload, b"\r\n",
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"{filename}\"\r\nContent-Type: image/png\r\n\r\n".encode(), png,
        f"\r\n--{boundary}--\r\n".encode(),
    ])
    req = Request(url+"?wait=true",data=body,headers={"Content-Type":f"multipart/form-data; boundary={boundary}",
                  "User-Agent":"QQQ-Stock-Pattern/1.0"},method="POST")
    try:
        with urlopen(req,timeout=20) as resp:
            reply=json.load(resp)
            if not isinstance(reply,dict) or not reply.get("id"):
                raise RuntimeError("Discord未确认消息ID")
    except HTTPError as exc:
        raise RuntimeError(f"Discord HTTP {exc.code}（未确认成功）") from None
    except (URLError,TimeoutError):
        raise RuntimeError("Discord网络异常；消息结果可能未知，请查看频道") from None
    print("Discord通知已确认发送")


def message(item: dict, now: pd.Timestamp, feed: str) -> str:
    remain=(item["apex"]-now).total_seconds()/60
    return (
        f"🔔 {item.get('symbol', SYMBOL)} | {item.get('minutes',5)}分钟 | {LABELS[item['kind']]}\n"
        f"算法：Stock-Pattern（Benny Thadikaran）\n"
        f"K线收盘：{(item['bar']+pd.Timedelta(minutes=item.get('minutes',5))).strftime('%H:%M')} ET\n"
        f"理论交点：{item['apex'].strftime('%H:%M:%S')} ET｜剩余 {remain:.1f} 分钟\n"
        f"最近收盘价：{item['price']:.2f}｜上边 {item['up']:.2f}｜下边 {item['low']:.2f}\n"
        f"行情：{feed.upper()}｜收口可能失败，不代表买卖信号"
    )


def synthetic_frame() -> pd.DataFrame:
    """A deterministic mock chart, expressly NOT actual QQQ data."""
    ix=pd.date_range("2026-12-04 09:30",periods=23,freq="5min",tz=NY)
    prices=np.interp(range(23),[0,4,8,12,16,20,22],[505,509.85,498.15,507.45,501.35,505.05,504.1])
    opening=prices.copy()
    opening[1:]=prices[1:]+np.where(np.diff(prices)>=0,-.07,.07)
    return pd.DataFrame({"Open":opening,"High":prices+.15,"Low":prices-.15,"Close":prices,
                         "Volume":np.linspace(500000,150000,23)},index=ix)


def demo(notify: bool):
    for symbol in SYMBOLS:
        df=synthetic_frame()
        if symbol == "IWM":
            # Shift the deterministic mock price level; no real market data.
            df.loc[:, ["Open","High","Low","Close"]] -= 250
        end=df.index[0].normalize()+pd.Timedelta(hours=16)
        items=scan(df,end,symbol)
        if not items:
            raise RuntimeError(f"{symbol}模拟数据未被原版算法识别")
        item=items[0]
        png=render_chart(df,item,demo_only=True)
        filename=f"{symbol.lower()}_demo.png"
        Path(filename).write_bytes(png)
        if notify:
            send_discord(f"🧪 {symbol} 5分钟三角形通知测试｜模拟K线，非真实行情，非交易信号。",png,symbol)
        print(f"{symbol} 模拟检测完成，生成 {filename}")

def run(mode: str):
    # Outside regular hours skip promptly; the calendar additionally handles market holidays/early closes.
    now=clock()
    if now.weekday()>=5 or not (9*60+30 <= now.hour*60+now.minute < 16*60):
        print("美东非正常交易时间，跳过")
        return
    session=trading_session(now)
    if not session:
        print("非交易日，跳过")
        return
    start,end=session
    now=clock()
    if not start <= now < end:
        print("非交易时段或提前收盘，跳过")
        return
    expected=latest_closed_start(now,start)
    if expected<start:
        print("尚无第一根已收盘5分钟K线")
        return
    feed=os.getenv("ALPACA_FEED","iex").strip().lower() or "iex"
    if feed not in {"iex","sip"}:
        raise RuntimeError("ALPACA_FEED只能是iex或sip；不允许15分钟延迟行情")
    state=load_state(now.strftime("%Y-%m-%d"))
    failures=[]
    for symbol in SYMBOLS:
        try:
            # Compute freshness independently so a slow QQQ request cannot make IWM stale.
            now=clock()
            if not start <= now < end:
                break
            expected=latest_closed_start(now,start)
            base_df=get_bars(start,expected,feed,symbol)
            for minutes in TIMEFRAMES:
                df=aggregate(base_df,minutes,start)
                if df.empty:
                    continue
                items=scan(df,end,symbol,minutes)
                step=pd.Timedelta(minutes=minutes)
                print(f"{symbol} {minutes}m 已确认 {len(df)} 根；原版候选={len(items)}；最新收盘={(df.index[-1]+step).strftime('%H:%M')} ET")
                for item in items:
                    if any(same_shape(item, old) for old in state["sent"]):
                        print(f"{symbol} 同一几何形态已通知，跳过")
                        continue
                    if not eligible(item,clock(),end):
                        print(f"{symbol} 不在有效预警窗口或数据过期，跳过")
                        continue
                    png=render_chart(df,item)
                    current=clock()
                    if not eligible(item,current,end):
                        print(f"{symbol} 绘图完成后已过窗口，丢弃")
                        continue
                    msg=message(item,current,feed)
                    if mode=="dry-run":
                        print(msg)
                        Path(f"{symbol.lower()}_dry_run.png" if minutes==5 else f"{symbol.lower()}_{minutes}m_dry_run.png").write_bytes(png)
                    else:
                        send_discord(msg,png,symbol)
                        record(item,state)
        except Exception as exc:
            failures.append(symbol)
            detail=str(exc) if isinstance(exc, RuntimeError) else "详见输入与依赖配置"
            print(f"{symbol} 扫描失败：{type(exc).__name__}: {detail}",file=sys.stderr)
    if failures:
        raise RuntimeError("部分标的扫描失败：" + ",".join(failures))
    print("QQQ/IWM 本次扫描结束")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--mode",choices=["scan","dry-run","demo","test-notification"],default="scan")
    args=parser.parse_args()
    try:
        if args.mode in {"demo","test-notification"}:
            demo(args.mode=="test-notification")
        else:
            run(args.mode)
    except Exception as exc:
        # Only display safe error messages; never emit a traceback containing a URL/credential.
        print(f"执行失败：{type(exc).__name__}: {str(exc) if isinstance(exc, RuntimeError) else '详见输入与依赖配置'}",file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
