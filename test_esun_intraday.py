import datetime as dt
import unittest
from scripts import esun_intraday as e
from scripts import fugle_intraday as common

NOW = dt.datetime(2027, 1, 4, 10, 0, tzinfo=e.TZ)
WATCH = [str(1101+i) for i in range(20)]
ATTEST = {k: True for k in e.REQUIRED}


def payload(symbol, *, age=30, **patch):
    stamp = NOW - dt.timedelta(seconds=age)
    micros = int(stamp.timestamp() * 1_000_000)
    row = {"price": 100.5, "size": 10, "time": micros, "serial": 12345}
    row.update(patch)
    return {"date": NOW.date().isoformat(), "type": "EQUITY", "exchange": "TWSE",
            "market": "TSE", "symbol": symbol, "data": [row]}


class Clock:
    def __init__(self):
        self.value = 0.0
    def monotonic(self):
        return self.value
    def sleep(self, seconds):
        self.value += seconds


class EsunAdapterTests(unittest.TestCase):
    def test_trade_parser(self):
        stamp, reason = e.parse_trade(payload("2330"), "2330", NOW)
        self.assertEqual(reason, "fresh")
        self.assertEqual(stamp, NOW-dt.timedelta(seconds=30))
        self.assertEqual(e.parse_trade(payload("2330", age=61), "2330", NOW)[1], "stale_trade")
        self.assertEqual(e.parse_trade(payload("2330", age=-1), "2330", NOW)[1], "future_trade")
        self.assertEqual(e.parse_trade(payload("2330", isTrial=True), "2330", NOW)[1], "trial_trade")
        self.assertEqual(e.parse_trade(payload("2330", price=float("nan")), "2330", NOW)[1], "invalid_trade")
        self.assertEqual(e.parse_trade(payload("2331"), "2330", NOW)[1], "identity_or_date")

    def test_20_symbol_probe_obeys_rate_limit_and_gate(self):
        clock = Clock()
        def now():
            return NOW + dt.timedelta(seconds=clock.value)
        def fetch(symbol, timeout):
            return payload(symbol, age=30+clock.value)
        result = e.probe(WATCH, allowed=True, attestations=ATTEST, fetch=fetch,
            clock=now, monotonic=clock.monotonic, sleep=clock.sleep)
        self.assertEqual(result["requests"], 20)
        self.assertGreaterEqual(clock.value, 19*e.MIN_INTERVAL)
        self.assertTrue(result["coverage_pass"])
        self.assertEqual(result["fresh_at_cutoff"], 20)
        self.assertFalse(result["public_ledger_modified"])

    def test_15_is_not_enough_and_sources_are_not_pooled(self):
        clock = Clock()
        def fetch(symbol, timeout):
            if symbol in WATCH[:15]:
                return payload(symbol)
            return {"date": NOW.date().isoformat(), "type":"EQUITY","exchange":"TWSE",
                    "market":"TSE","symbol":symbol,"data":[]}
        result=e.probe(WATCH,allowed=True,attestations=ATTEST,fetch=fetch,
            clock=lambda:NOW,monotonic=clock.monotonic,sleep=clock.sleep)
        self.assertFalse(result["coverage_pass"])
        self.assertEqual(result["fresh_at_cutoff"],15)

    def test_requires_explicit_terms_and_authorization(self):
        result=e.probe(WATCH,allowed=True,attestations=dict(ATTEST,terms_verified=False),
                       fetch=lambda s,t:payload(s),clock=lambda:NOW)
        self.assertEqual(result["state"],"source_attestation_incomplete")
        self.assertEqual(e.probe(WATCH,allowed=False)["requests"],0)

    def test_invalid_watch_and_terminal_permission_stop(self):
        self.assertEqual(e.probe(WATCH[:-1],allowed=True,attestations=ATTEST,
            fetch=lambda s,t:payload(s),clock=lambda:NOW)["state"],"invalid_watch")
        calls=[]
        def denied(symbol, timeout):
            calls.append(symbol)
            raise __import__("urllib.error").error.HTTPError("https://example.invalid",403,"denied",{},None)
        result=e.probe(WATCH,allowed=True,attestations=ATTEST,fetch=denied,clock=lambda:NOW)
        self.assertEqual(result["state"],"permission_denied")
        self.assertEqual(len(calls),1)

    def test_sdk_transport_is_read_only_and_sanitizes_failures(self):
        class Intraday:
            def trades(self, **kwargs):
                self.kwargs=kwargs
                return payload("2330")
        class Rest:
            intraday=Intraday()
        rest=Rest()
        e.sdk_trade_request(rest,"2330")
        self.assertEqual(rest.intraday.kwargs,{"symbol":"2330","limit":1,"sort":"desc"})
        class Broken:
            class intraday:
                @staticmethod
                def trades(**kwargs):
                    raise RuntimeError("private detail")
        with self.assertRaises(common.PrivateTransportStop):
            e.sdk_trade_request(Broken(),"2330")


if __name__ == "__main__":
    unittest.main()
