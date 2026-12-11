"""Experimental paper execution only; no broker or personal holdings.
Caller must supply verified executable quotes and corporate-action handling.
"""
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import datetime as dt
import unittest

def money(x):
    return x.quantize(Decimal("1"), rounding=ROUND_HALF_UP)

def simulate_round_trip(signal_at, buy_at, sell_at, buy_quote, sell_quote, shares, cash, *, fee="0.001425", tax="0.003", slippage="0.001", min_fee="20"):
    try:
        times = [dt.datetime.fromisoformat(x) for x in (signal_at,buy_at,sell_at)]
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid execution timestamp") from exc
    if any(t.tzinfo is None for t in times) or not times[0] < times[1] < times[2]:
        raise ValueError("strict chronological execution required")
    if type(shares) is not int or shares <= 0:
        raise ValueError("positive integer shares required")
    try:
        b,s,c,f,t,l,m = map(lambda x: Decimal(str(x)), (buy_quote,sell_quote,cash,fee,tax,slippage,min_fee))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("invalid monetary input") from exc
    if not all(x.is_finite() for x in (b,s,c,f,t,l,m)) or min(b,s)<=0 or min(c,f,t,l,m)<0 or max(f,t,l)>=1:
        raise ValueError("invalid execution inputs")
    if c != money(c) or m != money(m):
        raise ValueError("cash and minimum fee must be whole TWD")
    gross_buy = money(b*(1+l)*shares)
    gross_sell = money(s*(1-l)*shares)
    if min(gross_buy, gross_sell) <= 0:
        raise ValueError("rounded execution notional must be positive")
    buy_fee = max(m,money(gross_buy*f))
    sell_fee = max(m,money(gross_sell*f))
    sell_tax = money(gross_sell*t)
    debit = gross_buy+buy_fee
    if debit > c:
        raise ValueError("insufficient virtual cash")
    credit = gross_sell-sell_fee-sell_tax
    if c-debit+credit < 0:
        raise ValueError("insufficient virtual cash for exit costs")
    return {"mode":"paper_only","buy_debit":str(debit),"sell_credit":str(credit),"net_pnl":str(credit-debit),"ending_cash":str(c-debit+credit),"buy_fee":str(buy_fee),"sell_fee":str(sell_fee),"sell_tax":str(sell_tax),"corporate_actions":"not_included","settlement":"not_modeled","performance_eligible":False,"provenance_status":"price_inputs_unverified"}

class Regression(unittest.TestCase):
    def test_costs(self):
        a=simulate_round_trip("2026-01-01T12:00:00+08:00","2026-01-02T09:00:00+08:00","2026-01-05T09:00:00+08:00",100,110,1000,200000)
        self.assertEqual(a["net_pnl"],"9160")
        self.assertFalse(a["performance_eligible"])
        self.assertEqual(a["provenance_status"],"price_inputs_unverified")
        self.assertEqual(a["ending_cash"],"209160")
        self.assertEqual(a["buy_debit"],"100243")
        self.assertEqual(a["sell_credit"],"109403")
    def test_invalid_timestamps(self):
        for bad in (None, True, 123, "", "invalid"):
            with self.assertRaises(ValueError):
                simulate_round_trip(bad,"2026-01-02T09:00:00+08:00","2026-01-05T09:00:00+08:00",100,110,1000,200000)
    def test_no_lookahead(self):
        with self.assertRaises(ValueError):
            simulate_round_trip("2026-01-02T09:00:00+08:00","2026-01-02T09:00:00+08:00","2026-01-05T09:00:00+08:00",100,110,1000,200000)
    def test_insufficient_cash(self):
        with self.assertRaises(ValueError):
            simulate_round_trip("2026-01-01T12:00:00+08:00","2026-01-02T09:00:00+08:00","2026-01-05T09:00:00+08:00",100,110,1000,100000)
    def test_exit_cost_cash_guard(self):
        with self.assertRaises(ValueError):
            simulate_round_trip("2026-01-01T12:00:00+08:00","2026-01-02T09:00:00+08:00","2026-01-05T09:00:00+08:00",100,1,1,120,slippage="0")
    def test_currency_precision_and_zero_notional(self):
        for buy, sell, cash, costs in ((100,110,"200000.5",{}), (100,110,200000,{"min_fee":"20.5"}), ("0.01",110,200000,{}), (100,"0.01",200000,{})):
            with self.assertRaises(ValueError):
                simulate_round_trip("2026-01-01T12:00:00+08:00","2026-01-02T09:00:00+08:00","2026-01-05T09:00:00+08:00",buy,sell,1,cash,**costs)
    def test_malformed_monetary_inputs(self):
        for bad in (True, None, "", "not-a-price", {}):
            with self.assertRaises(ValueError):
                simulate_round_trip("2026-01-01T12:00:00+08:00","2026-01-02T09:00:00+08:00","2026-01-05T09:00:00+08:00",bad,110,1000,200000)
    def test_nonfinite_quote(self):
        with self.assertRaises(ValueError):
            simulate_round_trip("2026-01-01T12:00:00+08:00","2026-01-02T09:00:00+08:00","2026-01-05T09:00:00+08:00","NaN",110,1000,200000)
