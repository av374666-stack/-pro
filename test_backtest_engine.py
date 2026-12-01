import unittest
from scripts.backtest_engine import simulate

class BacktestTests(unittest.TestCase):
    def test_dividend_payment(self):
        rows=[dict(date=d,close=100) for d in ("2024-01-02","2024-01-03","2024-01-05")]
        events=[dict(date="2024-01-03",type="cash_dividend",value=10,payment_date="2024-01-05")]
        r=simulate(rows,events,1000,fee=0,tax=0)
        self.assertEqual(r["dividends"],100)
        self.assertEqual(r["trades"][-1]["date"],"2024-01-05")
        self.assertEqual(r["final"],1100)
    def test_split(self):
        r=simulate([dict(date="2024-01-02",close=100),dict(date="2024-01-03",close=50)],[dict(date="2024-01-03",type="split",value=2)],1000,fee=0,tax=0)
        self.assertEqual(r["final"],1000)
    def test_tax(self):
        r=simulate([dict(date="2024-01-02",close=100)],[],1000,fee=0,tax=.001)
        self.assertAlmostEqual(r["final"],999)
    def test_missing_price(self):
        with self.assertRaises(ValueError):
            simulate([dict(date="2024-01-02",close=0)],[],1000)
if __name__=="__main__": unittest.main()
