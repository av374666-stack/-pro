import datetime as dt
import unittest
from scripts.intraday_source_gate import evaluate_source, independent_sources, TZ

NOW = dt.datetime(2027, 1, 4, 10, 0, tzinfo=TZ)
WATCH = [str(1101 + i) for i in range(20)]
ATTEST = {"source_authorized": True, "terms_verified": True, "identity_verified": True,
          "timestamp_verified": True, "ordinary_share_verified": True}


def rows(count=20, *, source="fubon_neo_intraday_trades", age=30, **patch):
    stamp = (NOW - dt.timedelta(seconds=age)).isoformat()
    result = []
    for symbol in WATCH[:count]:
        row = {"symbol": symbol, "source": source, "exchange": "TWSE", "market": "TSE",
               "security_type": "EQUITY", "trade_at": stamp, "observed_at": NOW.isoformat(),
               "price": "100.5", "is_trial": False}
        row.update(patch)
        result.append(row)
    return result


class SingleSourceGateTests(unittest.TestCase):
    def evaluate(self, observations, **kwargs):
        return evaluate_source(source=kwargs.pop("source", "fubon_neo_intraday_trades"),
            watch=kwargs.pop("watch", WATCH), observations=observations,
            now=kwargs.pop("now", NOW), attestations=kwargs.pop("attestations", ATTEST))

    def test_one_authorized_source_with_16_fresh_trades_passes(self):
        result = self.evaluate(rows(16))
        self.assertTrue(result["coverage_pass"])
        self.assertEqual(result["fresh_count"], 16)
        self.assertEqual(result["state"], "paper_review_eligible")
        self.assertFalse(result["brokerage_orders_allowed"])
        self.assertFalse(result["raw_prices_returned"])

    def test_15_fresh_does_not_pass(self):
        result = self.evaluate(rows(15))
        self.assertFalse(result["coverage_pass"])
        self.assertEqual(result["reason"], "fresh_coverage_below_16")

    def test_never_combine_two_sources_to_reach_16(self):
        second_lane = [dict(row, symbol=WATCH[index + 8], source="fugle_intraday_trades")
                       for index, row in enumerate(rows(8))]
        result = self.evaluate(rows(8) + second_lane)
        self.assertFalse(result["coverage_pass"])
        self.assertEqual(result["fresh_count"], 8)

    def test_stale_and_future_trades_are_rejected(self):
        self.assertFalse(self.evaluate(rows(16, age=61))["coverage_pass"])
        self.assertFalse(self.evaluate(rows(16, age=-1))["coverage_pass"])

    def test_unverified_authorization_fails_closed(self):
        self.assertEqual(self.evaluate(rows(20), attestations=dict(ATTEST, terms_verified=False))["reason"],
                         "source_attestation_incomplete")

    def test_wrong_market_trial_or_bad_price_rejected(self):
        for patch in ({"market": "OTC"}, {"is_trial": True}, {"price": "NaN"}):
            self.assertFalse(self.evaluate(rows(20, **patch))["coverage_pass"])

    def test_exactly_20_unique_symbols_required(self):
        self.assertEqual(self.evaluate(rows(20), watch=WATCH[:19])["reason"], "watch_must_contain_20")
        self.assertEqual(self.evaluate(rows(20), watch=WATCH[:-1] + [WATCH[0]])["reason"],
                         "duplicate_watch_symbol")

    def test_unknown_provider_and_non_session_block(self):
        self.assertEqual(self.evaluate(rows(20), source="random_feed")["reason"], "unknown_source")
        self.assertEqual(self.evaluate(rows(20), now=NOW.replace(day=3))["reason"], "outside_session")

    def test_duplicate_symbol_does_not_inflate_coverage(self):
        self.assertEqual(self.evaluate(rows(16) + [rows(1)[0]])["fresh_count"], 16)

    def test_esun_and_fugle_share_provider_family_not_independent(self):
        self.assertFalse(independent_sources("esun_intraday", "fugle_intraday_trades"))
        self.assertTrue(independent_sources("esun_intraday", "fubon_neo_intraday_trades"))
        self.assertTrue(independent_sources("twse_mis", "esun_intraday"))
        self.assertFalse(independent_sources("unknown", "fubon_neo_intraday_trades"))


if __name__ == "__main__":
    unittest.main()
