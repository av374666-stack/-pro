"""Synthetic fixtures; no production financial data written."""
import hashlib,json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from listed_financial_projection import project,write_projection,canonical

class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.rows=[{"market":"TWSE","code":"1001","roe_pct":None,"extra":{"flags":[True,0,""]}},
                   {"market":"TPEx","code":"1001","roe_pct":4.0},
                   {"market":"TWSE","code":"1001","roe_pct":0.0,"extra":"conflict"},
                   {"market":"ETF","code":"0050","other":99}]
        self.raw=canonical({"normalized":self.rows,"datasets":{"original":{"history":[{"rows":[{"a":1}]}]}}})
    def test_lossless_fields_and_conflicts(self):
        p=project(self.raw)
        self.assertEqual(p["normalized"],[self.rows[0],self.rows[2]])
        self.assertEqual(p["listed_count"],2)
        self.assertEqual(p["excluded_count"],2)
        self.assertEqual(p["source_normalized_count"],4)
        self.assertEqual(p["normalized_sha256"],hashlib.sha256(canonical(p["normalized"])).hexdigest())
        self.assertEqual(p["source_sha256"],hashlib.sha256(self.raw).hexdigest())
        self.assertIsNone(p["normalized"][0]["roe_pct"])
        self.assertEqual(p["normalized"][1]["roe_pct"],0)
    def test_no_overwrite_and_idempotence(self):
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/"fundamentals.json"
            dst=Path(tmp)/"listed-fundamentals.json"
            src.write_bytes(self.raw)
            write_projection(src,dst)
            first=dst.read_bytes()
            write_projection(src,dst)
            self.assertEqual(dst.read_bytes(),first)
            with self.assertRaises(ValueError): write_projection(src,src)
            self.assertEqual(src.read_bytes(),self.raw)
    def test_bad_source_keeps_previous_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/"fundamentals.json"
            dst=Path(tmp)/"listed-fundamentals.json"
            src.write_bytes(b'{"normalized":[]}')
            dst.write_bytes(b"unchanged")
            with self.assertRaises(ValueError): write_projection(src,dst)
            self.assertEqual(dst.read_bytes(),b"unchanged")
    def test_missing_payload(self):
        for raw in (b"[]",b"{}",b'{"normalized":[{"market":"TPEX"}]}'):
            with self.assertRaises(ValueError): project(raw)

if __name__=="__main__":
    unittest.main()
