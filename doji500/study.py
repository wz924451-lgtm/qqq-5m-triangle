"""Backtest a year of signals. Daily screen at t; execution uses t+1 minute bars only."""
import json
import statistics
from collections import defaultdict
from datetime import datetime, timedelta

from market import OUT, NY, bars, prepare, valid, writecsv

COST = 0.0005
FIELDS = "day symbol rank length fresh trade_day high low status side time entry exit gross_pct net_pct last_open_net_pct".split()


def replay(hit, length, next_day, candles):
    d, start, end = next_day
    high, low = (hit["high"], hit["low"]) if length == 2 else (hit["high3"], hit["low3"])
    row = dict(day=hit["day"], symbol=hit["symbol"], rank=hit["rank"], length=length,
               fresh=not hit["three"] if length == 2 else "", trade_day=d, high=high, low=low)
    last = int((end-start).total_seconds()/60)-1
    if 0 not in candles or last not in candles or len(candles) < 0.90*(last+1):
        return dict(row, status="insufficient_minutes")
    for j in sorted(candles):
        price = candles[j]["c"]
        side = 1 if price > high else -1 if price < low else 0
        if not side:
            continue
        if j == last:
            return dict(row, status="too_late")
        if j+1 not in candles:
            return dict(row, status="missing_entry")
        entry = candles[j+1]["o"]
        exit_price = candles[last]["c"]
        gross = side * (exit_price / entry - 1)
        return dict(row, status="trade", side="long" if side > 0 else "short",
                    time=(start+timedelta(minutes=j+1)).strftime("%H:%M"), entry=entry, exit=exit_price,
                    gross_pct=round(gross*100, 8), net_pct=round((gross-COST)*100, 8),
                    last_open_net_pct=round((side*(candles[last]["o"]/entry-1)-COST)*100, 8))
    return dict(row, status="no_breakout")


def backtest(calendar, signals):
    byday = defaultdict(list)
    for hit in signals:
        byday[hit["day"]].append(hit)
    rows = []
    for i, (day, _, _) in enumerate(calendar[:-1]):
        if not byday[day]:
            continue
        trade_day, start, end = calendar[i+1]
        symbols = sorted({s["symbol"] for s in byday[day]})
        candles = defaultdict(dict)
        for offset in range(0, len(symbols), 20):
            for sym, b in bars(symbols[offset:offset+20], "1Min", start, end-timedelta(seconds=1)):
                t = datetime.fromisoformat(b["t"].replace("Z", "+00:00")).astimezone(NY)
                if start <= t < end and valid(b):
                    index = int((t-start).total_seconds()//60)
                    candles[sym][index] = b
        for hit in byday[day]:
            for length in ([2, 3] if hit["three"] else [2]):
                rows.append(replay(hit, length, calendar[i+1], candles[hit["symbol"]]))
        if i % 20 == 0:
            writecsv("trades.csv", rows, FIELDS)
            print("Minutes through", trade_day, "rows", len(rows), flush=True)
    if len(rows) != len(signals) + sum(h["three"] for h in signals):
        raise RuntimeError("Not all events were accounted for")
    return rows


def metrics(group, rows, key="net_pct"):
    trades = [r for r in rows if r["status"] == "trade"]
    values = [r[key] for r in trades]
    wins = sum(v > 0 for v in values)
    return dict(group=group, events=len(rows), trades=len(values), wins=wins,
                days=len(set(r["trade_day"] for r in trades)),
                no_trade=sum(r["status"] in ["no_breakout", "too_late"] for r in rows),
                missing=sum(r["status"] in ["missing_entry", "insufficient_minutes"] for r in rows),
                win_pct=round(100*wins/len(values), 3) if values else None,
                mean_net_pct=round(statistics.mean(values), 5) if values else None,
                median_net_pct=round(statistics.median(values), 5) if values else None,
                worst_pct=min(values, default=None), best_pct=max(values, default=None))


def run():
    dates, signals = prepare(history=True)
    rows = backtest(dates, signals)
    writecsv("trades.csv", rows, FIELDS)
    summary = []
    for n in (2, 3):
        current = [r for r in rows if r["length"] == n]
        summary.append(metrics(str(n)+"d", current))
        if n == 2:
            summary.append(metrics("2d_first_alert", [r for r in current if r["fresh"]]))
        for side in ("long", "short"):
            summary.append(metrics(str(n)+"d_"+side, [r for r in current if r.get("side")==side]))
        summary.append(metrics(str(n)+"d_last_minute_open", current, "last_open_net_pct"))
    writecsv("summary.csv", summary, list(summary[0]))
    for line in summary:
        print("RESULT", json.dumps(line))
    if not signals or summary[0]["missing"] > 0.10 * len(signals):
        raise RuntimeError("Insufficient data. Inspect coverage before using these results.")


if __name__ == "__main__":
    run()
