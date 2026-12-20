"""Current TWSE ordinary-share identity evidence; never historical universe or trading data."""
import argparse
from datetime import date, datetime, timezone, timedelta
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

SOURCE = "https://isin.twse.com.tw/isin/e_C_public.jsp?strMode=2"
TZ = timezone(timedelta(hours=8))
MINIMUM_ROWS = 700  # Reject an unexpectedly partial page; not a target count.
MAX_BYTES = 20_000_000

class Rows(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
            self.cell = None
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append("".join(self.cell).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
            self.cell = None

def valid_isin(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", value):
        return False
    digits = "".join(str(ord(c)-55) if c.isalpha() else c for c in value)
    total = 0
    for i, c in enumerate(reversed(digits)):
        n = int(c)*(2 if i % 2 else 1)
        total += n//10+n%10
    return total % 10 == 0

def parse_current_universe(html, retrieved_on, minimum_rows=MINIMUM_ROWS):
    """Accept four-digit listed ordinary shares only (CFI group ES).
    Never infer ordinary shares from a numeric quote code or a company name.
    No historical membership, publication-date or liquidity assertion is made.
    """
    if not isinstance(retrieved_on, date) or type(minimum_rows) is not int or minimum_rows < 1:
        raise ValueError("Invalid verification policy")
    parser = Rows()
    parser.feed(html)
    securities = {}
    identities = set()
    seen_codes = set()
    future_count = 0
    for row in parser.rows:
        if len(row) < 6:
            continue
        raw, isin, listed, market, industry, cfi = row[:6]
        if market.upper() != "TWSE LISTED" or not re.fullmatch(r"ES[A-Z]{4}", cfi):
            continue
        match = re.fullmatch(r"([1-9][0-9]{3})\s+(.+)", raw)
        if not match or not valid_isin(isin):
            raise ValueError("Malformed TWSE ordinary-share identity")
        try:
            listed_on = datetime.strptime(listed, "%Y/%m/%d").date()
        except ValueError as exc:
            raise ValueError("Malformed listed date") from exc
        code, name = match.groups()
        if code in seen_codes or isin in identities:
            raise ValueError("Duplicate ordinary-share identity")
        seen_codes.add(code)
        identities.add(isin)
        # TWSE may publish upcoming listings ahead of their effective date.
        # Retain strict identity validation, but never admit them to the current universe.
        if listed_on > retrieved_on:
            future_count += 1
            continue
        securities[code] = {"code":code, "name":name, "isin":isin, "listed_on":listed_on.isoformat(),
                            "market":"TWSE", "security_type":"ordinary", "cfi":cfi, "industry":industry}
    if len(securities) < minimum_rows:
        raise ValueError(f"Ordinary-share reference page incomplete: {len(securities)} accepted records")
    if future_count:
        print(f"Excluded {future_count} not-yet-listed ordinary shares")
    return [securities[k] for k in sorted(securities)]

def decode_html(payload, charset=None):
    if not payload or len(payload) > MAX_BYTES:
        raise ValueError("Invalid reference page size")
    candidates = [charset, "utf-8-sig", "cp950", "big5"]
    for codec in dict.fromkeys(candidates):
        if codec:
            try:
                return payload.decode(codec)
            except (UnicodeError, LookupError):
                pass
    raise ValueError("Undecodable TWSE reference page")

def fetch_reference():
    for attempt in range(3):
        try:
            req = Request(SOURCE, headers={"User-Agent":"ZhifuPro/3.0 reference validation",
                                           "Accept":"text/html"})
            with urlopen(req, timeout=30) as response:
                u=urlsplit(response.geturl())
                if (u.scheme, u.hostname, u.path, u.query) != ("https","isin.twse.com.tw","/isin/e_C_public.jsp","strMode=2"):
                    raise ValueError("Unexpected reference page destination")
                if "text/html" not in response.headers.get("Content-Type","").lower():
                    raise ValueError("Unexpected reference media type")
                payload=response.read(MAX_BYTES+1)
                return payload, decode_html(payload,response.headers.get_content_charset())
        except Exception as exc:
            print(f"TWSE reference request attempt {attempt+1}: {type(exc).__name__}")
            if attempt==2:
                raise
            time.sleep(3*(attempt+1))

def verify_live():
    payload,html = fetch_reference()
    retrieved = datetime.now(TZ)
    securities=parse_current_universe(html,retrieved.date())
    return {"schema_version":1, "source":SOURCE, "retrieved_at":retrieved.isoformat(timespec="seconds"),
            "source_sha256":hashlib.sha256(payload).hexdigest(),
            "scope":"current_listed_ordinary_identity_only", "historical_membership_verified":False,
            "count":len(securities), "securities":securities}

def self_test():
    def row(code, isin, listed):
        return "<tr>"+"".join(f"<td>{x}</td>" for x in (f"{code} Example",isin,listed,"TWSE LISTED","fixture","ESVUFR"))+"</tr>"
    # Generate valid check digits for independent synthetic identities.
    def isin_for(code):
        prefix="TW"+code.zfill(9)
        return next(prefix+str(i) for i in range(10) if valid_isin(prefix+str(i)))
    day=date(2026,12,20)
    current=row("2330",isin_for("2330"),"1994/09/05")
    future=row("9999",isin_for("9999"),"2026/12/21")
    html="<table>"+current+future+"</table>"
    assert [x["code"] for x in parse_current_universe(html,day,1)]==["2330"]
    assert [x["code"] for x in parse_current_universe(html,date(2026,12,21),2)]==["2330","9999"]
    for bad,limit in [(html,2),("<table>"+future+"</table>",1),
                      ("<table>"+current+future+future+"</table>",1),
                      ("<table>"+current+row("9999","INVALID","2026/12/21")+"</table>",1),
                      ("<table>"+current+row("9999",isin_for("9999"),"2026/02/30")+"</table>",1)]:
        try:
            parse_current_universe(bad,day,limit)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid or incomplete current identity universe accepted")
    print("Current identity tests passed: future listings excluded, duplicate/malformed/incomplete pages rejected")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--evidence",type=Path)
    p.add_argument("--self-test",action="store_true")
    args=p.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.evidence:
        p.error("Supply --evidence or --self-test")
    result=verify_live()
    # Write only to caller-supplied test evidence path, not the financial database.
    args.evidence.parent.mkdir(parents=True,exist_ok=True)
    tmp=args.evidence.with_suffix(".tmp")
    tmp.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    tmp.replace(args.evidence)
    print(json.dumps({k:v for k,v in result.items() if k!="securities"},ensure_ascii=False))

if __name__=="__main__":
    main()
