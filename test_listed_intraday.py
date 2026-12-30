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
    def test_burst_uses_three_sequential_distinct_frames_and_matures_only_forward(self):
        at=[self.now]; state=[i.empty()]; starts=[]; waits=[]
        def observe():
            starts.append(at[0])
            at[0]+=dt.timedelta(seconds=2)
            state[0],changed=self.step(state[0],at[0],(102,103,99)[len(starts)-1])
            self.assertTrue(changed)
            self.assertEqual(i.report(state[0],at[0])["completed_proxy_trials"],int(len(starts)==3))
        def wait(seconds):
            waits.append(seconds);at[0]+=dt.timedelta(seconds=seconds)
        self.assertEqual(i.run_session_burst(observe,clock=lambda:at[0],sleep=wait),3)
        self.assertEqual(waits,[75,75])
        self.assertTrue(all((b-a).total_seconds()>i.MAX_AGE for a,b in zip(starts,starts[1:])))
        frames=state[0]["sessions"][0]["frames"]
        self.assertEqual(len(frames),3)
        self.assertTrue(all(len(f["marks"])==20 for f in frames))
        self.assertFalse(i.report(state[0],at[0])["real_orders"])

    def test_burst_never_expands_preopen_closed_or_weekend_and_stops_near_close(self):
        for start in (self.now.replace(hour=8,minute=45),self.now.replace(hour=14),
                      self.now-dt.timedelta(days=1),self.now.replace(hour=13,minute=29)):
            run=MagicMock();wait=MagicMock()
            self.assertEqual(i.run_session_burst(run,clock=lambda:start,sleep=wait),1)
            run.assert_called_once_with();wait.assert_not_called()

    def test_burst_rejects_early_wakeup_or_clock_rollback_and_respects_capacity(self):
        for delta in (-1,10):
            at=[self.now];run=MagicMock()
            def wait(seconds):at[0]+=dt.timedelta(seconds=delta)
            self.assertEqual(i.run_session_burst(run,clock=lambda:at[0],sleep=wait),1)
            run.assert_called_once_with()
        run=MagicMock(return_value=False);wait=MagicMock()
        self.assertEqual(i.run_session_burst(run,clock=lambda:self.now,sleep=wait),1)
        run.assert_called_once_with();wait.assert_not_called()

    def test_burst_aborts_on_integrity_error_without_faking_samples(self):
        at=[self.now];run=MagicMock(side_effect=[None,ValueError("invalid ledger")])
        def wait(seconds):at[0]+=dt.timedelta(seconds=seconds)
        with self.assertRaisesRegex(ValueError,"invalid ledger"):
            i.run_session_burst(run,clock=lambda:at[0],sleep=wait)
        self.assertEqual(run.call_count,2)

    def test_mobile_summary_replay_and_no_observations(self):
        out=i.mobile_summary(i.empty(),self.now,"a"*40)
        self.assertEqual(out["plan_state"],"waiting_first_observation")
        self.assertIsNone(out["last_proxy_pnl"])
        self.assertEqual(out["planned_budget_cap"],0)
        self.assertEqual(out["observed_frames"],0)
        s,_=self.step(i.empty(),self.now,102)
        b=self.now+dt.timedelta(minutes=15)
        s,_=self.step(s,b,103)
        c=b+dt.timedelta(minutes=15)
        s,_=self.step(s,c,99)
        out=i.mobile_summary(s,c,"b"*40)
        self.assertEqual(out["observed_frames"],3)
        self.assertEqual(out["previous_picks"],s["sessions"][-1]["frames"][-2]["plan"]["picks"])
        self.assertEqual(out["plan_state"],"observe_risk_or_no_candidate")
        self.assertEqual(out["completed_proxy_trials"],1)
        self.assertLess(out["last_proxy_pnl"],0)
        self.assertEqual(out["unallocated_budget"],100000)
        self.assertEqual(out["ledger_sha256"],i.close.digest(s))
        with self.assertRaises(ValueError):
            i.mobile_summary(s,c,"wrong")
        with self.assertRaises(ValueError):
            i.mobile_summary(s,b,"b"*40)
    def test_nonoverlap_matured_pairs_pause_without_lookahead(self):
        # Six distinct eligible codes per signal ensure different matched arms.
        # Each triple: committed candidates, future entry, future exit.
        s=i.empty()
        for n in range(16):
            at=self.now+dt.timedelta(minutes=n*15)
            q=self.quotes(at,102)
            for j,row in enumerate(q["rows"]):
                row["price"]=[101.2+j*.20,103.0,101.1][n%3]
            s,changed=i.advance(s,self.snap,self.ref,q,at,minimum=30)
            self.assertTrue(changed)
        frames=s["sessions"][-1]["frames"]
        self.assertEqual(len(i.paired_history(s["sessions"])),5)
        self.assertEqual(frames[14]["adaptive"]["policy"]["paired_count"],4)
        self.assertEqual(frames[15]["adaptive"]["policy"]["paired_count"],5)
        self.assertEqual(frames[15]["plan"]["state"],"observe_policy_paused")
        self.assertEqual(frames[15]["plan"]["picks"],[])
        self.assertTrue(all(frames[15]["adaptive"]["arms"][k] for k in i.ARMS))
        self.assertLessEqual(max(frames[15]["adaptive"]["policy"]["mean_proxy_pnl"].values()),0)
        out=i.mobile_summary(s,at,"a"*40)
        self.assertEqual(out["completed_matched_pairs"],5)
        self.assertEqual(out["next_policy"]["selected"],"observe")
        self.assertEqual(out["planned_budget_cap"],0)
        # Both counterfactual arms continue observing despite paused main.
        for n in (16,17):
            at=self.now+dt.timedelta(minutes=n*15)
            s,changed=self.step(s,at,103 if n==16 else 101.1)
            self.assertTrue(changed)
        self.assertEqual(len(i.paired_history(s["sessions"])),6)
        s["sessions"][0]["frames"][14]["adaptive"]["policy"]["paired_count"]=5
        with self.assertRaises(ValueError):
            i.validate(s,at)
    def test_policy_prefers_gentle_only_with_enough_positive_pairs(self):
        good={"momentum":-50,"gentle":120}
        self.assertEqual(i.policy([good]*4)["selected"],"momentum")
        self.assertEqual(i.policy([good]*5)["selected"],"gentle")
        self.assertEqual(i.policy([good]*5+[{"momentum":-10,"gentle":0}]*10)["selected"],"observe")
        self.assertEqual(i.policy([{"momentum":2,"gentle":2}]*5)["selected"],"momentum")
    def test_adaptive_legacy_compatible_no_retroactive_learning(self):
        self.wl=i.watch(self.snap,self.ref,self.now,minimum=30,legacy=True)
        marks=i.marks(self.quotes(self.now,102),self.wl,self.now)
        f={"observed_at":self.now.isoformat(),"identity_sha256":self.ref["source_sha256"],
           "snapshot_sha256":i.close.digest(self.snap),"marks":marks,"plan":i.plan(self.wl,marks)}
        s=dict(i.empty(),sessions=[{"day":self.day.isoformat(),"watch":self.wl,"frames":[f]}])
        old=i.close.canonical(f)
        at=self.now+dt.timedelta(minutes=15)
        s,_=self.step(s,at,103)
        self.assertEqual(i.close.canonical(s["sessions"][0]["frames"][0]),old)
        at+=dt.timedelta(minutes=15)
        s,_=self.step(s,at,102)
        self.assertEqual(i.paired_history(s["sessions"]),[])
        del s["sessions"][0]["frames"][2]["adaptive"]
        with self.assertRaises(ValueError): i.validate(s,at)
    def test_identical_arm_sets_never_count_as_matched_trials(self):
        s=i.empty()
        for n in range(3):
            at=self.now+dt.timedelta(minutes=n*15)
            q=self.quotes(at,102)
            for row in q["rows"][4:]: row["price"]=100
            s,ok=i.advance(s,self.snap,self.ref,q,at,minimum=30)
            self.assertTrue(ok)
        self.assertEqual(i.paired_history(s["sessions"]),[])
    def test_stale_duplicate_partial_and_unknown(self):
        self.assertEqual(self.step(i.empty(),self.now,102,offset=61),(i.empty(),False))
        q=self.quotes(self.now,102)
        q["rows"]=q["rows"][:15]
        q["rows"].append(q["rows"][0])
        q["rows"].append(dict(q["rows"][1],code="9999",market="otc"))
        s,ok=i.advance(i.empty(),self.snap,self.ref,q,self.now,minimum=30)
        self.assertTrue(ok)
        self.assertEqual(i.report(s,self.now)["last_observation"]["plan"]["state"],"observe_incomplete")
        self.assertNotIn("9999",str(s))
        self.assertEqual(i.advance(s,self.snap,self.ref,q,self.now+dt.timedelta(seconds=1),minimum=30),(s,False))
    def test_diversified_watch_and_fresh_coverage_gate(self):
        prices={str(n):(105. if n<1015 else 100. if n<1028 else 97.) for n in range(1000,1040)}
        self.snap,self.ref,_=fixture(dt.date(2026,12,24),dt.date(2026,12,23),prices,{k:100. for k in prices})
        self.ref["retrieved_at"]=self.now.isoformat()
        self.wl=i.watch(self.snap,self.ref,self.now,minimum=30)
        self.assertEqual(self.wl["selection_rule"],i.WATCH_RULE_V2)
        self.assertEqual(len(self.wl["rows"]),20)
        self.assertEqual(self.wl["market_covered"],40)
        self.assertEqual(self.wl["market_universe"],40)
        self.assertEqual(sum(r["close"]==105. for r in self.wl["rows"].values()),8)
        self.assertEqual(sum(r["close"]==100. for r in self.wl["rows"].values()),6)
        self.assertEqual(sum(r["close"]==97. for r in self.wl["rows"].values()),6)
        self.assertEqual(i.min_marks(self.wl),16)
        q=self.quotes(self.now,101)
        for row in q["rows"]: row["price"]=self.wl["rows"][row["code"]]["close"]*1.01
        q["rows"]=q["rows"][:16]
        s,ok=i.advance(i.empty(),self.snap,self.ref,q,self.now,minimum=30)
        self.assertTrue(ok)
        f=s["sessions"][0]["frames"][0]
        self.assertEqual(f["plan"]["state"],"research_plan")
        self.assertTrue(set(f["plan"]["picks"])<=set(f["marks"]))
        out=i.mobile_summary(s,self.now,"c"*40)
        self.assertEqual((out["watch_count"],out["watch_min_marks"],out["marks_count"]),(20,16,16))
        self.assertEqual(out["watch_eligible_count"],40)
        q["rows"]=q["rows"][:15]
        s,ok=i.advance(i.empty(),self.snap,self.ref,q,self.now,minimum=30)
        self.assertTrue(ok)
        self.assertEqual(s["sessions"][0]["frames"][0]["plan"]["state"],"observe_incomplete")
        s["sessions"][0]["watch"]["market_covered"]=1
        with self.assertRaises(ValueError): i.validate(s,self.now)
    def liquidity_fixture(self):
        prices={str(n):(105. if n<1015 else 100. if n<1028 else 97.) for n in range(1000,1040)}
        self.snap,self.ref,_=fixture(dt.date(2026,12,24),dt.date(2026,12,23),prices,{k:100. for k in prices})
        self.ref["retrieved_at"]=self.now.isoformat()
        archive={"date":"2026-12-24","source":i.liquidity_source("2026-12-24"),
                 "fetched_at":"2026-12-24T18:00:00+08:00","tables":[{"fields":["證券代號","成交筆數","收盤價"],
                 "data":[[k,f"{int(k):,}",str(p)] for k,p in prices.items()]}]}
        return archive
    def test_same_dated_report_is_not_independent_liquidity_confirmation(self):
        archive=self.liquidity_fixture()
        # Prices sourced from the same dated MI_INDEX report can serve as
        # baseline, but must never falsely pass the independent archive gate.
        self.snap["status"]["TWSE"]["source"]=archive["source"]
        baseline=i.watch(self.snap,self.ref,self.now,minimum=30)
        self.assertIsNotNone(baseline)
        self.assertEqual(i.watch(self.snap,self.ref,self.now,minimum=30,liquidity_archive=archive),baseline)
        self.assertNotIn("liquidity",baseline)
    def test_dated_fallback_can_rank_activity_but_never_claim_independence(self):
        import copy,tempfile,json
        from pathlib import Path
        archive=self.liquidity_fixture()
        self.snap["status"]["TWSE"].update(source=archive["source"],ok=True,
            fallback_scope="listed_ordinary_only",report_date=archive["date"])
        base=i.watch(self.snap,self.ref,self.now,minimum=30)
        self.wl=i.watch(self.snap,self.ref,self.now,minimum=30,liquidity_archive=archive)
        self.assertEqual(len(self.wl["rows"]),20)
        self.assertEqual(i.min_marks(self.wl),16)
        self.assertNotEqual(set(base["rows"]),set(self.wl["rows"]))
        self.assertNotIn("liquidity",self.wl)
        self.assertEqual(self.wl["activity"]["rule"],i.ACTIVITY_RULE)
        self.assertIs(self.wl["activity"]["independent_close_check"],False)
        self.assertEqual(self.wl["activity"]["matched_count"],40)
        # No fake liquidity or trade by merely reading the prior report.
        at=self.now.replace(hour=8,minute=40)
        self.ref["retrieved_at"]=at.isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"20261224.json").write_text(json.dumps(archive))
            prep=i.prepare_opening(self.snap,self.ref,at,root,minimum=30,clock=lambda:at)
            self.assertEqual(prep["status"],"ready_activity_only")
            self.assertFalse(prep["archive_repaired"])
            state,ok=i.record_opening_readiness(i.empty(),prep,at)
            self.assertTrue(ok);self.assertEqual(state["sessions"],[])
        # 15 marks and 61-second-old trade cannot pass the gate.
        q=self.quotes(self.now,101);q["rows"]=q["rows"][:16]
        q["rows"][-1]["quote_time"]=(self.now-dt.timedelta(seconds=61)).isoformat()
        state,ok=i.advance(state,self.snap,self.ref,q,self.now,minimum=30,liquidity_archive=archive)
        self.assertTrue(ok);self.assertEqual(state["sessions"][0]["frames"][0]["plan"]["state"],"observe_incomplete")
        summary=i.mobile_summary(state,self.now,"a"*40)
        self.assertIsNone(summary["watch_liquidity"])
        self.assertIs(summary["watch_activity"]["independent_close_check"],False)
        self.assertEqual(summary["marks_count"],15)
        self.assertEqual(summary["completed_proxy_trials"],0)
        # Conflicting or mistimed source cannot seed activity.
        wrong=dict(archive,fetched_at=(self.now+dt.timedelta(seconds=1)).isoformat())
        self.assertNotIn("activity",i.watch(self.snap,self.ref,self.now,minimum=30,liquidity_archive=wrong))
        bad=copy.deepcopy(state);bad["sessions"][0]["watch"]["activity"]["independent_close_check"]=True
        with self.assertRaises(ValueError):i.validate(bad,self.now)
        bad=copy.deepcopy(state);bad["sessions"][0]["watch"]["liquidity"]=dict(bad["sessions"][0]["watch"]["activity"],rule=i.LIQUIDITY_RULE)
        with self.assertRaises(ValueError):i.validate(bad,self.now)

    def test_new_watch_never_reduces_fixed_twenty_symbol_target(self):
        prices={str(n):(101. if n<1019 else 150.) for n in range(1000,1040)}
        self.snap,self.ref,_=fixture(dt.date(2026,12,24),dt.date(2026,12,23),prices,{k:100. for k in prices})
        self.ref["retrieved_at"]=self.now.isoformat()
        self.assertIsNone(i.watch(self.snap,self.ref,self.now,minimum=30))

    def test_preopen_verified_archive_repair_readiness_and_no_market_sample(self):
        import tempfile,json,copy
        from pathlib import Path
        archive=self.liquidity_fixture()
        at=self.now.replace(hour=8,minute=40)
        self.ref["retrieved_at"]=at.isoformat()
        calls=[]
        def fetch(day,market,*,root):
            self.assertEqual((day.isoformat(),market),("2026-12-24","twse"))
            calls.append(day)
            path=root/"twse"/"20261224.json";path.parent.mkdir()
            path.write_text(json.dumps(archive),encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            result=i.prepare_opening(self.snap,self.ref,at,root,minimum=30,archive_fetch=fetch,clock=lambda:at)
            self.assertEqual(result["status"],"ready_liquidity")
            self.assertTrue(result["archive_repaired"]);self.assertEqual(len(calls),1)
            path=root/"20261224.json";before=path.read_bytes()
            again=i.prepare_opening(self.snap,self.ref,at,root,minimum=30,archive_fetch=fetch,clock=lambda:at)
            self.assertFalse(again["archive_repaired"]);self.assertEqual(path.read_bytes(),before);self.assertEqual(len(calls),1)
            state,ok=i.record_opening_readiness(i.empty(),result,at)
            self.assertTrue(ok);self.assertEqual(state["sessions"],[])
            d=i.mobile_summary(state,at,"a"*40)
            self.assertEqual(d["opening_readiness"]["minimum"],16)
            self.assertEqual(d["next_capture_policy"]["watch_count"],20)
            self.assertEqual(d["observed_frames"],0);self.assertEqual(d["completed_proxy_trials"],0)
            self.assertFalse(d["real_orders"])
            bad=copy.deepcopy(state);bad["opening_readiness"]["minimum"]=15
            with self.assertRaises(ValueError):i.validate(bad,at)
            path.write_text("{}",encoding="utf-8")
            fallback=i.prepare_opening(self.snap,self.ref,at,root,minimum=30,archive_fetch=fetch,clock=lambda:at)
            self.assertEqual(fallback["status"],"ready_fallback");self.assertEqual(path.read_text(),"{}")
            excluded=i.prepare_opening(self.snap,None,at,root,minimum=30,archive_fetch=fetch,clock=lambda:at)
            self.assertEqual(excluded["status"],"blocked_identity")
            blocked,ok=i.record_opening_readiness(state,excluded,at+dt.timedelta(minutes=1))
            self.assertTrue(ok);self.assertIsNone(i.mobile_summary(blocked,at+dt.timedelta(minutes=1),"a"*40)["next_capture_policy"])
            self.assertIsNone(i.prepare_opening(self.snap,self.ref,self.now,root,minimum=30,archive_fetch=fetch,clock=lambda:self.now))
            # A subsequent real capture supersedes preopen readiness display.
            self.wl=result["watch"]
            state,ok=i.advance(state,self.snap,self.ref,self.quotes(self.now,102),self.now,minimum=30,liquidity_archive=archive)
            self.assertTrue(ok);self.assertIsNone(i.mobile_summary(state,self.now,"a"*40)["opening_readiness"])

    def test_targeted_opening_archive_rejects_wrong_date_and_destination(self):
        import tempfile,json
        from pathlib import Path
        day=dt.date(2026,12,24);archive=self.liquidity_fixture()
        payload=dict(stat="OK",date="20261224",tables=archive["tables"])
        with tempfile.TemporaryDirectory() as root:
            root=Path(root)
            def fake(raw,url):
                r=MagicMock();response=r.__enter__.return_value
                response.geturl.return_value=url;response.read.return_value=json.dumps(raw).encode()
                return r
            with patch("urllib.request.urlopen",return_value=fake(dict(payload,date="20261223"),i.liquidity_source(day.isoformat()))):
                with self.assertRaises(ValueError):i.fetch_prior_opening_archive(day,"twse",root=root)
            with patch("urllib.request.urlopen",return_value=fake(payload,"https://example.invalid/")):
                with self.assertRaises(ValueError):i.fetch_prior_opening_archive(day,"twse",root=root)
            self.assertEqual(list(root.iterdir()),[])
            with patch("urllib.request.urlopen",return_value=fake(payload,i.liquidity_source(day.isoformat()))):
                i.fetch_prior_opening_archive(day,"twse",root=root)
            self.assertEqual(json.loads((root/"twse"/"20261224.json").read_text())["date"],day.isoformat())
    def test_liquidity_prior_transactions_preserve_diversity_and_gate(self):
        archive=self.liquidity_fixture()
        original=i.watch(self.snap,self.ref,self.now,minimum=30)
        self.wl=i.watch(self.snap,self.ref,self.now,minimum=30,liquidity_archive=archive)
        self.assertEqual(self.wl["liquidity"]["matched_count"],40)
        self.assertEqual(self.wl["liquidity"]["report_sha256"],i.close.digest(archive))
        self.assertNotEqual(set(self.wl["rows"]),set(original["rows"]))
        self.assertEqual(set(self.wl["rows"]),{str(n) for n in list(range(1007,1015))+list(range(1022,1028))+list(range(1034,1040))})
        self.assertEqual(i.min_marks(self.wl),16)
        q=self.quotes(self.now,101);q["rows"]=q["rows"][:15]
        state,ok=i.advance(i.empty(),self.snap,self.ref,q,self.now,minimum=30,liquidity_archive=archive)
        self.assertTrue(ok)
        self.assertEqual(state["sessions"][0]["frames"][0]["plan"]["state"],"observe_incomplete")
        self.assertEqual(i.mobile_summary(state,self.now,"c"*40)["watch_liquidity"]["matched_count"],40)
        # Archive absence cannot change fixed membership mid-session.
        later=self.now+dt.timedelta(minutes=15)
        self.assertEqual(i.advance(state,self.snap,self.ref,self.quotes(later,101),later,minimum=30),(state,False))
        state["sessions"][0]["watch"]["liquidity"]["fetched_at"]=later.isoformat()
        with self.assertRaises(ValueError): i.validate(state,later)
    def test_invalid_liquidity_falls_back_without_smaller_watch(self):
        import copy
        archive=self.liquidity_fixture()
        baseline=i.watch(self.snap,self.ref,self.now,minimum=30)
        for altered in (dict(archive,source="https://example.com"),dict(archive,date="2026-12-28"),
                        dict(archive,fetched_at="2026-12-28T09:06:00+08:00"),
                        dict(archive,fetched_at="2026-12-24T13:00:00+08:00")):
            self.assertEqual(i.watch(self.snap,self.ref,self.now,minimum=30,liquidity_archive=altered),baseline)
        bad=copy.deepcopy(archive)
        for row in bad["tables"][0]["data"][:10]: row[2]="999"
        self.assertEqual(i.watch(self.snap,self.ref,self.now,minimum=30,liquidity_archive=bad),baseline)
        bad=copy.deepcopy(archive);bad["tables"][0]["data"] += bad["tables"][0]["data"][:10]
        self.assertEqual(i.watch(self.snap,self.ref,self.now,minimum=30,liquidity_archive=bad),baseline)
        self.assertEqual(i.min_marks(baseline),16)
    def test_new_archive_does_not_rewrite_same_day_existing_watch(self):
        archive=self.liquidity_fixture()
        self.wl=i.watch(self.snap,self.ref,self.now,minimum=30)
        state,ok=self.step(i.empty(),self.now,101)
        self.assertTrue(ok)
        at=self.now+dt.timedelta(minutes=15)
        # Existing session keeps the original watch and can still record.
        newer,ok=i.advance(state,self.snap,self.ref,self.quotes(at,101),at,minimum=30,liquidity_archive=archive)
        self.assertTrue(ok)
        self.assertEqual(newer["sessions"][0]["watch"],state["sessions"][0]["watch"])
        self.assertEqual(newer["sessions"][0]["frames"][0],state["sessions"][0]["frames"][0])
    def test_failed_capture_check_is_not_observation_or_trade(self):
        diag=[{"attempt":1,"requested":20,"state":"observed","source_diagnostics":{"reasons":{"stale_trade":18,"missing_trade_price":2}}},
              {"attempt":2,"requested":10,"state":"transport_unavailable"},
              {"state":"no_fresh_window_marks","window_marks":0}]
        base=i.empty()
        state,changed=i.record_capture_check(base,self.wl,diag,False,self.now)
        self.assertTrue(changed)
        self.assertEqual(state["sessions"],[])
        self.assertFalse(state["real_orders"])
        self.assertEqual(i.report(state,self.now)["completed_proxy_trials"],0)
        check=i.mobile_summary(state,self.now,"a"*40)["latest_capture_check"]
        self.assertEqual((check["fresh_count"],check["minimum"],check["attempt_count"],check["transport_failures"],check["stale_rows"],check["missing_trade_rows"]),(0,16,2,1,18,2))
        self.assertIsNone(check["frame_at"])
        self.assertEqual(i.record_capture_check(state,self.wl,diag,False,self.now),(state,False))
        self.assertEqual(i.record_capture_check(state,self.wl,diag,False,self.now.replace(hour=14)),(state,False))
        self.assertEqual(i.record_capture_check(state,self.wl,[{"state":"outside_session"}],False,self.now+dt.timedelta(minutes=1)),(state,False))
        # A subsequent successful real observation remains an observation,
        # never a retroactive artificial completion of the failed acquisition.
        later=self.now+dt.timedelta(minutes=15)
        updated,ok=self.step(state,later,102)
        self.assertTrue(ok);self.assertEqual(len(updated["sessions"][0]["frames"]),1)
        self.assertIsNone(i.mobile_summary(updated,later,"a"*40)["latest_capture_check"])
    def test_recorded_check_bound_to_exact_frame_and_bad_health_rejected(self):
        import copy
        state,ok=self.step(i.empty(),self.now,102)
        self.assertTrue(ok)
        diag=[{"attempt":1,"requested":20,"state":"observed","source_diagnostics":{"reasons":{"fresh":20}}},
              {"state":"recorded","window_marks":20}]
        checked=self.now+dt.timedelta(seconds=1)
        state,ok=i.record_capture_check(state,self.wl,diag,True,checked)
        self.assertTrue(ok)
        self.assertEqual(i.mobile_summary(state,checked,"a"*40)["latest_capture_check"]["frame_at"],self.now.isoformat())
        self.assertEqual(i.report(state,checked)["observed_sessions"],1)
        for change in ({"fresh_count":19},{"frame_at":checked.isoformat()},{"minimum":15},{"checked_at":(checked+dt.timedelta(minutes=2)).isoformat()},
                       {"source":"https://example.com"},{"stale_rows":1000},{"outcome":"no_fresh_window_marks"},{"untrusted":"secret"}):
            bad=copy.deepcopy(state);bad["capture_checks"][-1].update(change)
            with self.assertRaises(ValueError): i.validate(bad,checked)
        # A later expiry carries no reliable fresh count and is not a fill.
        later=self.now+dt.timedelta(minutes=15)
        end=[{"attempt":1,"requested":20,"state":"observed"},{"state":"window_expired"}]
        checked_state,ok=i.record_capture_check(state,self.wl,end,False,later)
        self.assertTrue(ok)
        self.assertEqual(checked_state["sessions"],state["sessions"])
        self.assertIsNone(i.mobile_summary(checked_state,later,"a"*40)["latest_capture_check"]["fresh_count"])
    def test_prospective_acquisition_batch_warmup_and_actual_requests(self):
        import copy
        state=i.empty()
        at=[self.now]
        requests=[]
        def fetch(channels):
            requests.append(channels)
            at[0]+=dt.timedelta(seconds=1)
            return {"as_of":at[0].isoformat(),"rows":[],"fresh":0}
        def sleep(seconds): at[0]+=dt.timedelta(seconds=seconds)
        state,ok,diag=i.capture_bounded_window(state,self.snap,self.ref,self.wl,clock=lambda:at[0],fetch=fetch,sleep=sleep,minimum=30)
        self.assertFalse(ok);self.assertEqual(len(requests[0]),20)
        state,changed=i.record_capture_check(state,self.wl,diag,ok,at[0])
        self.assertTrue(changed); self.assertEqual(state["sessions"],[])
        first=state["capture_checks"][-1]
        self.assertEqual(first["opening_policy"]["mode"],"full_first")
        self.assertEqual(first["opening_requested"],20)
        self.assertEqual(i.mobile_summary(state,at[0],"a"*40)["next_capture_policy"]["policy"]["mode"],"split_first")
        at[0]+=dt.timedelta(minutes=15)
        requests.clear()
        def good_fetch(channels):
            requests.append(channels)
            at[0]+=dt.timedelta(seconds=1)
            q=self.quotes(at[0],102)
            q["rows"]=[r for r in q["rows"] if "tse_"+r["code"]+".tw" in channels]
            return q
        state,ok,diag=i.capture_bounded_window(state,self.snap,self.ref,self.wl,clock=lambda:at[0],fetch=good_fetch,sleep=sleep,minimum=30)
        self.assertTrue(ok);self.assertEqual([len(x) for x in requests],[10,10])
        self.assertEqual(len(set(requests[0])|set(requests[1])),20)
        state,changed=i.record_capture_check(state,self.wl,diag,ok,at[0])
        self.assertTrue(changed)
        check=state["capture_checks"][-1]
        self.assertEqual((check["opening_policy"]["mode"],check["opening_requested"],check["fresh_count"],check["minimum"]),("split_first",10,20,16))
        self.assertEqual(len(state["sessions"][0]["frames"]),1)
        self.assertEqual(i.report(state,at[0])["completed_proxy_trials"],0)
        self.assertEqual(i.mobile_summary(state,at[0],"a"*40)["next_capture_policy"]["policy"]["mode"],"full_first")
        for change in (dict(opening_requested=20),dict(opening_policy=dict(check["opening_policy"],full_windows=0)),
                       dict(opening_policy=dict(check["opening_policy"],full_utility=999))):
            bad=copy.deepcopy(state);bad["capture_checks"][-1].update(change)
            with self.assertRaises(ValueError):i.validate(bad,at[0])

    def test_acquisition_batch_utility_switch_periodic_probe_and_no_fake_coverage(self):
        def sample(mode,count=20,fresh=None,rule=i.WATCH_RULE_V2):
            return dict(watch_rule=rule,watch_count=count,fresh_count=fresh,opening_policy=dict(rule=i.BATCH_POLICY_RULE,mode=mode))
        w=i.WATCH_RULE_V2
        # Unverified expiry gets no operational utility; not rewritten as a
        # quote observation. Compare actual coverage only in the same scope.
        checks=[sample(m,fresh=1 if m=="full_first" else 18) for m in ("full_first","split_first")*3]
        p=i.batch_policy(checks,w,20)
        self.assertEqual((p["mode"],p["reason"],p["full_windows"],p["split_windows"],p["full_utility"],p["split_utility"]),("split_first","recent_utility",3,3,150,2700))
        self.assertEqual(i.batch_policy(checks+[sample("split_first",fresh=None),sample("split_first",fresh=16)],w,20)["mode"],"full_first")
        self.assertEqual(i.batch_policy(checks+[sample("split_first",fresh=None),sample("split_first",fresh=16)],w,20)["reason"],"periodic_probe")
        self.assertIsNone(sample("full_first")["fresh_count"])
        self.assertEqual(i.batch_policy(checks+[sample("full_first",count=10,fresh=10)],w,20),p)
        self.assertEqual(i.batch_policy(checks,w,10)["reason"],"small_watch")
        for x in (p,i.batch_policy([],w,20),i.batch_policy(checks,w,10)):
            i.validate_batch_policy(x,10 if x["reason"]=="small_watch" else 20)

    def test_acquisition_policy_replay_across_bounded_history(self):
        state=i.empty()
        for j in range(i.MAX_CHECKS+2):
            at=self.now+dt.timedelta(minutes=j*3)
            p=i.batch_policy(state.get("capture_checks",[]),i.WATCH_RULE_V2,20)
            diag=[{"attempt":1,"requested":20 if p["mode"]=="full_first" else 10,
                   "opening_policy":p,"state":"transport_unavailable"},{"state":"no_fresh_window_marks","window_marks":0}]
            state,ok=i.record_capture_check(state,self.wl,diag,False,at)
            self.assertTrue(ok)
        self.assertEqual(len(state["capture_checks"]),i.MAX_CHECKS)
        self.assertEqual(state["sessions"],[])
        self.assertEqual(i.report(state,at)["completed_proxy_trials"],0)
        self.assertEqual(i.mobile_summary(state,at,"a"*40)["latest_capture_check"]["fresh_count"],0)
        state["capture_checks"][-1]["opening_policy"]["full_windows"]+=1
        with self.assertRaises(ValueError):i.validate(state,at)

    def test_staged_prospective_split_vs_single_costs(self):
        s=i.empty()
        for n,price in enumerate((102,103,99,104,105)):
            at=self.now+dt.timedelta(minutes=n*15)
            s,ok=self.step(s,at,price)
            self.assertTrue(ok)
            stage=i.mobile_summary(s,at,"d"*40)["staged"]
            if n<4:
                self.assertEqual(stage["completed"],0)
                self.assertIsNone(stage["last_trial"])
                self.assertEqual(stage["pending"]["steps_observed"],n)
        self.assertEqual(stage["completed"],1)
        self.assertIsNone(stage["pending"])
        trial=stage["last_trial"]
        self.assertEqual(len(trial["picks"]),5)
        self.assertEqual(len(trial["single_legs"]),5)
        self.assertEqual(len(trial["split_legs"]),10)
        for j,code in enumerate(trial["picks"]):
            one=trial["single_legs"][j]
            first,second=trial["split_legs"][j*2:j*2+2]
            self.assertEqual((one["code"],first["code"],second["code"]),(code,code,code))
            self.assertEqual((one["capital_cap"],first["capital_cap"],second["capital_cap"]),(10000,5000,5000))
            self.assertLessEqual(first["buy_debit"]+second["buy_debit"],10000)
            self.assertEqual((first["buy_proxy"],second["buy_proxy"],first["sell_proxy"],second["sell_proxy"]),(103,99,104,105))
            self.assertEqual(first["net_pnl"],first["sell_credit"]-first["buy_debit"])
        self.assertEqual(trial["split_net_pnl"],sum(x["net_pnl"] for x in trial["split_legs"]))
        self.assertEqual(trial["single_net_pnl"],sum(x["net_pnl"] for x in trial["single_legs"]))
        s["sessions"][0]["frames"][0]["staged"]["batch_budget"]=9999
        with self.assertRaises(ValueError): i.report(s,at)

    def test_staged_legacy_no_backfill_missing_quote_and_session_expiry(self):
        s,ok=self.step(i.empty(),self.now,102)
        self.assertTrue(ok)
        del s["sessions"][0]["frames"][0]["staged"]
        old=i.close.canonical(s["sessions"][0]["frames"][0])
        for n in range(1,6):
            at=self.now+dt.timedelta(minutes=n*15)
            q=self.quotes(at,102)
            if n==3:
                code=s["sessions"][0]["frames"][1]["plan"]["picks"][0]
                q["rows"]=[r for r in q["rows"] if r["code"]!=code]
            s,ok=i.advance(s,self.snap,self.ref,q,at,minimum=30)
            self.assertTrue(ok)
        self.assertEqual(i.close.canonical(s["sessions"][0]["frames"][0]),old)
        result=i.report(s,at)["staged"]
        self.assertEqual(result["completed"],0)
        self.assertEqual(result["incomplete"],1)
        self.assertIsNone(result["last_trial"])
        at+=dt.timedelta(minutes=15)
        s,ok=self.step(s,at,102)
        self.assertTrue(ok)
        self.assertIsNotNone(i.report(s,at)["staged"]["pending"])
        expired=i.report(s,at.replace(hour=14))["staged"]
        self.assertIsNone(expired["pending"])
        self.assertEqual(expired["incomplete"],2)
        del s["sessions"][0]["frames"][-1]["staged"]
        with self.assertRaises(ValueError): i.report(s,at)

    def test_quote_diagnostics_same_day_stale_missing_duplicate(self):
        now=self.now
        def row(code,offset=1,price="102"):
            return dict(ex="tse",c=code,z=price,tlong=str(int((now-dt.timedelta(seconds=offset)).timestamp()*1000)))
        channels=["tse_"+str(n)+".tw" for n in range(1000,1008)]
        r=mis.decode_quotes({"msgArray":[row("1000"),row("1001",61),row("1002",86401),row("1003",1,"-"),row("1004",-1),
                                    row("1005"),row("1005"),row("9999"),{"c":"1006"},None]},channels,now)
        self.assertEqual([x["code"] for x in r["rows"]],["1000"])
        self.assertEqual(r["diagnostics"]["requested_identities_missing"],2)
        self.assertEqual(r["diagnostics"]["reasons"],dict(different_trade_date=1,duplicate_identity=2,fresh=1,future_trade=1,
            malformed_identity=2,missing_trade_price=1,stale_trade=1,unrequested_identity=1))
        self.assertEqual(r["diagnostics"]["stale_age_bands"],{"over_60_to_120s":1})
        self.assertEqual(mis.decode_quotes({},channels,now)["diagnostics"]["reasons"],{"missing_response_rows":1})

    def test_retry_zero_then_fresh_never_blends_requests(self):
        empty={"as_of":self.now.isoformat(),"rows":[],"fresh":0,"diagnostics":{"returned_rows":0}}
        partial=self.quotes(self.now,102)
        partial["rows"]=partial["rows"][:8]
        full=self.quotes(self.now,102)
        fetch=MagicMock(side_effect=[empty,partial,full]); sleep=MagicMock()
        state,ok,diag=i.capture_with_retry(i.empty(),self.snap,self.ref,self.wl,clock=lambda:self.now,fetch=fetch,sleep=sleep,minimum=30)
        self.assertTrue(ok)
        self.assertEqual(fetch.call_count,2)
        sleep.assert_called_once_with(5)
        self.assertEqual([x["state"] for x in diag],["no_fresh_usable","recorded"])
        self.assertEqual(len(state["sessions"][0]["frames"][0]["marks"]),8)
        self.assertEqual(state["sessions"][0]["frames"][0]["plan"]["state"],"observe_incomplete")
        fetch=MagicMock(return_value=empty);sleep=MagicMock()
        state,ok,diag=i.capture_with_retry(i.empty(),self.snap,self.ref,self.wl,clock=lambda:self.now,fetch=fetch,sleep=sleep,minimum=30)
        self.assertFalse(ok);self.assertEqual(state,i.empty());self.assertEqual(fetch.call_count,3);self.assertEqual(sleep.call_count,2)
        self.assertEqual([x["new_marks"] for x in diag],[0,0,0])

    def test_retry_transient_transport_and_security_rejection(self):
        import urllib.error
        fetch=MagicMock(side_effect=[urllib.error.URLError("test"),self.quotes(self.now,102)])
        s,ok,diag=i.capture_with_retry(i.empty(),self.snap,self.ref,self.wl,clock=lambda:self.now,fetch=fetch,sleep=MagicMock(),minimum=30)
        self.assertTrue(ok)
        self.assertEqual(diag[0]["state"],"transport_unavailable")
        with self.assertRaises(ValueError):
            i.capture_with_retry(i.empty(),self.snap,self.ref,self.wl,clock=lambda:self.now,fetch=MagicMock(side_effect=ValueError("Unexpected quote destination")),sleep=MagicMock(),minimum=30)

    def test_bounded_window_reaches_unchanged_threshold_from_partial_receipts(self):
        at=[self.now]
        codes=list(self.wl["rows"])
        requests=[]
        def fetch(channels):
            requests.append(channels)
            at[0]+=dt.timedelta(seconds=1)
            q=self.quotes(at[0],102)
            wanted=set(codes[:3] if len(requests)==1 else codes[3:16])
            q["rows"]=[r for r in q["rows"] if r["code"] in wanted and "tse_"+r["code"]+".tw" in channels]
            return q
        def sleep(seconds): at[0]+=dt.timedelta(seconds=seconds)
        s,ok,diag=i.capture_bounded_window(i.empty(),self.snap,self.ref,self.wl,clock=lambda:at[0],fetch=fetch,sleep=sleep,minimum=30)
        self.assertTrue(ok)
        self.assertEqual(len(requests),3)
        self.assertEqual(len(requests[1]),10)
        self.assertLessEqual(len(requests[2]),10)
        frame=s["sessions"][0]["frames"][0]
        self.assertEqual(len(frame["marks"]),16)
        self.assertEqual(frame["plan"]["state"],"research_plan")
        self.assertEqual(diag[-1]["min_marks"],16)
        self.assertEqual(diag[-1]["receipts"],3)
        self.assertEqual(frame["marks"],i.window_marks(frame["capture_window"],self.wl,at[0]))
        self.assertEqual(len(frame["capture_window"]["attempts"][0]["marks"]),3)
        self.assertEqual(sum(len(x["marks"]) for x in frame["capture_window"]["attempts"][1:]),13)
        frame["marks"][codes[0]]["price"]=999
        with self.assertRaises(ValueError): i.validate(s,at[0])

    def test_window_expired_quotes_not_counted_and_hard_limit(self):
        at=[self.now]
        codes=list(self.wl["rows"])
        calls=[]
        def fetch(channels):
            calls.append(channels)
            at[0]+=dt.timedelta(seconds=1)
            q=self.quotes(at[0],102,offset=59 if len(calls)==1 else 1)
            wanted=set(codes[:3] if len(calls)==1 else codes[3:16])
            q["rows"]=[r for r in q["rows"] if r["code"] in wanted and "tse_"+r["code"]+".tw" in channels]
            return q
        def sleep(seconds): at[0]+=dt.timedelta(seconds=seconds)
        s,ok,diag=i.capture_bounded_window(i.empty(),self.snap,self.ref,self.wl,clock=lambda:at[0],fetch=fetch,sleep=sleep,minimum=30)
        self.assertTrue(ok)
        self.assertLessEqual(len(calls),i.WINDOW_MAX_ATTEMPTS)
        frame=s["sessions"][0]["frames"][0]
        self.assertEqual(len(frame["marks"]),13)
        self.assertEqual(frame["plan"]["state"],"observe_incomplete")
        self.assertTrue(set(codes[:3]).isdisjoint(frame["marks"]))
        self.assertLessEqual(diag[-1]["elapsed_seconds"],i.WINDOW_MAX_SECONDS)
        self.assertEqual(frame["plan"]["picks"],[])
        self.assertEqual(diag[-1]["distinct_receipt_marks"],16)
        self.assertEqual(diag[-1]["expired_or_conflicted_at_decision"],3)

    def test_slow_success_does_not_double_wait_or_expire_valid_receipts(self):
        # Synthetic (not a live observation): two slow six-second responses.
        # The first has valid, already 52s-old trade timestamps. Waiting five
        # more seconds after success would lose them before the second receipt.
        at=[self.now]; calls=[]; waits=[]
        def fetch(channels):
            calls.append((at[0],channels))
            at[0]+=dt.timedelta(seconds=6)
            q=self.quotes(at[0],102,offset=52 if len(calls)==1 else 1)
            q["rows"]=[r for r in q["rows"] if "tse_"+r["code"]+".tw" in channels][:8]
            return q
        def sleep(seconds):
            waits.append(seconds);at[0]+=dt.timedelta(seconds=seconds)
        s,ok,diag=i.capture_bounded_window(i.empty(),self.snap,self.ref,self.wl,
            clock=lambda:at[0],fetch=fetch,sleep=sleep,minimum=30)
        self.assertTrue(ok)
        self.assertEqual(len(calls),2)
        self.assertEqual((calls[1][0]-calls[0][0]).total_seconds(),6)
        self.assertEqual(waits,[])
        self.assertEqual(diag[-1]["window_marks"],16)
        self.assertEqual(diag[-1]["distinct_receipt_marks"],16)
        self.assertEqual(diag[-1]["expired_or_conflicted_at_decision"],0)
        self.assertEqual(diag[-1]["elapsed_seconds"],12)
        frame=s["sessions"][0]["frames"][0]
        self.assertEqual(frame["plan"]["state"],"research_plan")
        self.assertEqual(i.report(s,at[0])["completed_proxy_trials"],0)
        self.assertFalse(i.report(s,at[0])["real_orders"])

    def test_window_conflicting_trade_and_strict_receipt_replay(self):
        now=self.now
        code=next(iter(self.wl["rows"]))
        stamp=now.isoformat()
        a=dict(received_at=(now+dt.timedelta(seconds=1)).isoformat(),requested=[code],marks={code:dict(quote_time=stamp,price=102)})
        b=dict(received_at=(now+dt.timedelta(seconds=2)).isoformat(),requested=[code],marks={code:dict(quote_time=stamp,price=103)})
        w=dict(rule=i.WINDOW_RULE,source=mis.SOURCE,started_at=stamp,attempts=[a,b])
        self.assertEqual(i.window_marks(w,self.wl,now+dt.timedelta(seconds=3)),{})
        b["marks"][code]["price"]=102
        self.assertEqual(i.window_marks(w,self.wl,now+dt.timedelta(seconds=3))[code]["price"],102)
        b["received_at"]=(now+dt.timedelta(seconds=4)).isoformat()
        with self.assertRaises(ValueError): i.window_marks(w,self.wl,now+dt.timedelta(seconds=3))
        b["received_at"]=(now+dt.timedelta(seconds=2)).isoformat()
        with self.assertRaises(ValueError): i.window_marks(w,self.wl,now+dt.timedelta(seconds=41))
        with self.assertRaises(ValueError): i.window_marks(w,self.wl,now+dt.timedelta(seconds=3),previous=now)

    def test_window_preserves_historical_frame_and_cannot_reuse_prior_trade(self):
        s,ok=self.step(i.empty(),self.now,102)
        self.assertTrue(ok)
        first=i.close.canonical(s["sessions"][0]["frames"][0])
        at=[self.now+dt.timedelta(seconds=10)]
        def fetch(channels):
            at[0]+=dt.timedelta(seconds=1)
            q=self.quotes(at[0],102,offset=15)
            q["rows"]=q["rows"][:1]
            return q
        def sleep(seconds): at[0]+=dt.timedelta(seconds=seconds)
        # At least one new trade must follow the former decision, not merely
        # be present in a later HTTP receipt. The first request's mark is old.
        updated,ok,diag=i.capture_bounded_window(s,self.snap,self.ref,self.wl,clock=lambda:at[0],fetch=fetch,sleep=sleep,minimum=30)
        self.assertTrue(ok)
        self.assertEqual(i.close.canonical(updated["sessions"][0]["frames"][0]),first)
        self.assertEqual(diag[0]["valid_marks"],0)
        self.assertTrue(all(i.close.timestamp(q["quote_time"])>self.now for q in updated["sessions"][0]["frames"][-1]["marks"].values()))
        at[0]+=dt.timedelta(seconds=30)
        newer,ok,_=i.capture_bounded_window(updated,self.snap,self.ref,self.wl,clock=lambda:at[0],fetch=fetch,sleep=sleep,minimum=30)
        self.assertTrue(ok)
        self.assertEqual(i.close.canonical(newer["sessions"][0]["frames"][0]),first)
        del newer["sessions"][0]["frames"][-1]["capture_window"]
        with self.assertRaises(ValueError): i.validate(newer,at[0])

    def test_window_overrun_never_commits_partial_old_snapshot(self):
        at=[self.now]
        calls=[]
        def fetch(channels):
            calls.append(channels)
            at[0]+=dt.timedelta(seconds=1 if len(calls)==1 else 41)
            q=self.quotes(at[0],102)
            q["rows"]=q["rows"][:3]
            return q
        def sleep(seconds): at[0]+=dt.timedelta(seconds=seconds)
        s,ok,diag=i.capture_bounded_window(i.empty(),self.snap,self.ref,self.wl,clock=lambda:at[0],fetch=fetch,sleep=sleep,minimum=30)
        self.assertFalse(ok)
        self.assertEqual(s,i.empty())
        self.assertEqual(diag[-1]["state"],"window_expired")

    def test_window_transport_fallback_rotates_all_fixed_identities(self):
        import urllib.error
        at=[self.now]
        requests=[]
        def fetch(channels):
            requests.append(channels)
            at[0]+=dt.timedelta(seconds=1)
            if len(requests)==1:
                raise urllib.error.URLError("test")
            return {"as_of":at[0].isoformat(),"rows":[],"fresh":0}
        def sleep(seconds): at[0]+=dt.timedelta(seconds=seconds)
        s,ok,diag=i.capture_bounded_window(i.empty(),self.snap,self.ref,self.wl,clock=lambda:at[0],fetch=fetch,sleep=sleep,minimum=30)
        self.assertFalse(ok)
        self.assertEqual(s,i.empty())
        self.assertEqual(len(requests[0]),20)
        self.assertEqual(len(requests[1]),10)
        self.assertEqual(len(requests[2]),10)
        self.assertTrue(set(requests[1]).isdisjoint(requests[2]))
        self.assertEqual(set(requests[0]),set(requests[1])|set(requests[2]))
        self.assertLessEqual(len(requests),5)
        self.assertEqual(diag[0]["state"],"transport_unavailable")
        self.assertEqual(diag[1]["batch_mode"],"rotating_subset")
        self.assertEqual(diag[1]["request_elapsed_seconds"],1)

    def test_acquisition_priority_rotates_across_actual_failed_windows(self):
        import urllib.error
        state=i.empty();at=[self.now];first_subsets=[];offsets=[]
        for _ in range(3):
            requests=[]
            def fetch(channels):
                requests.append(channels)
                at[0]+=dt.timedelta(seconds=1)
                raise urllib.error.URLError("fixture")
            def wait(seconds):at[0]+=dt.timedelta(seconds=seconds)
            state,ok,diag=i.capture_bounded_window(state,self.snap,self.ref,self.wl,
                clock=lambda:at[0],fetch=fetch,sleep=wait,minimum=30)
            self.assertFalse(ok)
            self.assertLessEqual(len(requests),5)
            self.assertEqual(state["sessions"],[])
            self.assertEqual(diag[-1]["window_marks"],0)
            self.assertEqual(diag[-1]["min_marks"],16)
            first_subsets.append(set(next(q for q in requests if len(q)<20)))
            offsets.append(diag[0]["request_rotation_offset"])
            state,changed=i.record_capture_check(state,self.wl,diag,ok,at[0])
            self.assertTrue(changed)
            at[0]+=dt.timedelta(seconds=75)
        self.assertEqual(offsets,[0,7,14])
        self.assertEqual(len(set.union(*first_subsets)),20)
        self.assertEqual(len(state["capture_checks"]),3)
        self.assertEqual(i.report(state,at[0])["completed_proxy_trials"],0)
        self.assertFalse(i.report(state,at[0])["real_orders"])
        # A different day restarts this rotation, and present/future checks
        # cannot affect a request that has already started.
        later_day=self.now+dt.timedelta(days=1)
        order,offset=i.acquisition_order(self.wl,state["capture_checks"],later_day)
        self.assertEqual((order,offset),(sorted(self.wl["rows"]),0))
        self.assertEqual(i.acquisition_order(self.wl,state["capture_checks"],self.now)[1],0)
        self.assertEqual(i.acquisition_order(self.wl,[],self.now)[0],sorted(self.wl["rows"]))
        self.assertEqual(len(self.wl["rows"]),20)

    def test_prospective_transport_stress_uses_smaller_followup_only(self):
        at=[self.now]; state=i.empty()
        # Five earlier actual-in-fixture acquisition checks, no quote frames.
        for _ in range(5):
            def failed(channels):
                at[0]+=dt.timedelta(seconds=1)
                raise TimeoutError("fixture")
            def wait(seconds):at[0]+=dt.timedelta(seconds=seconds)
            state,changed,diag=i.capture_bounded_window(state,self.snap,self.ref,self.wl,
                clock=lambda:at[0],fetch=failed,sleep=wait,minimum=30)
            self.assertFalse(changed)
            state,recorded=i.record_capture_check(state,self.wl,diag,changed,at[0])
            self.assertTrue(recorded)
            at[0]+=dt.timedelta(seconds=75)
        self.assertEqual(i.recovery_batch(self.wl,state["capture_checks"],at[0]),8)
        self.assertEqual(i.recovery_batch(self.wl,state["capture_checks"],self.now),10)
        self.assertEqual(i.recovery_batch(self.wl,state["capture_checks"][:4],at[0]),10)
        calls=[]
        def fetch(channels):
            calls.append((at[0],channels))
            at[0]+=dt.timedelta(seconds=1)
            if len(calls)==1:
                raise TimeoutError("fixture")
            q=self.quotes(at[0],102)
            q["rows"]=[r for r in q["rows"] if "tse_"+r["code"]+".tw" in channels]
            return q
        result,changed,diag=i.capture_bounded_window(state,self.snap,self.ref,self.wl,
            clock=lambda:at[0],fetch=fetch,sleep=wait,minimum=30)
        self.assertTrue(changed)
        self.assertEqual(len(calls[0][1]),20 if diag[0]["opening_policy"]["mode"]=="full_first" else 10)
        self.assertEqual(diag[0]["initial_followup_batch_size"],8)
        self.assertEqual([len(ch) for _,ch in calls[1:]],[8,8])
        self.assertTrue(set(calls[1][1]).isdisjoint(calls[2][1]))
        self.assertTrue(all((b[0]-a[0]).total_seconds()>=5 for a,b in zip(calls,calls[1:])))
        self.assertEqual(diag[-1]["window_marks"],16)
        self.assertLessEqual(diag[-1]["elapsed_seconds"],40)
        result,recorded=i.record_capture_check(result,self.wl,diag,changed,at[0])
        self.assertTrue(recorded)
        self.assertEqual(i.report(result,at[0])["completed_proxy_trials"],0)
        self.assertFalse(i.report(result,at[0])["real_orders"])

    def test_slow_transport_recovery_preserves_started_spacing_and_full_gate(self):
        # Synthetic replay of the 12/29 three-timeout shape: no market data.
        # Timeouts consume the pacing interval; two recovered independent
        # eight-symbol replies can still achieve the full 16/20 threshold.
        at=[self.now]; calls=[]; waits=[]
        def fetch(channels):
            calls.append((at[0],channels))
            if len(calls)<=3:
                at[0]+=dt.timedelta(seconds=8)
                raise TimeoutError("fixture")
            at[0]+=dt.timedelta(seconds=1)
            q=self.quotes(at[0],102)
            q["rows"]=[r for r in q["rows"] if "tse_"+r["code"]+".tw" in channels]
            return q
        def sleep(seconds):
            waits.append(seconds);at[0]+=dt.timedelta(seconds=seconds)
        s,ok,diag=i.capture_bounded_window(i.empty(),self.snap,self.ref,self.wl,clock=lambda:at[0],fetch=fetch,sleep=sleep,minimum=30)
        self.assertTrue(ok)
        self.assertEqual([len(channel) for _,channel in calls],[20,10,8,8,8])
        self.assertTrue(set(calls[-2][1]).isdisjoint(calls[-1][1]))
        self.assertTrue(all((b[0]-a[0]).total_seconds()>=5 for a,b in zip(calls,calls[1:])))
        self.assertEqual(waits,[4])
        self.assertEqual([d["transport_reason"] for d in diag[:3]],["timeout"]*3)
        self.assertEqual(diag[-1]["window_marks"],16)
        self.assertLessEqual(diag[-1]["elapsed_seconds"],40)
        frame=s["sessions"][0]["frames"][0]
        self.assertEqual(len(frame["marks"]),16)
        self.assertEqual(frame["plan"]["state"],"research_plan")
        self.assertFalse(i.report(s,at[0])["real_orders"])
        self.assertEqual(i.report(s,at[0])["completed_proxy_trials"],0)

    def test_source_denial_and_retry_after_stop_without_more_requests(self):
        import urllib.error
        for status,headers,reason in ((429,{},"rate_limited"),(403,{},"source_refused"),
                                      (401,{},"source_refused"),(503,{"Retry-After":"60"},"server_directed_wait")):
            at=[self.now];requests=[];wait=MagicMock()
            def fetch(channels):
                requests.append(channels);at[0]+=dt.timedelta(seconds=1)
                raise urllib.error.HTTPError(mis.SOURCE,status,"fixture",headers,None)
            s,ok,diag=i.capture_bounded_window(i.empty(),self.snap,self.ref,self.wl,clock=lambda:at[0],fetch=fetch,sleep=wait,minimum=30)
            self.assertFalse(ok);self.assertEqual(s,i.empty())
            self.assertEqual(len(requests),1);wait.assert_not_called()
            self.assertEqual(diag[0]["transport_reason"],reason)
            self.assertTrue(diag[0]["transport_stop"])
            self.assertEqual(diag[-1]["state"],"no_fresh_window_marks")
            check,changed=i.record_capture_check(s,self.wl,diag,ok,at[0])
            self.assertTrue(changed);self.assertEqual(check["capture_checks"][-1]["transport_failures"],1)
            self.assertEqual(check["sessions"],[])

    def test_fast_transport_failure_still_paces_request_starts(self):
        at=[self.now];calls=[];waits=[]
        def fetch(channels):
            calls.append(at[0]);at[0]+=dt.timedelta(seconds=1)
            raise TimeoutError("fixture")
        def wait(seconds):
            waits.append(seconds);at[0]+=dt.timedelta(seconds=seconds)
        s,ok,diag=i.capture_bounded_window(i.empty(),self.snap,self.ref,self.wl,clock=lambda:at[0],fetch=fetch,sleep=wait,minimum=30)
        self.assertFalse(ok);self.assertEqual(s,i.empty())
        self.assertEqual(len(calls),5);self.assertEqual(waits,[4]*4)
        self.assertGreaterEqual(min((b-a).total_seconds() for a,b in zip(calls,calls[1:])),5)
        self.assertEqual(diag[-1]["window_marks"],0)

    def test_bounded_burst_identity_cache_never_caches_quotes_or_uses_old_day(self):
        import copy
        at=[self.now]; calls=[]
        def fetch():
            calls.append(at[0])
            ref=copy.deepcopy(self.ref);ref["retrieved_at"]=at[0].isoformat()
            return ref
        cache=i.BurstIdentityReference(clock=lambda:at[0],fetch=fetch,minimum=30)
        first=cache.get();self.assertEqual(len(calls),1)
        at[0]+=dt.timedelta(seconds=75)
        self.assertIs(cache.get(),first);self.assertEqual(len(calls),1)
        at[0]=self.now+dt.timedelta(seconds=i.BURST_IDENTITY_MAX_AGE+1)
        second=cache.get();self.assertIsNot(second,first);self.assertEqual(len(calls),2)
        at[0]+=dt.timedelta(days=1)
        self.assertIsNot(cache.get(),second);self.assertEqual(len(calls),3)
        at[0]-=dt.timedelta(seconds=1)
        with self.assertRaisesRegex(ValueError,"clock rollback"): cache.get()
        self.assertEqual(len(calls),3)

    def test_identity_cache_revalidates_and_rejects_stale_initial_fetch(self):
        import copy
        at=[self.now]; ref=copy.deepcopy(self.ref)
        cache=i.BurstIdentityReference(clock=lambda:at[0],fetch=lambda:ref,minimum=30)
        cache.get()
        ref["scope"]="invalid"
        with self.assertRaises(ValueError): cache.get()
        old=copy.deepcopy(self.ref)
        old["retrieved_at"]=(self.now-dt.timedelta(seconds=i.BURST_IDENTITY_MAX_AGE+1)).isoformat()
        with self.assertRaisesRegex(ValueError,"not freshly retrieved"):
            i.BurstIdentityReference(clock=lambda:self.now,fetch=lambda:old,minimum=30).get()

    def test_quote_short_timeout_preserves_destination_gate(self):
        q=MagicMock()
        q.__enter__.return_value=q
        q.geturl.return_value=mis.SOURCE
        q.read.return_value=b'{"msgArray":[]}'
        with patch("urllib.request.urlopen",return_value=q) as u:
            mis.fetch_quotes(["tse_2330.tw"],timeout=6)
            self.assertEqual(u.call_args.kwargs["timeout"],6)
        with self.assertRaises(ValueError): mis.fetch_quotes(["tse_2330.tw"],timeout=16)

    def quote_response(self, *, status=200, headers=None, raw=b'{"msgArray":[]}', will_close=False):
        response=MagicMock()
        response.status=status
        response.headers={} if headers is None else headers
        response.read.return_value=raw
        response.will_close=will_close
        return response

    def test_bounded_transport_reuses_only_tls_and_decodes_each_response(self):
        import json, ssl
        from urllib.parse import urlsplit,parse_qs
        # Synthetic payloads with distinct prices; never real market evidence.
        now=self.now
        class FixedTime(dt.datetime):
            @classmethod
            def now(cls,tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)
        row=dict(ex="tse",c="2330",tlong=str(int(now.timestamp()*1000)),z="100")
        a=self.quote_response(raw=json.dumps({"msgArray":[row]}).encode())
        b=self.quote_response(raw=json.dumps({"msgArray":[dict(row,z="101")]}).encode())
        conn=MagicMock();conn.sock=object();conn.getresponse.side_effect=[a,b]
        with patch.object(mis.urllib.request,"getproxies",return_value={}), \
             patch.object(mis.http.client,"HTTPSConnection",return_value=conn) as create, \
             patch.object(mis.dt,"datetime",FixedTime):
            with mis.QuoteWindowTransport(timeout=6) as client:
                first=client.fetch(["tse_2330.tw"])
                second=client.fetch(["tse_2330.tw"])
                self.assertEqual(first["rows"][0]["price"],100)
                self.assertEqual(second["rows"][0]["price"],101)
                self.assertFalse(first["diagnostics"]["connection_reused"])
                self.assertTrue(second["diagnostics"]["connection_reused"])
                self.assertEqual(conn.request.call_count,2)
                self.assertEqual(create.call_count,1)
                self.assertEqual(create.call_args.args,(mis.HOST,443))
                self.assertEqual(create.call_args.kwargs["timeout"],6)
                context=create.call_args.kwargs["context"]
                self.assertTrue(context.check_hostname)
                self.assertEqual(context.verify_mode,ssl.CERT_REQUIRED)
                targets=[x.args[1] for x in conn.request.call_args_list]
                self.assertTrue(all(urlsplit(x).path==mis.PATH and not urlsplit(x).netloc for x in targets))
                self.assertNotEqual(parse_qs(urlsplit(targets[0]).query)["_"],parse_qs(urlsplit(targets[1]).query)["_"])
                self.assertEqual(conn.close.call_count,0)
            conn.close.assert_called_once()
            with self.assertRaises(ValueError):client.fetch(["tse_2330.tw"])

    def test_bounded_transport_server_close_and_transport_failure_no_internal_retry(self):
        import urllib.error
        a=MagicMock();a.sock=object();a.getresponse.return_value=self.quote_response(will_close=True)
        b=MagicMock();b.sock=object();b.getresponse.side_effect=mis.http.client.RemoteDisconnected("fixture")
        c=MagicMock();c.sock=object();c.getresponse.return_value=self.quote_response()
        with patch.object(mis.urllib.request,"getproxies",return_value={}), \
             patch.object(mis.http.client,"HTTPSConnection",side_effect=[a,b,c]) as create:
            with mis.QuoteWindowTransport() as client:
                client.fetch(["tse_2330.tw"]);a.close.assert_called_once()
                with self.assertRaises(urllib.error.URLError):client.fetch(["tse_2330.tw"])
                self.assertEqual(create.call_count,2)
                self.assertEqual(b.request.call_count,1);b.close.assert_called_once()
                client.fetch(["tse_2330.tw"])
                self.assertEqual(create.call_count,3)
                self.assertEqual(c.request.call_count,1)
                self.assertEqual(client.attempts,3)

    def test_bounded_transport_source_denial_and_retry_after_halt(self):
        import urllib.error
        for status,headers in ((401,{}),(403,{}),(429,{}),(302,{"Location":"https://example.invalid/"}),(503,{"Retry-After":"60"}),(200,{"Retry-After":"60"})):
            conn=MagicMock();conn.sock=object();response=self.quote_response(status=status,headers=headers);conn.getresponse.return_value=response
            with patch.object(mis.urllib.request,"getproxies",return_value={}), \
                 patch.object(mis.http.client,"HTTPSConnection",return_value=conn) as create:
                with mis.QuoteWindowTransport() as client:
                    with self.assertRaises(urllib.error.HTTPError):client.fetch(["tse_2330.tw"])
                    response.read.assert_not_called()
                    self.assertTrue(client.halted)
                    with self.assertRaises(ValueError):client.fetch(["tse_2330.tw"])
                    self.assertEqual(conn.request.call_count,1)
                    self.assertEqual(create.call_count,1)

    def test_bounded_transport_respects_https_proxy_and_no_redirect(self):
        response=self.quote_response()
        response.__enter__.return_value=response
        opener=MagicMock()
        def open_req(req,timeout):
            self.assertEqual(timeout,6)
            self.assertTrue(req.full_url.startswith(mis.SOURCE+"?"))
            response.geturl.return_value=req.full_url
            return response
        opener.open.side_effect=open_req
        with patch.object(mis.urllib.request,"getproxies",return_value={"https":"http://proxy.example"}), \
             patch.object(mis.urllib.request,"proxy_bypass",return_value=False), \
             patch.object(mis.urllib.request,"build_opener",return_value=opener) as build, \
             patch.object(mis.http.client,"HTTPSConnection") as direct:
            with mis.QuoteWindowTransport(timeout=6) as client:
                result=client.fetch(["tse_2330.tw"])
                self.assertEqual(result["diagnostics"]["connection_mode"],"proxy")
                self.assertFalse(result["diagnostics"]["connection_reused"])
                self.assertIsInstance(build.call_args.args[0],mis.NoQuoteRedirect)
                self.assertIsNone(build.call_args.args[0].redirect_request(None,None,302,None,None,"https://example.invalid/"))
            direct.assert_not_called()

    def test_bounded_transport_hard_cap_oversize_and_tls_failure(self):
        import ssl
        conn=MagicMock();conn.sock=object();conn.getresponse.side_effect=[self.quote_response() for _ in range(5)]
        with patch.object(mis.urllib.request,"getproxies",return_value={}), \
             patch.object(mis.http.client,"HTTPSConnection",return_value=conn):
            with mis.QuoteWindowTransport() as client:
                for _ in range(5):client.fetch(["tse_2330.tw"])
                with self.assertRaises(ValueError):client.fetch(["tse_2330.tw"])
                self.assertEqual(conn.request.call_count,5)
        conn=MagicMock();conn.getresponse.return_value=self.quote_response(raw=b"0"*(mis.MAX_RESPONSE_BYTES+1))
        with patch.object(mis.urllib.request,"getproxies",return_value={}), \
             patch.object(mis.http.client,"HTTPSConnection",return_value=conn):
            with mis.QuoteWindowTransport() as client:
                with self.assertRaisesRegex(ValueError,"Oversized"):client.fetch(["tse_2330.tw"])
                conn.close.assert_called_once()
        conn=MagicMock();conn.request.side_effect=ssl.SSLCertVerificationError("fixture")
        with patch.object(mis.urllib.request,"getproxies",return_value={}), \
             patch.object(mis.http.client,"HTTPSConnection",return_value=conn):
            with mis.QuoteWindowTransport() as client:
                with self.assertRaisesRegex(ValueError,"TLS"):client.fetch(["tse_2330.tw"])
                self.assertTrue(client.halted)
                with self.assertRaises(ValueError):client.fetch(["tse_2330.tw"])
                self.assertEqual(conn.request.call_count,1)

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
