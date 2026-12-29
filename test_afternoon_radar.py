import unittest
from dataclasses import replace
from datetime import timedelta
from afternoon_radar import *

class RadarTests(unittest.TestCase):
    def test_pool(self):
        self.assertEqual(len(SYMBOLS),30)
        self.assertEqual(len(set(SYMBOLS)),30)
        self.assertNotIn("SPX",SYMBOLS)
        self.assertTrue({"QQQ","SPY","IWM","MU","AMD","META"}<=set(SYMBOLS))

    def test_watch_pin_and_prefix_invariance(self):
        bs=demo_bars()
        ev=scan("QQQ",bs,[2.5]*20)
        self.assertEqual([e.kind for e in ev],["WATCH","A+"])
        self.assertEqual([e.wave for e in ev],[1,1])
        self.assertEqual([e.index for e in ev],[78,79])
        for e in ev:
            self.assertIn(e,scan("QQQ",bs[:e.index+1],[2.5]*20))
            self.assertNotIn(e,scan("QQQ",bs[:e.index],[2.5]*20))
            self.assertLessEqual(e.spread_pct,.55)
            self.assertLessEqual(e.ratio,.55)
        self.assertEqual(scan("QQQ",bs,[100]*20,cfg=replace(CFG,am_filter="hard")),[])
        self.assertEqual(len(scan("QQQ",bs,[100]*20)),2) # label only by default

    def test_lower_pin(self):
        bs=demo_bars()
        b=bs[79]
        bs[79]=Bar(b.t,100.02,100.04,99.85,100.03,1000)
        self.assertEqual([e.kind for e in scan("QQQ",bs,[2.5]*20)],["WATCH","A"])

    def test_clock_and_incomplete(self):
        bs=demo_bars(); s=bs[0].t; end=s+timedelta(hours=6,minutes=30)
        self.assertEqual(latest_closed_start(s+timedelta(minutes=3,seconds=18),s,end),s)
        self.assertEqual(latest_closed_start(s+timedelta(minutes=3,seconds=15),s,end),s-STEP)
        self.assertEqual(scan("QQQ",bs[10:],[2.5]*20),[])
        self.assertEqual(scan("QQQ",bs[:70],[2.5]*20),[])

    def test_chart(self):
        bs=demo_bars();e=scan("QQQ",bs,[2.5]*20)[0]
        self.assertEqual(render(e,bs,True)[:8],b"\x89PNG\r\n\x1a\n")

if __name__=="__main__":unittest.main()
