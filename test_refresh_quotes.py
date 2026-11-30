import unittest
from refresh_quotes import normalize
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
if __name__=="__main__": unittest.main()
