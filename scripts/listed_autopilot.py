"""Prospective TWSE-only autonomous shadow driving; never trades or writes holdings.

Daily decisions are immutable, timestamped after close. Entry and exit are
future observed close proxies, NOT executable quotes. Two independent trial
arms use separate hypothetical 100k capital; overlapping daily trials are not
a funded portfolio. Compare only complete, paired date trials after costs.
"""
import argparse, datetime as dt, hashlib, json, math, re
from decimal import Decimal, ROUND_FLOOR
from pathlib import Path
from scripts.paper_live import eligible_quotes, official_source
from scripts.listed_universe import SOURCE, TZ, MINIMUM_ROWS, valid_isin, verify_live
from scripts.paper_execution_core import simulate_round_trip

SCHEMA=1
SCOPE="twse_prospective_close_proxy_only"
ARMS=("moderate","momentum")
CASH=100000
SLOT=10000
MIN_PAIRS=5
WINDOW=10
RULE="bounded_paired_trial_switch_v1"
HEX=re.compile(r"[0-9a-f]{64}")
CODE=re.compile(r"[1-9][0-9]{3}")

def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
def digest(value): return hashlib.sha256(canonical(value)).hexdigest()
def date(value):
    d=dt.date.fromisoformat(value)
    if d.isoformat()!=value: raise ValueError("Invalid date")
    return d
def timestamp(value):
    d=dt.datetime.fromisoformat(value)
    if d.tzinfo is None: raise ValueError("Unzoned timestamp")
    return d
def number(x): return type(x) in (int,float) and math.isfinite(x)
def positive(x): return number(x) and x>0
def reference_rows(ref,now,minimum=MINIMUM_ROWS):
    if (ref.get("schema_version")!=1 or ref.get("source")!=SOURCE or
        ref.get("scope")!="current_listed_ordinary_identity_only" or
        ref.get("historical_membership_verified") is not False or not HEX.fullmatch(ref.get("source_sha256",""))):
        raise ValueError("Invalid identity source")
    observed=timestamp(ref["retrieved_at"])
    if observed>now or observed.astimezone(TZ).date()!=now.astimezone(TZ).date():
        raise ValueError("Identity must be observed today, not backfilled")
    items=ref["securities"]
    if type(ref.get("count")) is not int or len(items)!=ref["count"] or len(items)<minimum:
        raise ValueError("Incomplete identity")
    rows={}; isins=set()
    for item in items:
        code=item["code"]; isin=item["isin"]; listed=date(item["listed_on"])
        if (not CODE.fullmatch(code) or not valid_isin(isin) or item["market"]!="TWSE" or
            item["security_type"]!="ordinary" or not re.fullmatch("ES[A-Z]{4}",item["cfi"]) or
            listed>now.astimezone(TZ).date() or code in rows or isin in isins):
            raise ValueError("Invalid ordinary stock identity")
        rows[code]=(isin,listed); isins.add(isin)
    return rows

def market_view(snapshot,ref,now,minimum=MINIMUM_ROWS):
    ids=reference_rows(ref,now,minimum)
    today=now.astimezone(TZ).date()
    status=snapshot.get("status",{}).get("TWSE",{})
    if not isinstance(status,dict) or not official_source(status.get("source"),"TWSE"):
        return None,{},0,len(ids)
    clean=eligible_quotes({"status":{"TWSE":status},"rows":[r for r in snapshot.get("rows",[]) if isinstance(r,dict) and r.get("market")=="TWSE"]},today)
    latest=max((r["date"] for r,_,_ in clean.values()),default=None)
    if not latest: return None,{},0,len(ids)
    rows={}; universe=sum(listed<=date(latest) for _,listed in ids.values())
    for (_,code),(r,close,change) in clean.items():
        if (code not in ids or ids[code][1]>date(latest) or r["date"]!=latest or
            not isinstance(r.get("name"),str) or not r["name"].strip() or
            not 1<=(date(latest)-date(r["previous_date"])).days<=7): continue
        rows[code]={"code":code,"isin":ids[code][0],"name":r["name"],"close":close,
                    "previous_close":float(r["previous_close"]),"previous_date":r["previous_date"]}
    return latest,rows,len(rows),universe

