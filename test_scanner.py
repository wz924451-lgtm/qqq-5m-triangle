import unittest
from unittest.mock import patch
import scanner as s
class Tests(unittest.TestCase):
    def test_dates(self):
        d=s.datetime(2026,12,9).date()
        def fake(url,**kw):
            if url.endswith("calendar"):
                return [{"date":str(d+s.timedelta(days=i))} for i in (0,2,5)]
            day=kw["expiration_date"]
            return {"option_contracts":[{"underlying_symbol":sym,"expiration_date":str(day)} for sym in (["MU","AMD"] if day.weekday()!=0 else ["MU"])]}
        with patch.object(s,'api',fake):self.assertEqual(s.eligible(d),{"MU"})
    def test_closed(self):
        with patch.object(s,"api",return_value=[]):self.assertEqual(s.eligible(s.now().date()),set())
    def test_final(self):
        t=s.at(s.now().date(),9,30)
        self.assertIsNone(s.metrics({t-s.timedelta(minutes=2):{"c":100,"v":100000}},t))
    def test_demo(self):s.demo()
if __name__=="__main__":unittest.main()
