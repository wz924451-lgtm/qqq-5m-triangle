"""Read-only US market data. No brokerage endpoints or order access."""
import csv
import io
import json
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
OUT = Path("doji_output")
LIMIT = 500
RANK_DAYS = 20
INCLUDE_ETF = False
MIN_COVERAGE = 0.90
ROOT = "https://www.nasdaqtrader.com/dynamic/SymDir/"
BASE = "https://data.alpaca.markets/v2/stocks/bars"
last_call = 0.0


def sessions(count, live=False):
    import pandas_market_calendars as mcal
    now = datetime.now(NY)
    calendar = mcal.get_calendar("NYSE").schedule(
        start_date=now.date() - timedelta(days=count * 2 + 40), end_date=now.date())
    seq = []
    for stamp, row in calendar.iterrows():
        start, end = [row[col].to_pydatetime().astimezone(NY) for col in ("market_open", "market_close")]
        if end <= now - timedelta(minutes=25):
            seq.append((stamp.date().isoformat(), start, end))
    if len(seq) < count:
        raise RuntimeError("Insufficient NYSE trading calendar")
    if live and seq[-1][0] != now.date().isoformat():
        print("No newly completed US session. Skip live delivery.")
        return []
    return seq[-count:]


def fetch(url, alpaca=False):
    global last_call
    headers = {"User-Agent": "Mozilla/5.0 (compatible; MarketStudy/1.0)"}
    if alpaca:
        headers.update({"APCA-API-KEY-ID": os.environ["ALPACA_API_KEY"],
                        "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET_KEY"]})
    for attempt in range(5):
        if alpaca:
            time.sleep(max(0, last_call + 0.36 - time.monotonic()))
            last_call = time.monotonic()
        try:
            with urlopen(Request(url, headers=headers), timeout=50) as response:
                return response.read().decode("utf-8-sig")
        except HTTPError as exc:
            code = exc.code
            if code not in [408, 429, 500, 502, 503, 504]:
                raise RuntimeError(f"Market data HTTP {code} ({'SIP' if alpaca else 'directory'})") from None
        except (OSError, UnicodeError):
            code = 0
        if attempt < 4:
            time.sleep(18 if code == 429 else 2 ** (attempt + 1))
    raise RuntimeError(f"Market data unavailable after retries (HTTP {code})")


def eligible(row, key):
    ticker = row.get(key, "").strip().upper()
    if row.get("Test Issue") != "N" or not re.fullmatch(r"[A-Z]{1,6}(?:\.[A-Z])?", ticker):
        return False
    if row.get("ETF") == "Y":
        return INCLUDE_ETF
    name = row.get("Security Name", "").lower()
    # Retain operating-company ADRs and ordinary share classes; drop non-common securities.
    if re.search(r"\b(?:warrants?|rights?|units?|debentures?|notes?|preferred|preference|etns?|etfs?|funds?)\b|exchange.traded|depositary shares? representing .*preferred", name):
        return False
    if re.search(r"\b(?:acquisition|blank check)\b", name) and not re.search(r"common stock|ordinary share", name):
        return False
    return bool(name)


def universe():
    symbols = set()
    for fname, key in (("nasdaqlisted.txt", "Symbol"), ("otherlisted.txt", "ACT Symbol")):
        rows = csv.DictReader(io.StringIO(fetch(ROOT + fname)), delimiter="|")
        if not {key, "Security Name", "ETF", "Test Issue"}.issubset(rows.fieldnames or []):
            raise RuntimeError("Unexpected listing format: " + fname)
        block = {r[key].strip().upper() for r in rows if eligible(r, key)}
        if len(block) < 1000:
            raise RuntimeError("Incomplete listing: " + fname)
        symbols |= block
    if not {"AAPL", "NVDA", "MSFT", "JPM", "XOM"}.issubset(symbols):
        raise RuntimeError("Missing large issuers in directory")
    return sorted(symbols)


def bars(symbols, timeframe, start, end):
    params = dict(symbols=",".join(symbols), timeframe=timeframe, start=start.isoformat(),
                  end=end.isoformat(), adjustment="split", feed="sip", limit=10000, sort="asc")
    seen = set()
    while True:
        response = json.loads(fetch(BASE + "?" + urlencode(params), True))
        if "bars" not in response:
            raise RuntimeError("Bad bars response")
        for symbol, items in (response["bars"] or {}).items():
            if symbol in symbols:
                for item in items:
                    yield symbol, item
        token = response.get("next_page_token")
        if not token:
            return
        if token in seen:
            raise RuntimeError("Repeated data page")
        seen.add(token)
        params["page_token"] = token


def valid(b):
    return (all(math.isfinite(b[k]) and b[k] > 0 for k in "ohlcv") and
            b["l"] <= min(b["o"], b["c"]) <= max(b["o"], b["c"]) <= b["h"])


