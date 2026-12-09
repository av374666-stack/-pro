"""Experimental paper execution only; no broker or personal holdings.
Caller must supply verified executable quotes and corporate-action handling.
"""
from decimal import Decimal, ROUND_HALF_UP
import datetime as dt
import unittest

def money(x):
    return x.quantize(Decimal("1"), rounding=ROUND_HALF_UP)

def simulate_round_trip(signal_at, buy_at, sell_at, buy_quote, sell_quote, shares, cash, *, fee="0.001425", tax="0.003", slippage="0.001", min_fee="20"):
    times = [dt.datetime.fromisoformat(x) for x in (signal_at,buy_at,sell_at)]
    if any(t.tzinfo is None for t in times) or not times[0] < times[1] < times[2]:
        raise ValueError("strict chronological execution required")
    if type(shares) is not int or shares <= 0:
        raise ValueError("positive integer shares required")
    b,s,c,f,t,l,m = map(lambda x: Decimal(str(x)), (buy_quote,sell_quote,cash,fee,tax,slippage,min_fee))
    if not all(x.is_finite() for x in (b,s,c,f,t,l,m)) or min(b,s)<=0 or min(c,f,t,l,m)<0 or max(f,t,l)>=1:
        raise ValueError("invalid execution inputs")
    gross_buy = money(b*(1+l)*shares)
    gross_sell = money(s*(1-l)*shares)
    buy_fee = max(m,money(gross_buy*f))
    sell_fee = max(m,money(gross_sell*f))
    sell_tax = money(gross_sell*t)
    debit = gross_buy+buy_fee
    if debit > c:
        raise ValueError("insufficient virtual cash")
    credit = gross_sell-sell_fee-sell_tax
    return {"mode":"paper_only","buy_debit":str(debit),"sell_credit":str(credit),"net_pnl":str(credit-debit),"ending_cash":str(c-debit+credit),"buy_fee":str(buy_fee),"sell_fee":str(sell_fee),"sell_tax":str(sell_tax),"corporate_actions":"not_included","settlement":"not_modeled"}

class Regression(unittest.TestCase):
    def test_costs(self):
        a=simulate_round_trip("2026-01-01T12:00:00+08:00","2026-01-02T09:00:00+08:00","2026-01-05T09:00:00+08:00",100,110,1000,200000)
        self.assertEqual(a["net_pnl"],"9160")
        self.assertEqual(a["ending_cash"],"209160")
        self.assertEqual(a["buy_debit"],"100243")
        self.assertEqual(a["sell_credit"],"109403")
    def test_no_lookahead(self):
        with self.assertRaises(ValueError):
            simulate_round_trip("2026-01-02T09:00:00+08:00","2026-01-02T09:00:00+08:00","2026-01-05T09:00:00+08:00",100,110,1000,200000)
    def test_insufficient_cash(self):
        with self.assertRaises(ValueError):
            simulate_round_trip("2026-01-01T12:00:00+08:00","2026-01-02T09:00:00+08:00","2026-01-05T09:00:00+08:00",100,110,1000,100000)
    def test_nonfinite_quote(self):
        with self.assertRaises(ValueError):
            simulate_round_trip("2026-01-01T12:00:00+08:00","2026-01-02T09:00:00+08:00","2026-01-05T09:00:00+08:00","NaN",110,1000,200000)
if __name__ == "__main__":
    unittest.main()
