"""Build separate market snapshots without changing original source files."""
import json
import hashlib
from pathlib import Path
from collections import Counter

MARKETS = {"TWSE", "TPEX"}

def partition(rows):
    groups = {"TWSE": [], "TPEX": [], "ETF": [], "unclassified": []}
    for row in rows:
        market = str(row.get("market", "")).upper()
        kind = str(row.get("type") or row.get("category") or "").upper()
        if "ETF" in kind or "指數股票型" in kind:
            key = "ETF"
        elif kind in {"STOCK", "COMMON STOCK", "普通股"} and market in MARKETS:
            key = market
        else:
            key = "unclassified"
        groups[key].append(row)
    canonical = lambda r: json.dumps(r, sort_keys=True, ensure_ascii=False)
    assert Counter(map(canonical, rows)) == Counter(canonical(r) for group in groups.values() for r in group)
    return groups

def build(source, destination):
    raw = source.read_bytes()
    doc = json.loads(raw)
    rows = doc["rows"]
    if not isinstance(rows, list):
        raise ValueError("Invalid rows")
    groups = partition(rows)
    destination.mkdir(parents=True, exist_ok=True)
    for key, group in groups.items():
        payload = {**doc, "rows": group, "partition": key,
                   "source_sha256": hashlib.sha256(raw).hexdigest()}
        target = destination / (key + ".json")
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(target)
    return {key: len(group) for key, group in groups.items()}

if __name__ == "__main__":
    print(build(Path("data/quotes.json"), Path("market-validation-output")))
