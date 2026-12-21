"""Replay the 252 signal sessions before the saved sample, with no overlapping outcomes."""
import os
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from levels import locate, read, summarize
from market import NY, bars, screen, universe, valid, writecsv
from study import FIELDS, replay

N = 252


def earlier_calendar(baseline):
    import pandas_market_calendars as mcal
    # The first signal session of the later study may only be an exit day here.
    end = date.fromisoformat(min(row["day"] for row in baseline))
    schedule = mcal.get_calendar("NYSE").schedule(
        start_date=end-timedelta(days=2*N), end_date=end).tail(N+22)
    dates = [(t.date().isoformat(), s.market_open.to_pydatetime().astimezone(NY),
              s.market_close.to_pydatetime().astimezone(NY)) for t, s in schedule.iterrows()]
    if len(dates) != N+22 or dates[-1][0] != end.isoformat() or dates[-1][0] >= min(r["trade_day"] for r in baseline):
        raise ValueError("Invalid historical window")
    return dates


def history(names, dates):
    # Newly listed stocks need not exist in this older period. Check coverage relative
    # to the same year's cross section, leaving the live scanner's cutoff untouched.
    data = {x[0]: {} for x in dates}
    start = dates[0][1].replace(hour=0, minute=0)
    for i in range(0, len(names), 160):
        for sym, b in bars(names[i:i+160], "1Day", start, dates[-1][2]):
            day = b["t"][:10]
            if day in data and valid(b) and (b.get("vw") or 0) > 0:
                data[day][sym] = {k:b[k] for k in ("o", "h", "l", "c", "v", "vw")}
        if i % 800 == 0:
            print("Historical SIP", min(len(names), i+160), "of", len(names))
    counts = [len(xs) for xs in data.values()]
    print("Daily cross-section min, median, max", min(counts), statistics.median(counts), max(counts))
    if min(counts) < max(1000, .85*statistics.median(counts)):
        raise ValueError("Incomplete historical cross section")
    return data


def audit(calendar, signals):
    # Same request batches, SIP filter and execution function as study.backtest.
    # Retain a reason for each exclusion and a full-session robustness subset.
    by_day = defaultdict(list)
    for hit in signals:
        by_day[hit["day"]].append(hit)
    rows, checks = [], []
    for i, (day, _, _) in enumerate(calendar[:-1]):
        if not by_day[day]:
            continue
        nxt, start, end = calendar[i+1]
        expected = int((end-start).total_seconds() // 60)
        names = sorted({h["symbol"] for h in by_day[day]})
        candles = defaultdict(dict)
        for j in range(0, len(names), 20):
            for sym, b in bars(names[j:j+20], "1Min", start, end-timedelta(seconds=1)):
                ts = datetime.fromisoformat(b["t"].replace("Z", "+00:00")).astimezone(NY)
                if start <= ts < end and valid(b):
                    candles[sym][int((ts-start).total_seconds()//60)] = b
        for hit in by_day[day]:
            sym = hit["symbol"]
            tape = candles[sym]
            row = replay(hit, 2, calendar[i+1], tape)
            rows.append(row)
            reason = ("no_bars" if not tape else
                      "no_open_or_close" if 0 not in tape and expected-1 not in tape else
                      "no_open" if 0 not in tape else
                      "no_close" if expected-1 not in tape else
                      "below_90pct" if len(tape) < .90*expected else
                      "missing_entry" if row["status"] == "missing_entry" else "ok")
            checks.append(dict(day=day, symbol=sym, trade_day=nxt, status=row["status"],
                               expected=expected, observed=len(tape), has_first=0 in tape,
                               has_last=expected-1 in tape, reason=reason))
        if i % 40 == 0:
            print("Audited through", nxt, len(rows))
    return rows, checks


def run():
    dates = earlier_calendar(read("previous/trades.csv"))
    keys = [d[0] for d in dates]
    print("Earlier signals", keys[21], keys[-2], "last exit", keys[-1])
    data = history(universe(), dates)
    signals = []
    tags = {}
    for i in range(21, len(keys)-1):
        _, pairs = screen(data, keys, i)
        for hit in pairs:
            if hit["three"]:
                continue
            signals.append(hit)
            tags[(hit["day"], hit["symbol"])] = locate(hit, keys, data, i)
    del data
    print("Earlier fresh pairs", len(signals))
    rows, checks = audit(dates, signals)
    reasons = Counter(c["reason"] for c in checks)
    print("Coverage audit", dict(reasons))
    writecsv("earlier_coverage.csv", checks, list(checks[0]))
    if not rows or len(rows) != len(tags):
        raise ValueError("Mismatch in validation events")
    writecsv("trades.csv", rows, FIELDS)
    tagged = []
    for r in rows:
        trade = {key:r.get(key, "") for key in FIELDS}
        tagged.append({**tags[r["day"],r["symbol"]], **trade})
    writecsv("earlier_positions.csv", tagged, list(tagged[0]))
    results = summarize(tagged)
    writecsv("earlier_summary.csv", results, list(results[0]))
    full = [r for r, c in zip(tagged, checks) if c["observed"] == c["expected"]]
    complete = summarize(full)
    if not complete:
        raise ValueError("No complete minute sessions")
    writecsv("earlier_complete_summary.csv", complete, list(complete[0]))
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            print("\n## 前 252 个交易日的独立时间段\n", file=f)
            print(f"信号日 {keys[21]} 到 {keys[-2]}，最后平仓日 {keys[-1]}。"
                  "沿用同一套日线与分钟突破规则。样本来自当前的上市证券名单，较早年份的退市偏差可能更大。", file=f)
            print("\n|双收盘位置|次日首破方向|笔数|胜率|平均净收益|中位数|"
                  "\n|---|---|---:|---:|---:|---:|",file=f)
            for row in results:
                if row["rule"] != "zone" or row["group"] not in ("low","high","all") or not row["trades"]:
                    continue
                label = {"low":"底部20%","high":"顶部20%","all":"不限制"}[row["group"]]
                side = {"long":"向上","short":"向下","all":"双向"}[row["side"]]
                print(f'|{label}|{side}|{row["trades"]}|{row["win_pct"]:.2f}%|'
                      f'{row["mean_net_pct"]:+.3f}%|{row["median_net_pct"]:+.3f}%|', file=f)
    total = next(m for m in results if m["group"]=="all" and m["side"]=="all")
    print("Coverage", total)
    if total["missing"] != len(checks)-reasons["ok"]:
        raise ValueError("Unexplained exclusion in the minute audit")
    if total["missing"] > 0.15*len(rows):
        note = (f'注意，较早区间 {total["missing"]}/{len(rows)} 条记录分钟数据不合格，超过 15% 警戒线。'
                '结果只适用于可回放样本，不能据此确认交易优势。请同时检查逐笔缺失原因及全分钟子样本。')
        print("::warning::" + note)
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
                print("\n> **" + note + "**", file=f)
                print("\n分钟核查", dict(reasons), file=f)
                for m in complete:
                    if m["rule"]=="zone" and m["group"]=="low" and m["side"]=="short" and m["trades"]:
                        print(f'\n全部分钟齐备时，双收盘低位向下突破 {m["trades"]} 笔，'
                              f'胜率 {m["win_pct"]:.2f}%，平均净收益 {m["mean_net_pct"]:+.3f}%。', file=f)


if __name__ == "__main__":
    run()