def simulate_verified_round_trip(signal_at, buy, sell, shares, cash, *, max_age_seconds=60, **costs):
    """Require timestamped executable quote evidence, never closing-price proxies."""
    if not isinstance(buy, dict) or not isinstance(sell, dict):
        raise ValueError("quote evidence must be objects")
    try:
        signal = dt.datetime.fromisoformat(signal_at)
        for q, side in ((buy, "ask"), (sell, "bid")):
            dt.datetime.fromisoformat(q["observed_at"])
            dt.datetime.fromisoformat(q["execution_at"])
            q[side]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("missing or invalid quote evidence") from exc
    if signal.tzinfo is None:
        raise ValueError("signal timezone required")
    if type(max_age_seconds) is not int or max_age_seconds <= 0:
        raise ValueError("invalid freshness limit")
    if type(shares) is not int or shares <= 0:
        raise ValueError("positive integer shares required")
    if not isinstance(buy.get("symbol"), str) or not buy["symbol"].strip() or buy.get("symbol") != sell.get("symbol"):
        raise ValueError("symbol mismatch")
    for q, side in ((buy, "ask"), (sell, "bid")):
        if q.get("kind") != "executable_quote" or not isinstance(q.get("source"), str) or not q["source"].strip():
            raise ValueError("executable quote provenance required")
        observed = dt.datetime.fromisoformat(q["observed_at"])
        executed = dt.datetime.fromisoformat(q["execution_at"])
        if observed.tzinfo is None or executed.tzinfo is None:
            raise ValueError("timezone required")
        if observed <= signal:
            raise ValueError("quote must be observed after signal")
        if side == "bid" and observed <= dt.datetime.fromisoformat(buy["execution_at"]):
            raise ValueError("exit quote must follow entry execution")
        if not 0 <= (executed-observed).total_seconds() <= max_age_seconds:
            raise ValueError("stale or future quote")
        if type(q.get(side+"_size")) is not int or q[side+"_size"] < shares:
            raise ValueError("insufficient displayed liquidity")
    result = simulate_round_trip(signal_at, buy["execution_at"], sell["execution_at"],
                                 buy["ask"], sell["bid"], shares, cash, **costs)
    result["quote_evidence"] = {"buy": dict(buy), "sell": dict(sell)}
    result["symbol"] = buy["symbol"]
    # Caller-supplied quote labels are not independent provenance verification.
    result["performance_eligible"] = False
    result["provenance_status"] = "caller_supplied_unverified"
    return result

class QuoteRegression(unittest.TestCase):
    def test_quote_gate(self):
        signal = "2026-01-01T12:00:00+08:00"
        buy = dict(symbol="TEST", kind="executable_quote", source="synthetic_test",
                   observed_at="2026-01-02T09:00:00+08:00", execution_at="2026-01-02T09:00:01+08:00", ask=100, ask_size=1000)
        sell = dict(symbol="TEST", kind="executable_quote", source="synthetic_test",
                    observed_at="2026-01-05T09:00:00+08:00", execution_at="2026-01-05T09:00:01+08:00", bid=110, bid_size=1000)
        for bad in (None, [], "quote", {}):
            with self.assertRaises(ValueError):
                simulate_verified_round_trip(signal,bad,sell,1000,200000)
        for field in ("observed_at", "execution_at", "ask"):
            broken = dict(buy)
            del broken[field]
            with self.assertRaises(ValueError):
                simulate_verified_round_trip(signal,broken,sell,1000,200000)
        result = simulate_verified_round_trip(signal,buy,sell,1000,200000)
        self.assertEqual(result["net_pnl"],"9160")
        self.assertFalse(result["performance_eligible"])
        self.assertEqual(result["provenance_status"], "caller_supplied_unverified")
        with self.assertRaises(ValueError):
            simulate_verified_round_trip("2026-01-02T09:00:00+08:00",buy,sell,1000,200000)
        with self.assertRaises(ValueError):
            simulate_verified_round_trip(signal,buy,dict(sell, observed_at=buy["observed_at"], execution_at="2026-01-02T09:00:02+08:00"),1000,200000)
        for invalid in (True, 0, -1, "1000", 1.5):
            with self.assertRaises(ValueError):
                simulate_verified_round_trip(signal,buy,sell,invalid,200000)
        for invalid in (" ", 123):
            with self.assertRaises(ValueError):
                simulate_verified_round_trip(signal,dict(buy,symbol=invalid),dict(sell,symbol=invalid),1000,200000)
        for patch in ({"source":" "}, {"source":123}, {"kind":"daily_close"}, {"ask_size":999}, {"observed_at":"2026-01-02T08:00:00+08:00"}, {"observed_at":"2026-01-02T09:00:02+08:00"}, {"symbol":"OTHER"}):
            with self.assertRaises(ValueError):
                simulate_verified_round_trip(signal,dict(buy,**patch),sell,1000,200000)

if __name__ == "__main__":
    unittest.main()
