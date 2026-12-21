"""Screen closed sessions, preview, and deliver new double-dojis once per symbol/date."""
import json
import os
from pathlib import Path
import sys
from market import OUT, prepare
from discord_alert import invoke

STATE = Path(".doji_delivery")


def messages(snapshot, sent):
    title = (f"**日线双十字星 · {snapshot['day']}（美东）**\n"
             f"近{snapshot['window']}日平均成交额前500 · {'含ETF' if snapshot['etf'] else '不含ETF'} · 首次连2日\n"
             "次日观察两天最高、最低价，日线实体占振幅均不超过10%")
    body = title
    symbols = []
    for r in snapshot["hits"]:
        sym = r["symbol"]
        if r["three"] or sym in sent:
            continue
        line = (f"\n**{sym}**  #{r['rank']}  {r['avg_dollars']/1e8:.2f} 亿美元"
                f"  ↑ {r['high']:.4f}  ↓ {r['low']:.4f}")
        if len((body+line).encode("utf-16-le")) > 3700:
            yield body, symbols
            body, symbols = title, []
        body += line
        symbols.append(sym)
    if symbols:
        yield body, symbols


def deliver(snapshot, directory=STATE, post=invoke):
    directory.mkdir(exist_ok=True)
    ledger = directory / (snapshot["day"]+".json")
    sent = set(json.loads(ledger.read_text()) if ledger.exists() else [])
    count = 0
    for body, symbols in messages(snapshot, sent):
        post(body)
        sent.update(symbols)
        temp = ledger.with_suffix(".tmp")
        temp.write_text(json.dumps(sorted(sent)))
        temp.replace(ledger)
        count += len(symbols)
    print("Confirmed new symbols:", count)
    return count


def main(mode):
    snapshot = OUT / "latest.json"
    if mode in ("scheduled", "preview", "notify"):
        snapshot.unlink(missing_ok=True)
        prepare(live=mode == "scheduled")
        if not snapshot.exists():
            return
        rec = json.loads(snapshot.read_text())
        (OUT / "preview.txt").write_text("\n\n".join(msg for msg, _ in messages(rec, [])), encoding="utf-8")
        if os.getenv("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
                print("day="+rec["day"], file=fh)
    elif mode == "send":
        deliver(json.loads(snapshot.read_text()))
    else:
        sys.exit("Unknown mode")


if __name__ == "__main__":
    main(sys.argv[1])
