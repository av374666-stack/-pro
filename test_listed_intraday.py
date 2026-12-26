"""Synthetic test fixtures, never real market samples."""
import datetime as dt
import unittest
from unittest.mock import patch, MagicMock
from scripts import listed_intraday as i
from scripts import intraday_quotes as mis
from scripts.listed_universe import TZ
from test_listed_autopilot import fixture

class Intraday(unittest.TestCase):
    def setUp(self):
        self.day=dt.date(2026,12,28)
        prev=dt.date(2026,12,24)
        prices={str(n):101. for n in range(1000,1040)}
        self.snap,self.ref,_=fixture(prev,dt.date(2026,12,23),prices,{k:100. for k in prices})
        self.now=dt.datetime.combine(self.day,dt.time(9,5),TZ)
        self.ref["retrieved_at"]=self.now.isoformat()
        self.wl=i.watch(self.snap,self.ref,self.now,minimum=30)
    def quotes(self,now,price,offset=1):
        return {"as_of":now.isoformat(),"rows":[{"code":k,"market":"tse","source":mis.SOURCE,
                "status":"fresh_trade","price":price,"quote_time":(now-dt.timedelta(seconds=offset)).isoformat()}
                for k in self.wl["rows"]]}
    def step(self,state,at,price,**kw):
        return i.advance(state,self.snap,self.ref,self.quotes(at,price,**kw),at,minimum=30)
    def test_forward_plan_changes_and_proxy_costs(self):
        s,ok=self.step(i.empty(),self.now,102);self.assertTrue(ok)
        a=s["sessions"][-1]["frames"][-1]; self.assertEqual(len(a["plan"]["picks"]),5)
        self.assertEqual(self.step(s,self.now,102),(s,False))
        btime=self.now+dt.timedelta(minutes=15)
        s,ok=self.step(s,btime,103);self.assertTrue(ok)
        ctime=btime+dt.timedelta(minutes=15)
        s,ok=self.step(s,ctime,99);self.assertTrue(ok)
        out=i.report(s,ctime); self.assertEqual(out["completed_proxy_trials"],1)
        self.assertLess(out["last_proxy_pnl"],0)
        self.assertEqual(out["last_observation"]["plan"]["state"],"observe_risk_or_no_candidate")
        self.assertFalse(out["real_orders"]);self.assertFalse(out["execution_verified"])
    def test_stale_duplicate_partial_and_unknown(self):
        self.assertEqual(self.step(i.empty(),self.now,102,offset=61),(i.empty(),False))
        q=self.quotes(self.now,102)
        q["rows"].append(q["rows"][0])
        q["rows"].append(dict(q["rows"][1],code="9999",market="otc"))
        s,ok=i.advance(i.empty(),self.snap,self.ref,q,self.now,minimum=30)
        self.assertTrue(ok)
        self.assertEqual(i.report(s,self.now)["last_observation"]["plan"]["state"],"observe_incomplete")
        self.assertNotIn("9999",str(s))
        self.assertEqual(i.advance(s,self.snap,self.ref,q,self.now+dt.timedelta(seconds=1),minimum=30),(s,False))
    def test_session_bounds_and_no_backfill(self):
        for now in [self.now.replace(hour=8),self.now.replace(hour=14),self.now-dt.timedelta(days=2)]:
            self.assertEqual(self.step(i.empty(),now,102),(i.empty(),False))
        self.assertEqual(self.step(i.empty(),self.now,102,offset=-1),(i.empty(),False))
    def test_quote_transport_rejects_unexpected_destination_and_size(self):
        q=MagicMock()
        q.__enter__.return_value=q
        q.geturl.return_value="https://example.invalid/stock/api/getStockInfo.jsp"
        with patch("urllib.request.urlopen",return_value=q):
            with self.assertRaises(ValueError): mis.fetch_quotes(["tse_2330.tw"])
        q.geturl.return_value=mis.SOURCE
        q.read.return_value=b"0"*2_000_001
        with patch("urllib.request.urlopen",return_value=q):
            with self.assertRaises(ValueError): mis.fetch_quotes(["tse_2330.tw"])
    def test_replay_detects_tampering(self):
        s,_=self.step(i.empty(),self.now,102)
        s["sessions"][0]["frames"][0]["plan"]["picks"]=[]
        with self.assertRaises(ValueError):
            i.report(s,self.now)
    def test_not_current_daily_snapshot_or_changed_identity(self):
        self.snap["status"]["TWSE"]["cached"]=True
        self.assertEqual(self.step(i.empty(),self.now,102),(i.empty(),False))

if __name__=="__main__":
    unittest.main()
