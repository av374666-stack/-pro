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
if __name__=="__main__": unittest.main()
