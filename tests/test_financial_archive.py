"""Synthetic archive round trips; no real financial values manufactured."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from scripts.update_fundamentals import canonical, read_snapshot, write_snapshot, refresh, normalize


class FinancialArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"fundamentals.json"
        self.root=self.path.parent/"fundamentals-shards"
        row={"公司代號":"2330","年度":"115","季別":"3","出表日期":"1151201","基本每股盈餘（元）":"1"}
        prior=[dict(row,年度="114",季別="3",出表日期="1141201"),
               dict(row,年度="113"),dict(row,年度="114")]
        self.old={"schema_version":1,"datasets":{
            "income":{"source":"official","fetched_at":"current","rows":[row],
                      "history":[{"source":"official","fetched_at":"prior","rows":prior},
                                 {"source":"official","fetched_at":"empty","rows":[]}]},
            "otc_income":{"source":"old otc","fetched_at":"prior","rows":[dict(row,公司代號="9876")],"history":[]}
        },"status":{"otc_income":{"ok":True,"count":1}}}
        self.old["normalized"]=normalize(self.old["datasets"])

    def test_migration_preserves_all_data_and_order(self):
        result=write_snapshot(self.old,self.path,self.root)
        compact=json.loads(self.path.read_text())
        self.assertNotIn("history",compact["datasets"]["income"])
        self.assertEqual(compact["normalized"],self.old["normalized"])
        self.assertEqual(result["history_snapshots"],2)
        self.assertEqual(result["history_rows"],3)
        self.assertEqual(read_snapshot(self.path,self.root),self.old)
        original=self.path.read_bytes()
        write_snapshot(read_snapshot(self.path,self.root),self.path,self.root)
        self.assertEqual(self.path.read_bytes(),original)

    def test_shard_missing_or_corrupt_is_not_silently_accepted(self):
        write_snapshot(self.old,self.path,self.root)
        entry=json.loads((self.root/"manifest.json").read_text())["shards"][0]
        target=self.root/entry["path"]
        initial=target.read_bytes()
        target.unlink()
        with self.assertRaises(OSError): read_snapshot(self.path,self.root)
        target.write_bytes(initial)
        target.write_bytes(b"broken")
        with self.assertRaises((OSError,ValueError)): read_snapshot(self.path,self.root)

    def test_manifest_or_current_tampering_rejected(self):
        write_snapshot(self.old,self.path,self.root)
        manifest=self.root/"manifest.json"
        initial=manifest.read_bytes()
        manifest.write_bytes(initial+b" ")
        with self.assertRaises(ValueError): read_snapshot(self.path,self.root)
        manifest.write_bytes(initial)
        current=json.loads(self.path.read_text())
        current["datasets"]["income"]["rows"][0]["基本每股盈餘（元）"]="99"
        self.path.write_bytes(canonical(current))
        with self.assertRaises(ValueError): read_snapshot(self.path,self.root)

    def test_refresh_listed_only_and_keep_otc_verbatim(self):
        old=copy.deepcopy(self.old)
        urls=[]
        def loader(url):
            urls.append(url)
            if "t187ap06_L" in url:
                return [dict(old["datasets"]["income"]["rows"][0],基本每股盈餘＿元＿="ignored")]
            raise RuntimeError("unavailable")
        r=refresh(old,loader)
        self.assertEqual(len(urls),4)
        self.assertTrue(all("openapi.twse.com.tw" in u for u in urls))
        self.assertEqual(r["datasets"]["otc_income"],old["datasets"]["otc_income"])
        self.assertEqual(r["status"]["otc_income"],old["status"]["otc_income"])
        self.assertEqual(r["datasets"]["income"]["history"][:-1],old["datasets"]["income"]["history"])
        self.assertEqual(r["datasets"]["income"]["history"][-1]["rows"],old["datasets"]["income"]["rows"])
        self.assertEqual(old,self.old)
        write_snapshot(r,self.path,self.root)
        self.assertEqual(read_snapshot(self.path,self.root)["datasets"],r["datasets"])

    def test_failed_listed_refresh_retains_snapshots(self):
        def unavailable(url): raise RuntimeError("test")
        result=refresh(self.old,unavailable)
        self.assertEqual(result["datasets"],self.old["datasets"])
        self.assertTrue(all(not result["status"][key]["ok"] for key in ("income","balance","revenue","dividend")))


if __name__=="__main__": unittest.main()
