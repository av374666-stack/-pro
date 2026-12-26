"""Synthetic prospective trials; no real performance claim."""
import datetime as dt
import unittest
from scripts import listed_autopilot as a
from scripts.listed_universe import SOURCE,TZ,valid_isin

def isin(code):
    prefix="TW"+code.zfill(9)
    return next(prefix+str(i) for i in range(10) if valid_isin(prefix+str(i)))

def fixture(day,prev,prices,previous):
    stamp=dt.datetime.combine(day,dt.time(18),TZ)
    ref={"schema_version":1,"source":SOURCE,"scope":"current_listed_ordinary_identity_only",
         "historical_membership_verified":False,"source_sha256":"f"*64,"retrieved_at":stamp.isoformat(),
         "count":len(prices),"securities":[dict(code=k,isin=isin(k),market="TWSE",security_type="ordinary",cfi="ESVUFR",listed_on="2000-01-01") for k in sorted(prices)]}
    source="https://www.twse.com.tw/daily"
    rows=[dict(code=k,name="Fixture"+k,market="TWSE",close=v,previous_close=previous[k],date=day.isoformat(),
               previous_date=prev.isoformat(),source=source,previous_source=source) for k,v in prices.items()]
    rows.append(dict(rows[0],market="TPEx",code="9999",source="https://www.tpex.org.tw/daily"))
    return dict(rows=rows,status={"TWSE":{"ok":True,"source":source},"TPEx":{"ok":True}}),ref,stamp

class Autopilot(unittest.TestCase):
    def exercise(self,growth,days=8):
        s=a.empty(); prev=dt.date(2026,12,7); prices={str(i):100. for i in range(1000,1040)}
        for _ in range(days):
            day=prev+dt.timedelta(days=1)
            while day.weekday()>=5: day+=dt.timedelta(days=1)
            current={k:v*growth for k,v in prices.items()}
            snap,ref,now=fixture(day,prev,current,prices)
            s,created=a.advance(s,snap,ref,now,minimum=30)
            self.assertTrue(created)
            self.assertEqual(a.advance(s,snap,ref,now,minimum=30),(s,False))
            prev=day; prices=current
        return s,snap,ref,now
    def test_prospective_trials_adapt_and_no_real_trades(self):
        s,snap,ref,now=self.exercise(1.002)
        self.assertEqual(len(a.paired(s["frames"])),6)
        self.assertEqual(s["frames"][-1]["decision"]["selected"],"observe")
        self.assertEqual(s["frames"][0]["decision"]["selected"],"moderate")
        out=a.summary(s,snap,ref,now,"a"*40,minimum=30)
        self.assertEqual(out["paired_trials"],6)
        self.assertEqual(out["last_selected_count"],0)
        self.assertEqual(out["max_trial_allocation"],50000)
        self.assertFalse(out["production_eligible"])
        self.assertFalse(out["execution_verified"])
        self.assertFalse(out["real_orders"])
        self.assertNotIn("9999",str(s))
    def test_positive_cost_comparison_and_continuity(self):
        s,_,_,_=self.exercise(1.02)
        self.assertEqual(s["frames"][-1]["decision"]["reason"],"paired_cost_comparison")
        original=s["frames"][1]["marks"]
        s["frames"][1]["marks"]={}
        self.assertIsNone(a.trial(*s["frames"][:3],"moderate"))
        s["frames"][1]["marks"]=original
        row=next(iter(original.values())); row["previous_date"]="2026-12-06"
        self.assertIsNone(a.trial(*s["frames"][:3],"moderate"))
    def test_missing_stale_incomplete_future_and_bad_ledger(self):
        s,snap,ref,now=self.exercise(1.01,1)
        for bad in (dict(ref,retrieved_at=(now+dt.timedelta(days=1)).isoformat()),dict(ref,source="https://example.com")):
            with self.assertRaises(ValueError): a.advance(a.empty(),snap,bad,now,minimum=30)
        for status in ({"TWSE":{"ok":False}},{"TWSE":{"ok":True,"cached":True,"source":"https://www.twse.com.tw/daily"}}):
            self.assertFalse(a.advance(a.empty(),dict(snap,status=status),ref,now,minimum=30)[1])
        tomorrow=now+dt.timedelta(days=1)
        self.assertFalse(a.advance(a.empty(),snap,dict(ref,retrieved_at=tomorrow.isoformat()),tomorrow,minimum=30)[1])
        before=now.replace(hour=12)
        self.assertFalse(a.advance(a.empty(),snap,dict(ref,retrieved_at=before.isoformat()),before,minimum=30)[1])
        s["frames"][0]["decision"]["selected"]="momentum"
        with self.assertRaises(ValueError): a.validate_state(s,now)
if __name__=="__main__": unittest.main()
