import unittest
from datetime import datetime
import pandas as pd
from radar import ET,aggregate,pin,detect,event
from sr_engine import levels_for
class Tests(unittest.TestCase):
 def test_sr(self):
  self.assertIn(100.5,levels_for([100,101,140],2))
 def test_complete(self):
  ix=pd.date_range('2026-12-31 09:30',periods=8,freq='min',tz=ET)
  f=pd.DataFrame(dict(open=100.,high=101.,low=99.,close=100.,volume=1),index=ix)
  a=aggregate(f,3);self.assertEqual(len(a),2)
  self.assertEqual(a.index[-1].strftime('%H:%M'),'09:36')
  self.assertEqual(len(aggregate(f.drop(ix[1]),3)),1)
 def test_pin_retest(self):
  ix=pd.date_range('2026-12-31 10:00',periods=7,freq='3min',tz=ET)
  f=pd.DataFrame([
   (100.6,100.8,100.5,100.7,1),(100.5,100.6,99.5,100.6,1),
   (100.65,101.,100.5,100.85,1),(100.5,100.6,100.05,100.3,1),
   (100.3,100.8,100.3,100.5,1),(100.5,100.7,100.4,100.6,1),(100.6,101.2,100.6,101.1,1)
  ],columns=['open','high','low','close','volume'],index=ix)
  h=detect(f,[(100.2,'30m')],1.)
  self.assertIsNotNone(h);self.assertEqual(h[0],1)
  f.loc[ix[3],'low']=99.4
  self.assertIsNone(detect(f,[(100.2,'30m')],1.))
if __name__=='__main__':unittest.main()
