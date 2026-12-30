"""Synthetic fixtures only: no network, no secret, no market data."""
import datetime as dt
import unittest
import urllib.error
from unittest.mock import Mock, patch

from scripts import fugle_intraday as f

class FugleIntraday(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2026, 12, 28, 9, 10, tzinfo=f.TZ)
        self.watch = [str(n) for n in range(1000, 1020)]
        self.settings = {"FUGLE_INTRADAY_PROBE_ALLOWED": "true",
                         "FUGLE_INTRADAY_API_KEY": "synthetic-test-key"}
    def payload(self, symbol="1000", age=5):
        stamp = self.now - dt.timedelta(seconds=age)
        return {"date": self.now.date().isoformat(), "type": "EQUITY",
                "exchange": "TWSE", "market": "TSE", "symbol": symbol,
                "data": [{"price": 123.45, "size": 2, "volume": 100,
                          "time": (stamp-f.EPOCH)//dt.timedelta(microseconds=1),
                          "serial": 7812}]}
    def probe(self, fetch, **kwargs):
        args = dict(environ=self.settings, clock=lambda: self.now,
                    monotonic=lambda: 0, fetch=fetch)
        args.update(kwargs)
        return f.probe(self.watch, 16, **args)
    def test_default_closed_and_missing_key(self):
        fetch = Mock()
        self.assertEqual(self.probe(fetch, environ={})["state"], "disabled")
        self.assertEqual(self.probe(fetch, environ={"FUGLE_INTRADAY_API_KEY": "set"})["state"], "disabled")
        self.assertEqual(self.probe(fetch, environ={"FUGLE_INTRADAY_PROBE_ALLOWED": "true"})["state"], "missing_or_invalid_key")
        self.assertEqual(self.probe(fetch, environ={"FUGLE_INTRADAY_PROBE_ALLOWED": "true", "FUGLE_INTRADAY_API_KEY": "a\nb"})["state"], "missing_or_invalid_key")
        fetch.assert_not_called()
    def test_exact_identity_date_and_trade(self):
        self.assertEqual(f.parse_trade(self.payload(), "1000", self.now)[1], "fresh")
        for field, value in (("symbol","2330"), ("exchange","TPEx"), ("market","OTC"),
                             ("type","INDEX"), ("date","2026-12-25")):
            p = self.payload(); p[field] = value
            self.assertEqual(f.parse_trade(p, "1000", self.now)[1], "identity_or_date")
        for field, value in (("price", float("nan")), ("price", True), ("size", 0),
                              ("volume", 0), ("time", 1234567890), ("serial", 99999999),
                              ("isTrial", True)):
            p = self.payload(); p["data"][0][field] = value
            self.assertIsNone(f.parse_trade(p, "1000", self.now)[0])
        p = self.payload(); del p["data"][0]["volume"]
        self.assertIsNone(f.parse_trade(p, "1000", self.now)[0])
        p = self.payload(); p["data"].append(p["data"][0])
        self.assertIsNone(f.parse_trade(p, "1000", self.now)[0])
        self.assertEqual(f.parse_trade(self.payload(age=-1), "1000", self.now)[1], "future_trade")
        self.assertEqual(f.parse_trade(self.payload(age=61), "1000", self.now)[1], "stale_trade")
        self.assertEqual(f.parse_trade(self.payload(age=60), "1000", self.now)[1], "fresh")
    def test_coverage_is_independent_and_only_counts(self):
        def fetch(symbol, *_):
            return self.payload(symbol, age=5 if int(symbol)<1016 else 61)
        result = self.probe(fetch)
        self.assertEqual(result["requests"], 20)
        self.assertEqual(result["fresh_at_cutoff"], 16)
        self.assertTrue(result["coverage_pass"])
        self.assertFalse(result["public_ledger_modified"])
        for private in ("123.45", "1000", "synthetic-test-key", "2026-12-28", "7812"):
            self.assertNotIn(private, str(result))
        below = self.probe(lambda s,*_: self.payload(s, age=5 if int(s)<1015 else 61))
        self.assertEqual(below["fresh_at_cutoff"], 15)
        self.assertFalse(below["coverage_pass"])
    def test_common_cutoff_expiry_and_previous(self):
        times = iter([self.now] * 41 + [self.now+dt.timedelta(seconds=2)])
        result = self.probe(lambda s,*_: self.payload(s, age=59), clock=lambda: next(times))
        self.assertEqual(result["fresh_at_cutoff"], 0)
        self.assertEqual(result["reasons"]["expired_at_cutoff"], 20)
        result = self.probe(lambda s,*_: self.payload(s), previous=self.now-dt.timedelta(seconds=5))
        self.assertEqual(result["reasons"]["previous_decision_cutoff"], 20)
        self.assertFalse(result["coverage_pass"])
    def test_reject_after_denial_and_bounded_time(self):
        for status, expected in ((401,"authentication_denied"),(403,"permission_denied"),
                                 (429,"rate_limited"),(302,"redirect_blocked")):
            fetch = Mock(side_effect=urllib.error.HTTPError("https://example.invalid",status,
                          "secret-error-body",{},None))
            result = self.probe(fetch)
            self.assertEqual(result["state"], expected)
            self.assertEqual(result["requests"], 1)
            self.assertNotIn("secret-error-body", str(result))
            fetch.assert_called_once()
        tick = iter([0, 0, 41, 41])
        result = self.probe(lambda s,*_: self.payload(s), monotonic=lambda: next(tick))
        self.assertEqual(result["state"], "bounded_stop")
        self.assertFalse(result["coverage_pass"])
    def test_provider_directed_wait_and_burst_circuit_breaker(self):
        fetch = Mock(side_effect=urllib.error.HTTPError("https://example.invalid",503,
                     "secret-error-body",{"Retry-After":"60"},None))
        result = self.probe(fetch)
        self.assertEqual(result["state"],"server_directed_wait")
        self.assertEqual(result["requests"],1)
        self.assertFalse(result["coverage_pass"])
        fetch.assert_called_once()
        for reason in f.INVOCATION_STOP_STATES:
            runner = Mock(return_value={"state":reason})
            gate = f.BurstProbe(run=runner)
            self.assertEqual(gate.check(self.watch,16)["state"],reason)
            self.assertIsNone(gate.check(self.watch,16))
            self.assertIsNone(gate.check(self.watch,16))
            runner.assert_called_once()
            # A later independent invocation may reassess credentials/limits.
            self.assertEqual(f.BurstProbe(run=runner).check(self.watch,16)["state"],reason)
            self.assertEqual(runner.call_count,2)
        runner = Mock(return_value={"state":"completed"})
        gate = f.BurstProbe(run=runner)
        for _ in range(3):
            self.assertEqual(gate.check(self.watch,16)["state"],"completed")
        self.assertEqual(runner.call_count,3)

    def test_outside_and_invalid_watch_never_fetch(self):
        mock = Mock()
        result = self.probe(mock, clock=lambda: self.now.replace(hour=14))
        self.assertEqual(result["state"], "outside_session")
        result = f.probe(["2330","2330"], 2, environ=self.settings, clock=lambda: self.now, fetch=mock)
        self.assertEqual(result["state"], "invalid_watch")
        mock.assert_not_called()
    def test_http_fixed_endpoint_header_no_redirect_and_size_cap(self):
        with patch("urllib.request.build_opener") as build:
            response = build.return_value.open.return_value.__enter__.return_value
            url = f.ROOT+"2330?limit=1&sort=desc"
            response.geturl.return_value = url
            response.read.return_value = b"{}"
            response.headers = {}
            response.status = 200
            self.assertEqual(f.fetch_trade("2330", "fake", 5), {})
            req = build.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url, url)
            self.assertEqual(req.get_header("X-api-key"), "fake")
            self.assertIsNone(build.call_args.args[1].redirect_request(None,None,302,None,None,"https://example.invalid"))
            response.geturl.return_value = "https://example.invalid"
            with self.assertRaises(ValueError): f.fetch_trade("2330", "fake", 5)
            response.geturl.return_value = url
            response.headers = {"Retry-After": "60"}
            with self.assertRaises(urllib.error.HTTPError): f.fetch_trade("2330", "fake", 5)
            response.headers = {}
            response.read.return_value = b"x"*(f.MAX_BYTES+1)
            with self.assertRaises(ValueError): f.fetch_trade("2330", "fake", 5)

if __name__ == "__main__":
    unittest.main()
