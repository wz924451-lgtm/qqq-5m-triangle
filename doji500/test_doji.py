"""Deterministic offline tests, including a mock receipt (no network calls)."""
from datetime import datetime, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from discord_alert import target
from market import NY, eligible, is_doji, screen
from notify import messages, deliver
from study import replay, metrics


def bar(price=100, change=0.10, vol=100, width=1):
    return dict(o=price, h=price+width, l=price-width, c=price+change, v=vol, vw=price)


class ScanTest(unittest.TestCase):
    def test_boundary(self):
        self.assertTrue(is_doji(bar(change=-.20)))
        self.assertFalse(is_doji(bar(change=.201)))
        self.assertFalse(is_doji(bar(change=0, width=0)))
        self.assertFalse(is_doji(None))

    def test_types(self):
        row = {"Symbol":"EX", "Test Issue":"N", "ETF":"N", "Security Name":"Example Corp Common Stock"}
        self.assertTrue(eligible(row, "Symbol"))
        for edit in [{"ETF":"Y"}, {"Test Issue":"Y"}, {"Security Name":"Company Warrants"}]:
            self.assertFalse(eligible({**row, **edit}, "Symbol"))

    def test_rank_and_no_future(self):
        days = ["a","b","c","d"]
        data = {d:{"A":bar(vol=200), "B":bar(vol=100)} for d in days}
        data["a"]["A"]=bar(change=-.8)
        data["b"]["A"]=bar(104, vol=200)
        data["d"]["B"]=bar(vol=999999)
        top, hits = screen(data,days,2,limit=1,window=3)
        self.assertEqual(top[0][0],"A")
        self.assertEqual((hits[0]["high"],hits[0]["low"],hits[0]["three"]),(105,99,False))
        top2, hits2 = screen(data,days,3,limit=1,window=3)
        self.assertEqual(top2[0][0],"B")
        self.assertTrue(hits2[0]["three"])
        del data["b"]["A"]
        self.assertEqual(screen(data,days,2,limit=1,window=3)[0][0][0],"B")

    def test_trigger_and_gap(self):
        op=datetime(2026,1,21,9,30,tzinfo=NY)
        session=("2026-01-21",op,op+timedelta(minutes=10))
        hit=dict(symbol="EX",day="2026-01-20",rank=1,high=101,low=99,three=False)
        bars={i:bar(change=0) for i in range(10)}
        bars[0]=bar(change=1, width=1.5)
        self.assertEqual(replay(hit,2,session,bars)["status"],"no_breakout")
        bars[9]=bar(95)
        self.assertEqual(replay(hit,2,session,bars)["status"],"too_late")
        bars[1]=bar(98)
        bars[2]=bar(96)
        bars[3]=bar(105)
        t=replay(hit,2,session,bars)
        self.assertEqual((t["entry"], t["side"], t["time"]),(96,"short","09:32"))
        self.assertAlmostEqual(t["net_pct"],(96-95.1)/96*100-.05)
        del bars[2]
        self.assertEqual(replay(hit,2,session,bars)["status"],"missing_entry")
        self.assertIsNone(metrics("empty", [])["win_pct"])

    def test_destination_guard(self):
        with patch.dict(os.environ, {"DOJI_DISCORD_WEBHOOK":"https://invalid.example/a"}, clear=True):
            self.assertRaises(RuntimeError, target)

    def test_send_once(self):
        hits=[dict(symbol="A"+str(i),rank=i,avg_dollars=123456,high=1,low=.98,three=(i==0)) for i in range(80)]
        snap=dict(day="2026-01-12",hits=hits,window=20,etf=False)
        parts=list(messages(snap, []))
        self.assertGreater(len(parts),1)
        self.assertNotIn("**A0**",parts[0][0])
        self.assertTrue(all(len(m.encode("utf-16-le"))<=3700 for m,_ in parts))
        with TemporaryDirectory() as root:
            folder = Path(root)
            def fail(m):
                raise RuntimeError("unconfirmed")
            self.assertRaises(RuntimeError,deliver,snap,folder,fail)
            self.assertFalse(list(folder.iterdir()))
            out=[]
            self.assertEqual(deliver(snap,folder,out.append),79)
            self.assertEqual(deliver(snap,folder,out.append),0)
            self.assertEqual(len(out),len(parts))


if __name__=="__main__":
    unittest.main()
