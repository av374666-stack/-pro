"""Read-only shadow experiment: next observed close momentum baseline.
Not live intraday, not adjusted total return, not investment advice.
No actual orders or personal holdings. Append-only observations.
"""
import json, math, datetime as dt
from pathlib import Path
from collections import Counter
from urllib.parse import urlparse
ROOT=Path(__file__).resolve().parents[1]
def run(snapshot, ledger, today):
    rows=snapshot.get("rows",[])
    counts=Counter((r.get("market"),r.get("code")) for r in rows)
    quotes={}
    for r in rows:
        try:
            k=(r["market"],r["code"])
            if counts[k]!=1 or not str(k[1]).isdigit() or len(str(k[1]))!=4: continue
            host=urlparse(r["source"]).hostname or ""
            if host not in ("www.twse.com.tw","openapi.twse.com.tw","www.tpex.org.tw"): continue
            day=dt.date.fromisoformat(r["date"])
            if not 0<=(today-day).days<=4: continue
            p=float(r["close"]); prev=float(r["previous_close"])
            if not all(math.isfinite(v) and v>0 for v in (p,prev)): continue
            if not dt.date.fromisoformat(r["previous_date"])<day: continue
            quotes[k]=(r,p,p/prev-1)
        except (KeyError,ValueError,TypeError): continue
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
    existing={x["signal_date"] for x in ledger}
    if quotes:
        latest=max(q[0]["date"] for q in quotes.values())
        if latest == today.isoformat() and latest not in existing:
            ranked=sorted((q for q in quotes.values() if q[0]["date"]==latest and 0<q[2]<=.10),key=lambda q:(-q[2],q[0]["code"]))[:5]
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
