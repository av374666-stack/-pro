"""Fetch official ordinary-stock and ETF registries; fail closed on invalid data."""
import json
import pathlib
import tempfile
import os
import urllib.request
from datetime import datetime, timezone

SOURCES = [
 ("TWSE", "ordinary_stock", "https://openapi.twse.com.tw/v1/opendata/t187ap03_L", "公司代號"),
 ("TPEX", "ordinary_stock", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O", "公司代號"),
 ("TWSE", "etf", "https://openapi.twse.com.tw/v1/ETFReport/ETFRank", "證券代號"),
]

def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent":"market-registry/1.0"}), timeout=30) as response:
        return json.load(response)

def collect(fetcher=fetch, sources=None):
    entries = {}
    for market, kind, url, field in (SOURCES if sources is None else sources):
        rows = fetcher(url)
        if not isinstance(rows, list) or not rows:
            raise ValueError("empty or invalid official response: " + url)
        for row in rows:
            code = str(row[field]).strip()
            if not code or not code.isascii() or not code.isalnum():
                raise ValueError("invalid security code")
            key = (market, code)
            if key in entries and entries[key]["kind"] != kind:
                raise ValueError("conflicting classification: " + code)
            entries[key] = dict(market=market, code=code, kind=kind, source=url)
    return [entries[k] for k in sorted(entries)]

def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=pathlib.Path)
    parser.add_argument('--market', choices=['listed_stock', 'otc_stock', 'etf'])
    args = parser.parse_args()
    groups = {'listed_stock': [('TWSE', 'ordinary_stock')], 'otc_stock': [('TPEX', 'ordinary_stock')], 'etf': [('TWSE', 'etf'), ('TPEX', 'etf')]}
    sources = None if args.market is None else [s for s in SOURCES if s[:2] in groups[args.market]]
    if args.market == 'etf' and {s[0] for s in sources} != {'TWSE', 'TPEX'}:
        raise ValueError('ETF registry coverage incomplete')
    entries = collect(sources=sources)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.output.parent, delete=False) as f:
        json.dump(entries, f, ensure_ascii=False, indent=2)
        name = f.name
    os.replace(name, args.output)
    print(datetime.now(timezone.utc).isoformat(), "registry entries:", len(entries))

if __name__ == "__main__":
    main()