def ratio(b):
    return abs(b["c"] - b["o"]) / (b["h"] - b["l"]) if b and b["h"] > b["l"] else math.inf


def is_doji(b):
    return ratio(b) <= 0.10 + 1e-12


def daily(univ, dates):
    keys = {d[0] for d in dates}
    data = {key: {} for key in keys}
    begin = dates[0][1].replace(hour=0, minute=0)
    finish = dates[-1][2]
    for idx in range(0, len(univ), 160):
        batch = univ[idx:idx+160]
        for sym, item in bars(batch, "1Day", begin, finish):
            day = item["t"][:10]  # US local midnight always has the same UTC date
            if day in keys and valid(item) and (item.get("vw") or 0) > 0:
                data[day][sym] = {k: item[k] for k in ("o", "h", "l", "c", "v", "vw")}
        if idx % 800 == 0:
            print(f"Daily SIP {min(idx + 160, len(univ))}/{len(univ)}", flush=True)
    terminal = data[dates[-1][0]]
    coverage = len(terminal) / len(univ)
    print(f"Daily SIP coverage {len(terminal)}/{len(univ)} ({coverage:.2%})")
    if coverage < MIN_COVERAGE:
        raise RuntimeError("Incomplete closing data; no notification.")
    return data


def rank(data, days, limit=LIMIT):
    # Each day contributes only information that was known at its close.
    common = set.intersection(*(set(data[d]) for d in days))
    scores = [(s, sum(data[d][s]["v"] * data[d][s]["vw"] for d in days) / len(days)) for s in common]
    scores.sort(key=lambda r: (-r[1], r[0]))
    if len(scores) < limit:
        raise RuntimeError("Short ranking for " + days[-1])
    return scores[:limit]


def screen(data, daykeys, i, limit=LIMIT, window=RANK_DAYS):
    if i < max(window - 1, 2):
        raise ValueError("Ranking needs a complete lookback and three sessions")
    d, prev, older = daykeys[i], daykeys[i-1], daykeys[i-2]
    top = rank(data, daykeys[i-window+1:i+1], limit)
    hits = []
    for place, (s, avg) in enumerate(top, 1):
        a, b = data[prev].get(s), data[d][s]
        if not is_doji(a) or not is_doji(b):
            continue
        third = data[older].get(s)
        three = is_doji(third)
        hit = dict(day=d, symbol=s, rank=place, avg_dollars=round(avg, 2),
                   first=prev, body1=round(ratio(a), 8), body2=round(ratio(b), 8),
                   high=max(a["h"], b["h"]), low=min(a["l"], b["l"]),
                   close=b["c"], three=three,
                   high3=max(a["h"], b["h"], third["h"]) if three else "",
                   low3=min(a["l"], b["l"], third["l"]) if three else "")
        hits.append(hit)
    return top, hits


def writecsv(name, rows, fields):
    OUT.mkdir(exist_ok=True)
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


HIT_FIELDS = "day symbol rank avg_dollars first body1 body2 high low close three high3 low3".split()


def prepare(history=False, live=False):
    OUT.mkdir(exist_ok=True)
    past = 252 if history else 0
    dates = sessions(past + max(RANK_DAYS, 3), live)
    if not dates:
        return
    names = universe()
    days = [t[0] for t in dates]
    print(f"SIP, {days[0]} to {days[-1]}, {len(names)} instruments, rank={RANK_DAYS} days, ETF={INCLUDE_ETF}", flush=True)
    data = daily(names, dates)
    events = []
    first = len(days)-1-past
    for idx in range(first, len(days)):
        if len(data[days[idx]]) < max(1000, 0.85 * len(data[days[idx-1]])):
            raise RuntimeError("Partial market session " + days[idx])
        top, hits = screen(data, days, idx)
        if idx < len(days)-1:
            events.extend(hits)
    ranking = [dict(day=days[-1], rank=j, symbol=s, avg_dollars=round(v, 2))
               for j, (s, v) in enumerate(top, 1)]
    writecsv("top500.csv", ranking, ["day", "rank", "symbol", "avg_dollars"])
    writecsv("signals.csv", hits, HIT_FIELDS)
    print(f"LATEST {days[-1]} top={len(top)} double={len(hits)} fresh={sum(not x['three'] for x in hits)}")
    for row in hits:
        print("HIT", row["symbol"], row["rank"], row["high"], row["low"], "3+" if row["three"] else "2")
    (OUT / "latest.json").write_text(json.dumps(dict(day=days[-1], hits=hits, window=RANK_DAYS, etf=INCLUDE_ETF)))
    if history:
        print(f"HISTORY {days[first]} to {days[-2]} double={len(events)} triple={sum(x['three'] for x in events)}")
        writecsv("historical_signals.csv", events, HIT_FIELDS)
        return dates, events
