import unittest
from refresh_quotes import normalize, attach_previous
class TestQuotes(unittest.TestCase):
    def test_twse(self):
        rows=[dict(Code=str(i),Name="測試",ClosingPrice="1,234.5",Date="1151130") for i in range(100)]
        r=normalize("TWSE",rows)
        self.assertEqual(r[0]["close"],"1234.5")
        self.assertEqual(r[0]["date"],"2026-11-30")
    def test_tpex(self):
        rows=[dict(SecuritiesCompanyCode=str(i),CompanyName="測試",Close="12.5") for i in range(100)]
        self.assertEqual(len(normalize("TPEx",rows)),100)
    def test_empty(self):
        with self.assertRaises(ValueError): normalize("TWSE",[])
    def test_schema(self):
        with self.assertRaises(ValueError): normalize("TPEx",[{}])
    def test_previous_session(self):
        rows=[dict(market="TWSE",code="2330",date="2026-11-30",close="110")]
        calls=[]
        def loader(market,day):
            calls.append(day.isoformat())
            return {"2330":"100"},"official-test-source"
        attach_previous(rows,loader)
        self.assertEqual(calls,["2026-11-27"])
        self.assertEqual(rows[0]["previous_close"],"100")
        self.assertEqual(rows[0]["previous_date"],"2026-11-27")
    def test_missing_session(self):
        rows=[dict(market="TPEx",code="1234",date="2026-11-30",close="110")]
        def loader(market,day):
            if day.day==27: return {},"test"
            return {"1234":"105"},"test"
        attach_previous(rows,loader)
        self.assertEqual(rows[0]["previous_date"],"2026-11-26")
    def test_twse_preopen_recovers_only_listed_baseline_and_preserves_other_venue(self):
        import datetime as dt
        from refresh_quotes import twse_preopen_repair,SOURCES
        from test_listed_autopilot import fixture
        from scripts.listed_universe import TZ
        prices={str(k):100. for k in range(1000,1120)}
        old,ref,_=fixture(dt.date(2026,12,24),dt.date(2026,12,23),prices,prices)
        at=dt.datetime(2026,12,29,8,15,tzinfo=TZ);ref["retrieved_at"]=at.isoformat()
        calls=[]
        def fetch(url):
            calls.append(url)
            return [dict(Code=k,Name="Fixture"+k,ClosingPrice="101",Date="1151228") for k in prices]
        def history(market,day):
            self.assertEqual(market,"TWSE")
            return (prices if day==dt.date(2026,12,24) else {}),"https://www.twse.com.tw/daily"
        repaired,changed,reason=twse_preopen_repair(old,ref,at,fetcher=fetch,loader=history,minimum=30)
        self.assertTrue(changed);self.assertEqual(reason,"repaired")
        self.assertEqual(calls,[SOURCES["TWSE"]])
        self.assertEqual([r for r in repaired["rows"] if r["market"]=="TPEx"],[r for r in old["rows"] if r["market"]=="TPEx"])
        self.assertEqual(repaired["status"]["TPEx"],old["status"]["TPEx"])
        self.assertEqual({r["date"] for r in repaired["rows"] if r["market"]=="TWSE"},{"2026-12-28"})
        self.assertEqual({r["previous_date"] for r in repaired["rows"] if r["market"]=="TWSE"},{"2026-12-24"})
        self.assertEqual(twse_preopen_repair(repaired,ref,at,fetcher=fetch,loader=history,minimum=30),(repaired,False,"already_ready"))
        self.assertEqual(len(calls),1)
        self.assertEqual(twse_preopen_repair(old,ref,at.replace(hour=10),fetcher=fetch,loader=history,minimum=30),(old,False,"outside_preparation"))
        with self.assertRaises(ValueError):
            twse_preopen_repair(old,ref,at,fetcher=lambda url:[dict(Code=k,Name="Fixture"+k,ClosingPrice="101",Date="1151229") for k in prices],loader=history,minimum=30)
        with self.assertRaises(ValueError):
            twse_preopen_repair(old,ref,at,fetcher=fetch,loader=lambda m,d:({},"https://www.twse.com.tw/daily"),minimum=30)
        self.assertEqual(old["rows"][0]["date"],"2026-12-24")
        # Same-day official close after 14:30 is a completed reference only.
        later=dt.datetime(2026,12,28,15,tzinfo=TZ);ref["retrieved_at"]=later.isoformat()
        after,ok,_=twse_preopen_repair(old,ref,later,fetcher=fetch,loader=history,minimum=30,allow_after_close=True)
        self.assertTrue(ok);self.assertEqual(after["rows"][0]["date"],"2026-12-28")

    def dated_fixture(self):
        import datetime as dt
        from test_listed_autopilot import fixture
        from scripts.listed_universe import TZ
        from refresh_quotes import SOURCES,twse_report_url
        prices={str(k):100. for k in range(1000,1120)}
        old,ref,_=fixture(dt.date(2026,12,24),dt.date(2026,12,23),prices,prices)
        # Nonordinary TWSE data must be preserved, even if the report has it.
        old["rows"].append(dict(old["rows"][0],code="0050",name="ETF",close="50"))
        at=dt.datetime(2026,12,29,8,15,tzinfo=TZ)
        ref["retrieved_at"]=at.isoformat()
        day=dt.date(2026,12,28)
        payload={"date":"20261228","stat":"OK","tables":[{"title":"115年12月28日 每日收盤行情(全部)",
                 "fields":["證券代號","證券名稱","成交筆數","收盤價"],
                 "data":[[k,"Fixture"+k,"1,000","101"] for k in prices]+[["0050","ETF","1,000","99"]]}]}
        primary=[dict(Code=k,Name="Fixture"+k,ClosingPrice="100",Date="1151224") for k in prices]
        calls=[]
        def fetcher(url):
            calls.append(url)
            return primary if url==SOURCES["TWSE"] else payload if url==twse_report_url(day) else None
        def history(market,day):
            self.assertEqual(market,"TWSE")
            return (prices if day==dt.date(2026,12,24) else {}),twse_report_url(day)
        return old,ref,at,payload,primary,fetcher,history,calls

    def test_stale_primary_exact_dated_fallback_and_preservation(self):
        from refresh_quotes import twse_preopen_repair,SOURCES,twse_report_url
        from scripts import listed_autopilot as close
        old,ref,at,_,_,fetcher,history,calls=self.dated_fixture()
        result,changed,reason=twse_preopen_repair(old,ref,at,fetcher=fetcher,loader=history,minimum=30)
        self.assertTrue(changed);self.assertEqual(reason,"repaired_dated_report")
        source=twse_report_url(at.date().replace(day=28))
        self.assertEqual(calls,[SOURCES["TWSE"],source])
        self.assertEqual(result["status"]["TWSE"]["source"],source)
        self.assertEqual(result["status"]["TWSE"]["fallback_scope"],"listed_ordinary_only")
        keep=lambda s:[r for r in s["rows"] if r["market"]!="TWSE" or r["code"]=="0050"]
        self.assertEqual(keep(old),keep(result))
        self.assertEqual(result["status"]["TPEx"],old["status"]["TPEx"])
        d,rows,covered,total=close.market_view(result,ref,at,minimum=30)
        self.assertEqual((d,covered,total),("2026-12-28",120,120))
        self.assertEqual({r["previous_date"] for r in rows.values()},{"2026-12-24"})
        self.assertEqual(old["rows"][0]["date"],"2026-12-24")
        self.assertEqual(twse_preopen_repair(result,ref,at,fetcher=fetcher,loader=history,minimum=30),
                         (result,False,"dated_report_already_ready"))
        self.assertEqual(calls[-1],SOURCES["TWSE"])
        self.assertEqual(len(calls),3)
        # A same-day OpenAPI success can replace fallback provenance.
        def upgraded(url):
            self.assertEqual(url,SOURCES["TWSE"])
            return [dict(Code=k,Name="Fixture"+k,ClosingPrice="101",Date="1151228") for k in rows]
        upgraded_result,ok,why=twse_preopen_repair(result,ref,at,fetcher=upgraded,loader=history,minimum=30)
        self.assertTrue(ok);self.assertEqual(why,"repaired")
        self.assertNotIn("fallback_scope",upgraded_result["status"]["TWSE"])

    def test_dated_fallback_rejects_wrong_date_title_duplicates_sparse_and_no_previous(self):
        import copy
        from refresh_quotes import twse_preopen_repair,SOURCES
        old,ref,at,report,primary,_,history,_=self.dated_fixture()
        for mutate in (
            lambda p:p.update(date="20261224"),
            lambda p:p["tables"][0].update(title="115年12月24日 每日收盤行情"),
            lambda p:p["tables"][0]["data"].append(p["tables"][0]["data"][0]),
            lambda p:p["tables"][0].update(data=p["tables"][0]["data"][:50]),
            lambda p:p.update(stat="查無資料"),
            lambda p:p["tables"].append(p["tables"][0]),
        ):
            bad=copy.deepcopy(report);mutate(bad)
            with self.subTest(case=bad.get("date")):
                # On 12/29 the old 12/24 baseline has exceeded freshness;
                # no invalid report may manufacture an opening baseline.
                with self.assertRaises(ValueError):
                    twse_preopen_repair(old,ref,at,fetcher=lambda u:primary if u==SOURCES["TWSE"] else bad,loader=history,minimum=30)
        with self.assertRaises(ValueError):
            twse_preopen_repair(old,ref,at,fetcher=lambda u:primary if u==SOURCES["TWSE"] else report,
                               loader=lambda m,d:({},SOURCES["TWSE"]),minimum=30)

    def test_exact_dated_history_skips_only_explicit_no_data_and_checks_title(self):
        import datetime as dt
        from unittest.mock import patch
        from refresh_quotes import historical_close,twse_report_url
        _,_,_,payload,_,_,_,_=self.dated_fixture()
        day=dt.date(2026,12,28)
        with patch("refresh_quotes.fetch",return_value=payload):
            prices,source=historical_close("TWSE",day)
            self.assertEqual(prices["1000"],"101");self.assertEqual(source,twse_report_url(day))
        with patch("refresh_quotes.fetch",return_value={"stat":"很抱歉，沒有符合條件的資料!","date":""}):
            self.assertEqual(historical_close("TWSE",dt.date(2026,12,25))[0],{})
        with patch("refresh_quotes.fetch",return_value=payload):
            with self.assertRaises(ValueError): historical_close("TWSE",dt.date(2026,12,24))

    def test_primary_transport_failure_and_evening_repair_preserves_venues(self):
        import datetime as dt
        from refresh_quotes import twse_preopen_repair,repair_evening_candidate,SOURCES
        old,ref,_,report,_,_,history,_=self.dated_fixture()
        from scripts.listed_universe import TZ
        at=dt.datetime(2026,12,28,19,0,tzinfo=TZ);ref["retrieved_at"]=at.isoformat()
        def fetcher(url):
            if url==SOURCES["TWSE"]: raise TimeoutError("synthetic")
            return report
        result,ok,reason=twse_preopen_repair(old,ref,at,fetcher=fetcher,loader=history,minimum=30,allow_after_close=True)
        self.assertTrue(ok);self.assertEqual(reason,"repaired_dated_report")
        evening=repair_evening_candidate(old,{},at,verifier=lambda:ref,clock=lambda:at,fetcher=fetcher,loader=history,minimum=30)
        self.assertEqual(evening,result)
        bad=dict(old,status=dict(old["status"],TWSE={"ok":False,"cached":True}))
        again=repair_evening_candidate(bad,result,at,verifier=lambda:ref,clock=lambda:at,fetcher=fetcher,loader=history,minimum=30)
        self.assertEqual(again["status"]["TWSE"],result["status"]["TWSE"])
        self.assertEqual(again["status"]["TPEx"],old["status"]["TPEx"])
if __name__=="__main__": unittest.main()
