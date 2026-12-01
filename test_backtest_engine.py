import unittest
from scripts.backtest_engine import simulate, simulate_portfolio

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
    def test_portfolio(self):
        rows=[dict(date=d,close=100) for d in ("2019-01-02","2024-01-02")]
        assets=[dict(code=c,type=t,weight=.5,rows=rows,events=[],tax=0) for c,t in (("TEST1","stock"),("TEST2","etf"))]
        r=simulate_portfolio(assets,1000,5,fee=0)
        self.assertEqual(r["final"],1000)
        self.assertEqual(len(r["trades"]),2)
        with self.assertRaises(ValueError):
            simulate_portfolio(assets,1000,10,fee=0)
        assets[1]["weight"]=.6
        with self.assertRaises(ValueError):
            simulate_portfolio(assets,1000,5,fee=0)
if __name__=="__main__": unittest.main()
