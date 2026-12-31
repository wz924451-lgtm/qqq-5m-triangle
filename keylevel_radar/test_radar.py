import unittest
from datetime import datetime
import pandas as pd
from radar import ET,aggregate,pin,detect,event,pin_preview,msg,render,selected_event,prioritized_events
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
 def test_first_pin(self):
  ix=pd.date_range('2026-12-31 09:33',periods=1,freq='3min',tz=ET)
  f=pd.DataFrame([(100.5,100.6,99.5,100.6,1)],columns=['open','high','low','close','volume'],index=ix)
  e=pin_preview('MU',{'MU':(f,1.,[(100.2,'盘前低')])})
  self.assertIsNotNone(e);self.assertEqual(e['stage'],'pin');self.assertEqual(e['stop'],99.5)
  self.assertIn('非入场确认',msg(e));self.assertGreater(len(render(e,f)),1000)
  self.assertIsNone(event('MU',{'MU':(f,1.,[(100.2,'盘前低')])}))
  self.assertIsNone(pin_preview('MU',{'MU':(f,1.,[(100.2,'首5分低')])}))
 def test_selected_gate(self):
  ix=pd.date_range('2026-12-31 10:00',periods=4,freq='3min',tz=ET)
  f=pd.DataFrame(dict(close=[100,101,102,103]),index=ix)
  items={s:(f,1.,[]) for s in ('QQQ','SPY')}
  e=dict(stage='confirmed',direction=1,relative=.6,price=100.,stop=99.,target1=102.,target1_source='关键位',kind='关键位针形+2次回踩确认')
  self.assertTrue(selected_event(e,items))
  for bad in (dict(stage='pin'),dict(relative=.1),dict(target1=101.9),dict(kind='关键位针形+1次回踩确认'),dict(target1_source='1R基准')):
   self.assertFalse(selected_event(dict(e,**bad),items))
  self.assertFalse(selected_event(e,{'QQQ':items['QQQ']}))
  from unittest.mock import patch
  with patch('radar.pin_preview',return_value=dict(stage='pin')),patch('radar.event',return_value=e):
   self.assertEqual([x['stage'] for x in prioritized_events('MU',items,{'MU'})],['pin','confirmed'])
   self.assertEqual(prioritized_events('AMD',items,{'MU'})[0]['tier'],'selected')
   self.assertEqual(prioritized_events('AMD',{}, {'MU'}),[])
if __name__=='__main__':unittest.main()
