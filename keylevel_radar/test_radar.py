import unittest
from datetime import datetime,timedelta
from concurrent.futures import Future
from unittest.mock import patch
import io
from contextlib import redirect_stdout
import pandas as pd
from radar import scan_closed_bar,ET,aggregate,pin,detect,event,pin_preview,msg,render,selected_event,prioritized_events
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
 def bars(self, rows):
  ix=pd.date_range('2026-12-31 10:00',periods=len(rows),freq='3min',tz=ET)
  return pd.DataFrame([(*r,1) for r in rows],columns=['open','high','low','close','volume'],index=ix)
 def test_pin_plus_two(self):
  f=self.bars([(101.2,101.5,100.6,100.7),(100.5,100.6,99.5,100.6),(100.6,101.1,100.55,100.95),(100.95,101.5,100.9,101.4)])
  keys=[(100.2,'30m')]
  self.assertIsNone(detect(f.iloc[:-1],keys,1.))
  h=detect(f,keys,1.)
  self.assertEqual((h[0],h[2],h[3]),(1,99.5,'尖针+第二根方向确认'))
  f.iloc[-1,f.columns.get_loc('open')]=101.39
  self.assertIsNone(detect(f,keys,1.)) # tiny-body confirmation is not follow-through
 def test_pin_failure(self):
  f=self.bars([(101.2,101.5,100.6,100.7),(100.5,100.6,99.5,100.6),(100.6,100.7,99.0,99.2)])
  h=detect(f,[(100.2,'30m')],1.)
  self.assertEqual((h[0],h[2],h[3]),(-1,100.7,'针形失效后反向跟随'))
  f.iloc[-1,f.columns.get_loc('close')]=99.6
  self.assertIsNone(detect(f,[(100.2,'30m')],1.)) # wick only, no closing invalidation
 def test_overlapping_pin_not_alerted(self):
  f=self.bars([(100.6,101.,99.3,100.7),(100.5,100.6,99.5,100.6)])
  self.assertIsNone(pin_preview('MU',{'MU':(f,1.,[(100.2,'30m')])}))
 def test_triangle_follow_and_retest(self):
  from radar import classic_triangle
  from unittest.mock import patch
  f=self.bars([(100,101,99,100)]*12+[(100.0,101.6,100.,101.5),(101.5,102.2,101.3,102.)])
  def breakout(x,a):return (1,101.,99.,'triangle') if len(x)==13 else None
  with patch('radar.triangle',side_effect=breakout):
   self.assertIsNone(classic_triangle(f.iloc[:-1],[(101.,'30m')],1.))
   self.assertEqual(classic_triangle(f,[(101.,'30m')],1.)[3],'三角突破后第二根跟随')
   f.iloc[-1,f.columns.get_loc('low')]=100.95
   self.assertEqual(classic_triangle(f,[(101.,'30m')],1.)[3],'三角突破后回踩确认')
   f.iloc[-1,f.columns.get_loc('close')]=100.6
   self.assertIsNone(classic_triangle(f,[(101.,'30m')],1.))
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
 def retry_scenario(self,ready_after,delayed="QQQ",split_stages=False):
  cutoff=datetime(2026,12,31,9,33,tzinfo=ET)
  clock=[cutoff+timedelta(seconds=18)]
  ix=pd.date_range('2026-12-30 09:30',periods=120,freq='min',tz=ET).append(pd.date_range('2026-12-31 09:30',periods=3,freq='min',tz=ET))
  bars=pd.DataFrame(dict(open=100.,high=101.,low=99.,close=100.,volume=1),index=ix)
  calls=[];emitted=[];secondary=Future()
  class Pool:
   def submit(self,func,s,*args):
    age=(clock[0]-cutoff).total_seconds();calls.append((s,age))
    if s=='AMD':return secondary  # Slow background requests never gate the core.
    f=Future();f.set_result(bars if s!=delayed or age>=ready_after else bars.iloc[:-1]);return f
  def advance(t):clock[0]+=timedelta(seconds=t)
  def candidates(s,items,focus):
   if s!='QQQ' or s not in items:return []
   if split_stages:
    events=[dict(direction=1,stage='pin')]
    if 'SPY' in items:events.append(dict(direction=1,stage='confirmed'))
    return events
   return [dict(direction=1,stage='pin')] if 'SPY' in items else []
  capture=io.StringIO()
  with patch('radar.now',side_effect=lambda:clock[0]),patch('radar.time.sleep',side_effect=advance),patch('radar.prioritized_events',side_effect=candidates),redirect_stdout(capture):
   items=scan_closed_bar(['QQQ','SPY','AMD'],{'QQQ','SPY'},{s:[] for s in ('QQQ','SPY','AMD')},cutoff,Pool(),Pool(),lambda s,e,f:emitted.append((s,e['stage'],(clock[0]-cutoff).total_seconds())))
  self.assertTrue(secondary.cancelled())
  return calls,emitted,items,capture.getvalue()
 def test_late_core_bar_retried_once(self):
  calls,emitted,items,log=self.retry_scenario(42)
  self.assertEqual(emitted,[('QQQ','pin',42)])
  self.assertEqual([age for s,age in calls if s=='QQQ'],[18,26,34,42])
  self.assertIn('first complete QQQ +42.0s',log)
  self.assertIn('first complete SPY +18.0s',log)
  self.assertIn('QQQ',items)
 def test_late_context_distinct_stages_no_duplicate(self):
  calls,emitted,items,log=self.retry_scenario(42,delayed='SPY',split_stages=True)
  self.assertEqual(emitted,[('QQQ','pin',18),('QQQ','confirmed',42)])
  self.assertEqual([age for s,age in calls if s=='QQQ'],[18])
 def test_expired_core_bar_no_alert(self):
  calls,emitted,items,log=self.retry_scenario(111)
  self.assertEqual(emitted,[])
  self.assertNotIn('QQQ',items)
  self.assertTrue(all(age<=110 for s,age in calls))
  self.assertIn('missing priority: QQQ',log)
if __name__=='__main__':unittest.main()
