"""Daily top 50 by simple 14-session true range divided by close."""
import json
import os
import sys
from market import OUT, daily, rank, sessions, universe, writecsv
from discord_alert import invoke


def compute(data, days):
    result = []
    for place, (s, _) in enumerate(rank(data, days[-20:]), 1):
        prices = [data[d][s] for d in days[-15:]]
        tr = [max(b['h'], a['c'])-min(b['l'], a['c']) for a,b in zip(prices, prices[1:])]
        if len(tr) != 14:
            raise ValueError('Expected 14 true ranges')
        result.append(dict(symbol=s, dollar_rank=place, atr_pct=100*sum(tr)/14/prices[-1]['c']))
    result.sort(key=lambda x: (-x['atr_pct'], x['dollar_rank']))
    for i,r in enumerate(result,1):
        r['atr_rank']=i
    return result


def format_alert(day, rows):
    if len(rows)!=50 or len({r['symbol'] for r in rows})!=50:
        raise ValueError('Incomplete ranking')
    lines=[f"**美股相对波幅前 50 ｜ {day} 美东收盘**",
           "20 日均成交额前 500 · 排除 ETF · 14 日平均真实波幅 ÷ 收盘价",
           "历史统计（504 个信号日，行情截至 2026-12-21）",
           "从次日开盘起，盘中上涨或下跌触及 8% 的比例",
           "**7 个交易日内 90.69% ｜ 15 个交易日内 98.12%**",
           "前 50 组整体历史频率，样本有重叠。个股概率各异，不代表期权胜率。","\x60\x60\x60"]
    lines += [f"{r['atr_rank']:02}  {r['symbol']:<8} {r['atr_pct']:6.2f}%" for r in rows]
    return '\n'.join(lines+['\x60\x60\x60'])


def main(mode):
    if mode=='send':
        snapshot=json.loads((OUT/'atr.json').read_text())
        ledger=OUT.parent/'.atr_delivery'
        ledger.mkdir(exist_ok=True)
        receipt=ledger/(snapshot['day']+'.ok')
        if receipt.exists():
            print('Already delivered for this session')
            return
        invoke(format_alert(snapshot['day'],snapshot['rows']))
        receipt.write_text('confirmed')
        print('Discord confirmed ATR top 50',snapshot['day'])
        return
    dates=sessions(20,live=mode=='scheduled')
    if not dates:
        return
    days=[x[0] for x in dates]
    rows=compute(daily(universe(),dates),days)
    day=days[-1]
    msg=format_alert(day,rows[:50])
    writecsv('atr500.csv',rows,list(rows[0]))
    (OUT/'preview.txt').write_text(msg,encoding='utf-8')
    (OUT/'atr.json').write_text(json.dumps(dict(day=day,rows=rows[:50])))
    with open(os.environ['GITHUB_OUTPUT'],'a') as f:
        print('day='+day,file=f)


if __name__=='__main__':
    main(sys.argv[1])
