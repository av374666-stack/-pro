"""Synthetic schema fixtures, not real security membership."""
import unittest
from datetime import date
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from listed_universe import parse_current_universe, valid_isin, decode_html

DAY=date(2026,12,17)
def row(code="2330", isin="TW0002330008", market="TWSE LISTED", cfi="ESVUFR", listed="1994/09/05"):
    return "<tr>"+"".join("<td>"+v+"</td>" for v in [code+"　TEST",isin,listed,market,"TEST",cfi,""])+"</tr>"
def table(*rows):
    return "<table>"+"".join(rows)+"</table>"
class TestUniverse(unittest.TestCase):
    def test_cfi_and_market_identity(self):
        data=parse_current_universe(table(row(),row("2801","TW0002801008"),
          row("0050","TW0000050004",cfi="CEOGEU"),row("1234","TW0002330008",market="TPEx LISTED"),
          row("2331","TW0002330008",cfi="EPVUFR")),DAY,2)
        self.assertEqual([x["code"] for x in data],["2330","2801"])
        self.assertTrue(all(x["security_type"]=="ordinary" for x in data))
    def test_bad_checksum(self):
        self.assertTrue(valid_isin("TW0002330008"))
        self.assertFalse(valid_isin("TW0002330009"))
        with self.assertRaisesRegex(ValueError,"Malformed"):
            parse_current_universe(table(row(isin="TW0002330009")),DAY,1)
    def test_duplicates_and_conflicts(self):
        for second in [row(),row("2801","TW0002330008"),row("2330","TW0002801008")]:
            with self.subTest(second=second),self.assertRaisesRegex(ValueError,"Duplicate"):
                parse_current_universe(table(row(),second),DAY,1)
    def test_incomplete_and_error_page(self):
        for page in ["<html>maintenance</html>",table(row())]:
            with self.assertRaisesRegex(ValueError,"incomplete"):
                parse_current_universe(page,DAY,2)
    def test_future_listing(self):
        upcoming=row("2801","TW0002801008",listed="2026/12/18")
        # Current identity gate may see announced future listings; never admit them.
        self.assertEqual([x["code"] for x in parse_current_universe(table(row(),upcoming),DAY,1)],["2330"])
        with self.assertRaisesRegex(ValueError,"incomplete"):
            parse_current_universe(table(upcoming),DAY,1)
        with self.assertRaisesRegex(ValueError,"incomplete"):
            parse_current_universe(table(row(),upcoming),DAY,2)
        with self.assertRaisesRegex(ValueError,"Duplicate"):
            parse_current_universe(table(row(),upcoming,upcoming),DAY,1)
        self.assertEqual([x["code"] for x in parse_current_universe(table(row(),upcoming),date(2026,12,18),2)],["2330","2801"])
    def test_date_schema(self):
        with self.assertRaisesRegex(ValueError,"Malformed"):
            parse_current_universe(table(row(listed="2026/02/30")),DAY,1)
    def test_unknown_ordinary_code(self):
        with self.assertRaisesRegex(ValueError,"Malformed"):
            parse_current_universe(table(row(code="0050")),DAY,1)
    def test_encoding(self):
        src=table(row()).replace("TEST","測試")
        self.assertEqual(decode_html(src.encode("cp950"),"cp950"),src)
        self.assertEqual(decode_html(src.encode("utf-8"),"utf-8"),src)
if __name__=="__main__":
    unittest.main(verbosity=2)
