"""Non-destructive market partitioning. Never infer market from ticker."""
import json
import pathlib
import sys
import tempfile
import os

def partition(rows):
    if not isinstance(rows, list):
        raise ValueError("expected row array")
    groups = {"TWSE": [], "TPEX": [], "unknown": []}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid row")
        market = str(row.get("market", "")).upper()
        groups[market if market in ("TWSE", "TPEX") else "unknown"].append(row)
    assert sum(map(len, groups.values())) == len(rows)
    return groups


def partition_instruments(rows, registry):
    """Use explicit, externally verified instrument metadata; quarantine unknowns.
    Registry keys are (market, code), values are ordinary_stock or etf.
    Legacy market-only output remains unchanged.
    """
    groups = {"listed_stock": [], "otc_stock": [], "etf": [], "unknown": []}
    for market, entries in partition(rows).items():
        for row in entries:
            kind = registry.get((market, str(row.get("code", ""))))
            bucket = "unknown"
            if market in ("TWSE", "TPEX"):
                if kind == "etf":
                    bucket = "etf"
                elif kind == "ordinary_stock":
                    bucket = "listed_stock" if market == "TWSE" else "otc_stock"
            groups[bucket].append(row)
    assert sum(map(len, groups.values())) == len(rows)
    return groups

def publish(source, target, field):
    original = source.read_bytes()
    data = json.loads(original)
    groups = partition(data[field])
    target.mkdir(parents=True, exist_ok=True)
    for market, rows in groups.items():
        payload = dict(data, **{field: rows})
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target, delete=False) as f:
            json.dump(payload, f, ensure_ascii=False, allow_nan=False)
            name = f.name
        os.replace(name, target / (market.lower() + ".json"))
    if source.read_bytes() != original:
        raise RuntimeError("source changed during partition")

if __name__ == "__main__":
    publish(pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3])
