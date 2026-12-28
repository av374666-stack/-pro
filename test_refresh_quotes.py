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
if __name__=="__main__": unittest.main()