def valid_row(row,day):
    if (not isinstance(row,dict) or not CODE.fullmatch(row.get("code","")) or
        not valid_isin(row.get("isin")) or not isinstance(row.get("name"),str) or not row["name"].strip() or
        not positive(row.get("close")) or not positive(row.get("previous_close")) or
        not 1<=(date(day)-date(row["previous_date"])).days<=7):
        raise ValueError("Invalid observation row")

def compatible(a,b,previous_day):
    return (b is not None and a["code"]==b["code"] and a["isin"]==b["isin"] and a["name"]==b["name"]
            and b["previous_date"]==previous_day and math.isclose(b["previous_close"],a["close"],rel_tol=1e-9,abs_tol=1e-8))

def trial(a,b,c,arm):
    picks=a["picks"][arm]
    if not picks: return None
    pnl=0
    for pick in picks:
        entry=b["marks"].get(pick["code"]); exit_=c["marks"].get(pick["code"])
        if not compatible(pick,entry,a["day"]) or not compatible(entry,exit_,b["day"]): return None
        # Whole shares, conservative minimum fee allowance, 0.1% slippage.
        shares=int(((Decimal(SLOT)-Decimal(20))/(Decimal(str(entry["close"]))*Decimal("1.003"))).to_integral_value(rounding=ROUND_FLOOR))
        if shares<1: return None
        try:
            result=simulate_round_trip(a["recorded_at"],b["recorded_at"],c["recorded_at"],
                                       entry["close"],exit_["close"],shares,SLOT)
        except ValueError: return None
        pnl+=int(result["net_pnl"])
    return pnl

def paired(frames):
    out=[]
    for i in range(len(frames)-2):
        a,b,c=frames[i:i+3]
        r={arm:trial(a,b,c,arm) for arm in ARMS}
        if all(v is not None for v in r.values()):
            out.append({"signal":a["day"],"closed":c["day"],**r})
    return out

def policy(frames):
    results=paired(frames)[-WINDOW:]
    n=len(results)
    means={arm:(round(sum(r[arm] for r in results)/n,2) if n else None) for arm in ARMS}
    if n<MIN_PAIRS: selected="moderate"; reason="warmup"
    elif max(means.values())<=0: selected="observe"; reason="both_negative"
    else:
        selected=max(ARMS,key=lambda arm:(means[arm],arm=="moderate")); reason="paired_cost_comparison"
    return {"selected":selected,"reason":reason,"paired_count":n,"mean_proxy_pnl":means}

def validate_state(state,now):
    if (not isinstance(state,dict) or state.get("schema_version")!=SCHEMA or state.get("scope")!=SCOPE
        or state.get("production_eligible") is not False or not isinstance(state.get("frames"),list)):
        raise ValueError("Invalid autopilot ledger")
    prior=[]
    for f in state["frames"]:
        day=date(f["day"]); stamp=timestamp(f["recorded_at"])
        if (stamp>now or stamp.astimezone(TZ).date()!=day or stamp.astimezone(TZ).hour<14 or day.weekday()>=5
            or (prior and day<=date(prior[-1]["day"])) or not HEX.fullmatch(f.get("snapshot_sha256",""))
            or not HEX.fullmatch(f.get("identity_sha256",""))):
            raise ValueError("Invalid capture chronology")
        n=f["covered"]; u=f["universe"]
        if type(n) is not int or type(u) is not int or not 30<=n<=u or n/u<.6: raise ValueError("Invalid coverage")
        if set(f["picks"])!=set(ARMS): raise ValueError("Invalid trial arms")
        for arm in ARMS:
            picks=f["picks"][arm]
            if not isinstance(picks,list) or len(picks)>5 or len({p["code"] for p in picks})!=len(picks): raise ValueError("Invalid trial size")
            for p in picks:
                valid_row(p,f["day"])
                change=p["close"]/p["previous_close"]-1
                if not 0<change<=(.03 if arm=="moderate" else .10): raise ValueError("Out-of-policy pick")
        allowed={p["code"] for q in prior[-2:] for arm in ARMS for p in q["picks"][arm]}
        if not isinstance(f["marks"],dict) or not set(f["marks"])<=allowed: raise ValueError("Unexpected mark")
        for code,p in f["marks"].items():
            valid_row(p,f["day"])
            if code!=p["code"]: raise ValueError("Mark identity mismatch")
        prior.append(f)
        if f["decision"]!=policy(prior): raise ValueError("Unreplayable policy")
    return prior

