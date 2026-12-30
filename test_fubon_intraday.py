"""Synthetic tests: no credentials, SDK installation or network."""
import datetime as dt
import unittest
from unittest.mock import Mock

from scripts import fubon_intraday as f
from scripts import fugle_intraday as c

class FubonIntraday(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2026, 12, 30, 10, 0, tzinfo=c.TZ)
        self.watch = [str(n) for n in range(1000, 1020)]

    def payload(self, symbol, age=5):
        stamp = self.now - dt.timedelta(seconds=age)
        return {"date": self.now.date().isoformat(), "type": "EQUITY",
                "exchange": "TWSE", "market": "TSE", "symbol": symbol,
                "data": [{"price": 123.45, "size": 2, "volume": 100,
                          "time": (stamp-c.EPOCH)//dt.timedelta(microseconds=1),
                          "serial": 7812}]}

    def run_probe(self, fetch, **kwargs):
        opts = dict(allowed=True, fetch=fetch, clock=lambda: self.now,
                    monotonic=lambda: 0)
        opts.update(kwargs)
        return f.probe(self.watch, **opts)

    def test_default_closed_and_missing_transport(self):
        transport = Mock()
        self.assertEqual(self.run_probe(transport, allowed=False)["state"], "disabled")
        self.assertEqual(self.run_probe(None)["state"], "private_transport_unavailable")
        self.assertEqual(self.run_probe(transport, minimum=15)["state"], "invalid_watch")
        transport.assert_not_called()

    def test_sdk_call_only_trade_read(self):
        stock = Mock()
        stock.intraday.trades.return_value = self.payload("1000")
        self.assertEqual(f.sdk_trade_request(stock, "1000"), self.payload("1000"))
        stock.intraday.trades.assert_called_once_with(symbol="1000",limit=1,sort="desc")
        with self.assertRaises(ValueError):
            f.sdk_trade_request(stock, "../secret")
        self.assertEqual(stock.intraday.trades.call_count, 1)

    def test_coverage_gate_and_no_private_values(self):
        for count in (15,16):
            result = self.run_probe(lambda s,_: self.payload(s, 5 if int(s)<1000+count else 61))
            self.assertEqual(result["source"], f.SOURCE)
            self.assertEqual(result["fresh_at_cutoff"], count)
            self.assertEqual(result["coverage_pass"], count==16)
            self.assertFalse(result["public_ledger_modified"])
            for value in ("123.45","7812","2026-12-30","1000"):
                self.assertNotIn(value,str(result))

    def test_mismatched_symbol_and_previous(self):
        self.assertEqual(self.run_probe(lambda s,_: self.payload("2330"))["fresh_at_cutoff"],0)
        self.assertFalse(self.run_probe(lambda s,_: self.payload(s),
                                      previous=self.now-dt.timedelta(seconds=5))["coverage_pass"])

    def test_sdk_denial_does_not_retry_or_leak(self):
        class ProviderError(Exception):
            status_code = 429
        stock = Mock()
        stock.intraday.trades.side_effect = ProviderError("secret response text")
        result = self.run_probe(lambda s,_: f.sdk_trade_request(stock,s))
        self.assertEqual(result["state"],"rate_limited")
        self.assertEqual(result["requests"],1)
        self.assertNotIn("secret response text",str(result))
        stock.intraday.trades.assert_called_once()

    def test_unknown_sdk_failure_stops(self):
        stock = Mock()
        stock.intraday.trades.side_effect = RuntimeError("private text")
        result = self.run_probe(lambda s,_: f.sdk_trade_request(stock,s))
        self.assertEqual(result["state"],"private_transport_stop")
        self.assertEqual(result["requests"],1)
        self.assertNotIn("private text",str(result))
        stock.intraday.trades.assert_called_once()

    def test_outside_session_no_requests(self):
        fetch = Mock()
        result = self.run_probe(fetch,clock=lambda: self.now.replace(hour=18))
        self.assertEqual(result["state"],"outside_session")
        fetch.assert_not_called()

if __name__ == "__main__":
    unittest.main()
