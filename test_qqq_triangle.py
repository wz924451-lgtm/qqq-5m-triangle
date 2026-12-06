import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

import qqq_triangle as app


class ScannerTest(unittest.TestCase):
    def setUp(self):
        self.df=app.synthetic_frame()
        self.start=self.df.index[0]
        self.end=self.start.normalize()+pd.Timedelta(hours=16)
        self.now=self.df.index[-1]+app.STEP+pd.Timedelta(seconds=16)

    def test_actual_upstream_detects_fixture(self):
        items=app.scan(self.df,self.end)
        self.assertEqual(len(items),1)
        item=items[0]
        self.assertEqual(item["kind"],"Symmetric")
        self.assertAlmostEqual(item["mu"],-.3,places=8)
        self.assertAlmostEqual(item["ml"],.4,places=8)
        self.assertTrue(app.eligible(item,self.now,self.end))
        self.assertFalse(app.eligible(item,item["apex"],self.end))
        self.assertFalse(app.eligible(item,item["apex"]-pd.Timedelta(minutes=9),self.end))
        self.assertTrue(app.render_chart(self.df,item).startswith(b"\x89PNG\r\n\x1a\n"))

    def test_actual_upstream_ascending_descending(self):
        variants={
            "Ascending":[505,509.85,498.15,509.85,504.15,509.85,508.8],
            "Descending":[505,509.85,498.15,505.05,498.15,500.25,499.1],
        }
        for kind,values in variants.items():
            with self.subTest(kind=kind):
                c=np.interp(range(23),[0,4,8,12,16,20,22],values)
                df=pd.DataFrame({"Open":c,"High":c+.15,"Low":c-.15,"Close":c,"Volume":1000},index=self.df.index)
                items=app.scan(df,self.end)
                self.assertEqual(len(items),1)
                self.assertEqual(items[0]["kind"],kind)
                self.assertTrue(app.eligible(items[0],self.now,self.end))

    def test_no_false_alert_for_straight_prices(self):
        df=self.df.copy()
        df["Open"]=df["Close"]=500.0
        df["High"]=500.1
        df["Low"]=499.9
        self.assertEqual(app.scan(df,self.end),[])

    def raw_records(self,df):
        return [dict(t=t.isoformat(),o=r.Open,h=r.High,l=r.Low,c=r.Close,v=r.Volume)
                for t,r in df.iterrows()]

    def test_partial_future_bar_ignored(self):
        extra=dict(t=(self.df.index[-1]+app.STEP).isoformat(),o=500,h=501,l=499,c=500,v=10)
        out=app.parse_bars(self.raw_records(self.df)+[extra],self.start,self.df.index[-1])
        self.assertEqual(len(out),len(self.df))
        self.assertEqual(out.index[-1],self.df.index[-1])

    def test_stale_bars_rejected(self):
        with self.assertRaisesRegex(RuntimeError,"延迟"):
            app.parse_bars(self.raw_records(self.df.iloc[:-1]),self.start,self.df.index[-1])

    def test_missing_bar_breaks_segment(self):
        df=self.df.drop(self.df.index[7])
        out=app.parse_bars(self.raw_records(df),self.start,self.df.index[-1])
        self.assertEqual(out.index[0],self.df.index[8])

    def test_latest_closed_bar(self):
        self.assertEqual(app.latest_closed_start(self.start+pd.Timedelta(minutes=5,seconds=14),self.start),self.start-app.STEP)
        self.assertEqual(app.latest_closed_start(self.start+pd.Timedelta(minutes=5,seconds=15),self.start),self.start)

    def test_state_exact_and_new_session(self):
        item=app.scan(self.df,self.end)[0]
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"state.json"
            state=app.load_state("2026-12-04",path)
            self.assertEqual(state["sent"],[])
            app.record(item,state,path)
            loaded=app.load_state("2026-12-04",path)
            self.assertTrue(app.same_shape(item,loaded["sent"][0]))
            self.assertEqual(app.load_state("2026-12-07",path)["sent"],[])

    def test_holiday_calendar(self):
        with patch.object(app,"get_json",return_value=[]):
            self.assertIsNone(app.trading_session(self.start))
        with patch.object(app,"get_json",return_value=[{"date":"2026-12-04","open":"09:30","close":"13:00"}]):
            start,end=app.trading_session(self.start)
            self.assertEqual(start,self.start)
            self.assertEqual(end.hour,13)

    def test_scan_only_confirmed_contiguous_day(self):
        with self.assertRaises(ValueError):
            app.scan(self.df.drop(self.df.index[8]),self.end)
        df=self.df.copy()
        df.index=df.index-pd.Timedelta(hours=10)
        with self.assertRaises(ValueError):
            app.scan(df,self.end)


if __name__=="__main__":
    unittest.main()