def empty(): return {"schema_version":SCHEMA,"scope":SCOPE,"production_eligible":False,"frames":[]}

def advance(state,snapshot,ref,now,minimum=MINIMUM_ROWS):
    frames=validate_state(state,now)
    latest,rows,n,u=market_view(snapshot,ref,now,minimum)
    today=now.astimezone(TZ).date()
    # Never backdate or create a same-day signal before close. Missed sessions
    # are not replayed as prospective data; receipt times are actual.
    if latest!=today.isoformat() or today.weekday()>=5 or now.astimezone(TZ).hour<14 or n<30 or not u or n/u<.6 or (frames and frames[-1]["day"]>=latest):
        return state,False
    ranked=sorted(rows.values(),key=lambda r:(-(r["close"]/r["previous_close"]-1),r["code"]))
    picks={arm:[r for r in ranked if 0<r["close"]/r["previous_close"]-1<=(.03 if arm=="moderate" else .10)][:5] for arm in ARMS}
    needed={p["code"] for f in frames[-2:] for arm in ARMS for p in f["picks"][arm]}
    frame={"day":latest,"recorded_at":now.isoformat(),"snapshot_sha256":digest(snapshot),"identity_sha256":ref["source_sha256"],
           "covered":n,"universe":u,"picks":picks,"marks":{code:rows[code] for code in sorted(needed&rows.keys())}}
    newframes=frames+[frame]
    frame["decision"]=policy(newframes)
    result=dict(state,frames=newframes)
    validate_state(result,now)
    return result,True

def summary(state,snapshot,ref,now,release_sha,minimum=MINIMUM_ROWS):
    frames=validate_state(state,now)
    if not re.fullmatch(r"[0-9a-f]{40}",release_sha): raise ValueError("Release required")
    latest,_,n,u=market_view(snapshot,ref,now,minimum)
    today=now.astimezone(TZ).date().isoformat()
    last=frames[-1] if frames else None
    complete=paired(frames)
    mode="recorded_today" if last and last["day"]==today else "waiting_next_verified_close"
    chosen=last["decision"] if last else policy([])
    return {"schema_version":SCHEMA,"scope":SCOPE,"release_sha":release_sha,"as_of":today,
            "market_date":latest,"covered":n,"universe":u,"state":mode,"captured_days":len(frames),
            "last_capture":last["day"] if last else None,"policy":chosen,"paired_trials":len(complete),
            "last_result":complete[-1] if complete else None,"virtual_cash":CASH,"max_trial_allocation":SLOT*5,
            "last_selected_count":len(last["picks"].get(chosen["selected"],[])) if last else 0,
            "production_eligible":False,"real_orders":False,"execution_verified":False,
            "corporate_actions_verified":False,"portfolio_performance_verified":False}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--ledger",type=Path,default=Path("data/listed-autopilot.json"))
    p.add_argument("--snapshot",type=Path,default=Path("data/quotes.json"))
    p.add_argument("--reference",type=Path)
    p.add_argument("--summary",type=Path)
    p.add_argument("--release-sha")
    p.add_argument("--capture",action="store_true")
    args=p.parse_args()
    if args.capture==bool(args.summary): p.error("Choose capture or summary")
    state=json.loads(args.ledger.read_text()) if args.ledger.exists() else empty()
    snap=json.loads(args.snapshot.read_text())
    ref=json.loads(args.reference.read_text()) if args.reference else verify_live()
    now=dt.datetime.now(TZ)
    if args.capture:
        state,changed=advance(state,snap,ref,now)
        if changed:
            tmp=args.ledger.with_suffix(".tmp"); tmp.write_bytes(canonical(state)); tmp.replace(args.ledger)
        print("TWSE autonomous virtual capture:",changed,"recorded days:",len(state["frames"]))
    else:
        result=summary(state,snap,ref,now,args.release_sha)
        args.summary.write_bytes(canonical(result))
        print(json.dumps(result,ensure_ascii=False))
if __name__=="__main__": main()
