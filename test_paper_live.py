"""Synthetic regression fixtures; never write tracked data or claim real returns."""
import unittest
from datetime import date
from scripts.paper_live import eligible_quotes, run

DAY=date(2026,12,16)
def row(market,code,close="105"):
    host="www.twse.com.tw" if market=="TWSE" else "www.tpex.org.tw"
    return dict(market=market,code=code,close=close,previous_close="100",
                date=DAY.isoformat(),previous_date="2026-12-15",
                source=f"https://{host}/daily",previous_source=f"https://{host}/history")
def snapshot(rows,tw=True,otc=True):
    return dict(rows=rows,status={"TWSE":{"ok":tw},"TPEx":{"ok":otc}})
class ShadowMarketRegression(unittest.TestCase):
    def test_isolation_and_cache(self):
        rows=[row("TWSE","2330"),row("TPEx","6488"),None,{"code":[]}]
        self.assertEqual(set(eligible_quotes(snapshot(rows,otc=False),DAY)),{("TWSE","2330")})
        self.assertEqual(set(eligible_quotes(snapshot(rows,tw=False),DAY)),{("TPEx","6488")})
        self.assertEqual(eligible_quotes(snapshot(rows,tw=False,otc=False),DAY),{})
    def test_missing_or_cached_status(self):
        rows=[row("TWSE","2330")]
        self.assertEqual(eligible_quotes({"rows":rows},DAY),{})
        self.assertEqual(eligible_quotes({"rows":rows,"status":{"TWSE":{"ok":True,"cached":True}}},DAY),{})
    def test_bad_sources_and_prices(self):
        base=row("TWSE","2330")
        for change in (dict(source="http://www.twse.com.tw/daily"),
                       dict(source="https://evil@www.twse.com.tw/daily"),
                       dict(source="https://www.tpex.org.tw/daily"),
                       dict(previous_source=""),dict(previous_date="2026-12-16"),
                       dict(close=True),dict(close="NaN"),dict(date="2026-12-17"),
                       dict(market="OTHER")):
            with self.subTest(change=change):
                self.assertEqual(eligible_quotes(snapshot([dict(base,**change)]),DAY),{})
        self.assertEqual(eligible_quotes(snapshot([base,base]),DAY),{})
    def test_listed_venue_priority_and_at_most_five_research_only(self):
        rows=[row("TWSE",str(2330+i),"101") for i in range(5)]+[row("TPEx","6488","109")]
        result=run(snapshot(rows),[],DAY)
        self.assertEqual(len(result),5)
        self.assertTrue(all(x["market"]=="TWSE" and x["status"]=="shadow_only_no_execution" for x in result))
        self.assertEqual(len(run(snapshot(rows),result,DAY)),5)
    def test_cached_quotes_cannot_validate_ledger(self):
        entry=dict(market="TWSE",code="2330",signal_date="2026-12-14",
                   recorded_at="2026-12-14T18:00:00+08:00",reference_close=100)
        result=run(snapshot([row("TWSE","2330")],tw=False),[entry],DAY)
        self.assertNotIn("observation",result[0])
        result=run(snapshot([row("TWSE","2330")]),[entry],DAY)
        self.assertEqual(result[0]["observation"]["status"],"unadjusted_observation_not_trade_pnl")
if __name__=="__main__":
    unittest.main()
