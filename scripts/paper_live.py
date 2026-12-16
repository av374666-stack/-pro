"""Read-only shadow experiment: next observed close momentum baseline.
Not live intraday, not adjusted total return, not investment advice.
No actual orders or personal holdings. Append-only observations.
"""
import json, math, datetime as dt
from pathlib import Path
from collections import Counter
from urllib.parse import urlparse
ROOT=Path(__file__).resolve().parents[1]
MARKET_SOURCES = {
    "TWSE": {"openapi.twse.com.tw", "www.twse.com.tw"},
    "TPEx": {"www.tpex.org.tw"},
}

def official_source(value, market):
    if not isinstance(value, str) or any(c.isspace() or ord(c)<32 for c in value) or "\\" in value:
        return False
    try:
        u=urlparse(value)
        return (u.scheme=="https" and u.hostname in MARKET_SOURCES.get(market,set())
                and u.username is None and u.password is None and u.port in (None,443))
    except ValueError:
        return False

def eligible_quotes(snapshot, today):
    """Isolate fresh official venue snapshots. Stale/cache or malformed inputs
    never produce a new shadow signal or validate a past one."""
    if not isinstance(snapshot,dict):
        return {}
    rows=snapshot.get("rows",[])
    statuses=snapshot.get("status",{})
    if not isinstance(rows,list) or not isinstance(statuses,dict):
        return {}
    rows=[r for r in rows if isinstance(r,dict) and isinstance(r.get("market"),str) and isinstance(r.get("code"),str)]
    counts=Counter((r["market"],r["code"]) for r in rows)
    quotes={}
    for r in rows:
        try:
            market,code=r["market"],r["code"]
            k=(market,code)
            status=statuses.get(market)
            if (market not in MARKET_SOURCES or not isinstance(status,dict)
                or status.get("ok") is not True or status.get("cached") is True):
                continue
            if counts[k]!=1 or not code.isascii() or not code.isdigit() or len(code)!=4:
                continue
            if not official_source(r.get("source"),market) or not official_source(r.get("previous_source"),market):
                continue
            day=dt.date.fromisoformat(r["date"])
            prev_day=dt.date.fromisoformat(r["previous_date"])
            if not 0<=(today-day).days<=4 or not 1<=(day-prev_day).days<=15:
                continue
            if any(isinstance(r[k],bool) for k in ("close","previous_close")):
                continue
            p=float(r["close"]); prev=float(r["previous_close"])
            if not all(math.isfinite(v) and v>0 for v in (p,prev)): continue
            quotes[k]=(r,p,p/prev-1)
        except (KeyError,ValueError,TypeError,OverflowError): continue
    return quotes

def run(snapshot, ledger, today):
    quotes=eligible_quotes(snapshot,today)
    for item in ledger:
        q=quotes.get((item["market"],item["code"]))
        if q and "observation" not in item and q[0]["date"]>item["signal_date"]:
            # A historical quote must not validate a signal recorded after that session.
            try:
                recorded = dt.datetime.fromisoformat(item["recorded_at"])
                if recorded.tzinfo is None: continue
                if dt.date.fromisoformat(q[0]["date"]) <= recorded.astimezone(dt.timezone(dt.timedelta(hours=8))).date(): continue
            except (KeyError, ValueError, TypeError): continue
            try:
                reference = float(item["reference_close"])
                if not math.isfinite(reference) or reference <= 0: continue
            except (KeyError, ValueError, TypeError, OverflowError): continue
            item["observation"]={"date":q[0]["date"],"close":q[1],"raw_price_return":q[1]/reference-1,"source":q[0]["source"],"status":"unadjusted_observation_not_trade_pnl","eligible_for_evaluation":True}
    # Preserve historical observations, but explicitly quarantine those that
    # predate the recorded signal (including legacy runs before the time guard).
    for item in ledger:
        obs = item.get("observation")
        if not isinstance(obs, dict):
            continue
        try:
            recorded = dt.datetime.fromisoformat(item["recorded_at"])
            observed = dt.date.fromisoformat(obs["date"])
            signal = dt.date.fromisoformat(item["signal_date"])
            valid = (recorded.tzinfo is not None and
                     observed > recorded.astimezone(dt.timezone(dt.timedelta(hours=8))).date()
                     and observed > signal)
        except (KeyError, ValueError, TypeError):
            valid = False
        if valid:
            try:
                reference = float(item["reference_close"])
                close = float(obs["close"])
                raw = float(obs["raw_price_return"])
                valid_numeric = (all(math.isfinite(v) for v in (reference, close, raw))
                                 and reference > 0 and close > 0
                                 and math.isclose(raw, close/reference-1, rel_tol=1e-9, abs_tol=1e-12))
            except (KeyError, ValueError, TypeError, OverflowError):
                valid_numeric = False
            if not valid_numeric:
                obs["status"] = "quarantined_invalid_observation"
                obs["eligible_for_evaluation"] = False
        if not valid:
            obs["status"] = "quarantined_not_point_in_time"
            obs["eligible_for_evaluation"] = False
    # Priority applies to this research-only venue queue, not a verified ordinary-stock universe.
    existing={x["signal_date"] for x in ledger}
    if quotes:
        latest=max(q[0]["date"] for q in quotes.values())
        if latest == today.isoformat() and latest not in existing:
            ranked=sorted((q for q in quotes.values() if q[0]["date"]==latest and 0<q[2]<=.10),key=lambda q:(q[0]["market"]!="TWSE",-q[2],q[0]["code"]))[:5]
            for r,p,m in ranked:
                ledger.append(dict(code=r["code"],market=r["market"],signal_date=latest,recorded_at=dt.datetime.now(dt.timezone.utc).isoformat(),reference_close=p,source=r["source"],model="momentum_baseline_v1",direction="up",feature=m,status="shadow_only_no_execution"))
    return ledger
def main():
    path=ROOT/"data"/"paper-shadow.json"
    ledger=json.loads(path.read_text())["observations"] if path.exists() else []
    today=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
    ledger=run(json.loads((ROOT/"data"/"quotes.json").read_text()),ledger,today)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(mode="shadow_baseline",observations=ledger),ensure_ascii=False,indent=2))
    tmp.replace(path)
    print("Shadow observations:",len(ledger))
if __name__=="__main__": main()
