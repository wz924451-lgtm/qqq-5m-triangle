"""Add price location to the existing two-day alert sample without changing execution."""
import csv
import math
import os
from datetime import date, timedelta
from pathlib import Path

from market import NY, daily, is_doji, writecsv
from study import metrics

EXTRA = "prior_first prior_last hi20 lo20 high1 low1 close1 high2 low2 close2 position zone".split()
LABEL = {"all":"全部", "extreme":"合计高低位", "high":"高位", "low":"低位",
         "middle":"其余", "both":"上下都破", "unverified":"缺失或未通过校验"}
SIDE = {"long":"向上做多", "short":"向下做空", "all":"双向"}


def read(path):
    with open(path, encoding="utf-8-sig", newline="") as inp:
        return list(csv.DictReader(inp))


def locate(row, days, data, i):
    """i is the second doji. Neither doji is in the 20-session reference range."""
    if i < 21 or row["day"] != days[i]:
        raise ValueError("Calendar mismatch")
    ref = days[i-21:i-1]
    fields = dict.fromkeys(EXTRA, "")
    fields.update(prior_first=ref[0], prior_last=ref[-1], position="unverified", zone="unverified")
    series = [data[d].get(row["symbol"]) for d in ref + days[i-1:i+1]]
    if any(b is None for b in series):
        return dict(row, **fields)
    a, b = series[-2:]
    high, low = max(a["h"], b["h"]), min(a["l"], b["l"])
    if not (is_doji(a) and is_doji(b) and not is_doji(series[-3])
            and math.isclose(high, float(row["high"]), rel_tol=1e-6)
            and math.isclose(low, float(row["low"]), rel_tol=1e-6)):
        return dict(row, **fields)
    hi, lo = max(k["h"] for k in series[:-2]), min(k["l"] for k in series[:-2])
    if hi <= lo:
        return dict(row, **fields)
    pos = {(True, True):"both", (True, False):"high", (False, True):"low",
           (False, False):"middle"}[high > hi, low < lo]
    zone = ("high" if min(a["c"], b["c"]) >= lo + 0.8*(hi-lo) else
            "low" if max(a["c"], b["c"]) <= lo + 0.2*(hi-lo) else "middle")
    fields.update(hi20=hi, lo20=lo, high1=a["h"], low1=a["l"], close1=a["c"],
                  high2=b["h"], low2=b["l"], close2=b["c"], position=pos, zone=zone)
    return dict(row, **fields)


def summarize(rows):
    results = []
    for rule in ("position", "zone"):
        for group in LABEL:
            subset = [r for r in rows if group == "all" or group == r[rule]
                      or (group == "extreme" and r[rule] in ("high", "low"))]
            if not subset:
                continue
            for side in SIDE:
                entries = [r for r in subset if side == "all" or r["side"] == side]
                if not entries:
                    continue
                line = metrics(group, entries)
                line.update(rule=rule, side=side,
                            last_open_avg_pct=metrics(group, entries, "last_open_net_pct")["mean_net_pct"])
                results.append(line)
    return results


def run():
    import pandas_market_calendars as mcal
    rows = [r for r in read("previous/trades.csv") if r["length"] == "2" and r["fresh"] == "True"]
    current = Path("recent/signals.csv")
    latest = [r for r in read(current) if r["three"] == "False"] if current.is_file() else []
    if not rows or len({(r["symbol"], r["day"]) for r in rows}) != len(rows):
        raise ValueError("Missing or duplicate alerts")
    for r in rows:
        if r["status"] == "trade":
            for k in ("net_pct", "last_open_net_pct"):
                r[k] = float(r[k])
                if not math.isfinite(r[k]):
                    raise ValueError("Bad return")
    days = sorted(set(r["day"] for r in rows + latest))
    sched = mcal.get_calendar("NYSE").schedule(
        start_date=date.fromisoformat(days[0])-timedelta(days=55), end_date=days[-1])
    dates = [(t.date().isoformat(), s.market_open.to_pydatetime().astimezone(NY),
              s.market_close.to_pydatetime().astimezone(NY)) for t, s in sched.iterrows()]
    keys = [v[0] for v in dates]
    data = daily(sorted(set(r["symbol"] for r in rows + latest)), dates)
    index = {d:i for i, d in enumerate(keys)}
    for sample, name in [(rows, "positions.csv"), (latest, "recent_positions.csv")]:
        for i, r in enumerate(sample):
            sample[i] = locate(r, keys, data, index[r["day"]])
        if sample:
            writecsv(name, sample, list(sample[0]))
            print(name, len(sample), "unverified", sum(r["position"] == "unverified" for r in sample))
    results = summarize(rows)
    writecsv("level_summary.csv", results, list(results[0]))
    print("Signals", min(r["day"] for r in rows), max(r["day"] for r in rows))
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            print("## 双十字星与价格位置", file=out)
            print(f'信号日 {min(r["day"] for r in rows)} 至 {max(r["day"] for r in rows)}。'
                  '仅统计刚满两天的信号。沿用原回测的次日首个突破方向和每笔 0.05% 往返成本。'
                  '参照区间为形态前 20 个交易日。创新高、创新低按两根的极值，'
                  '双收盘按两天均位于区间顶部或底部 20%（含区间外）。'
                  '原样本使用当前上市名单，有幸存者偏差。这里不发送通知。', file=out)
            print("\n|口径|位置|方向|笔数|盈利|胜率|笔均净收益|中位数|末分钟开盘退出均值|"
                  "\n|---|---|---|---:|---:|---:|---:|---:|---:|", file=out)
            for m in results:
                if not m["trades"]:
                    continue
                rule = "新高低" if m["rule"] == "position" else "双收盘"
                print(f'|{rule}|{LABEL[m["group"]]}|{SIDE[m["side"]]}|{m["trades"]}|'
                      f'{m["wins"]}|{m["win_pct"]:.2f}%|{m["mean_net_pct"]:+.3f}%|'
                      f'{m["median_net_pct"]:+.3f}%|{m["last_open_avg_pct"]:+.3f}%|', file=out)
            for m in results:
                if m["rule"] == "position" and m["side"] == "all":
                    print(f'\n{LABEL[m["group"]]}共 {m["events"]} 次，未成交 {m["no_trade"]} 次，'
                          f'分钟数据不足 {m["missing"]} 次。', file=out)
    if sum(r["position"] == "unverified" for r in rows) > 0.05*len(rows):
        raise ValueError("Too many unverified events. Review position coverage.")


if __name__ == "__main__":
    run()
