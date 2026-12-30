"""Bounded prospective TWSE intraday shadow trials, separate from close trials.

Prior official close data determines the bounded watch list; only fresh observed
MIS trades may update plans. Prices are trade proxies, not executable quotes.
Overlapping trials are independent 100k research counterfactuals, not a portfolio.
"""
import argparse
import datetime as dt
import json
import math
import os
import re
import time
import tempfile
import urllib.error
import urllib.request
from collections import Counter
from decimal import Decimal, ROUND_FLOOR
from pathlib import Path

from scripts import listed_autopilot as close
from scripts import intraday_quotes as mis
from scripts import fugle_intraday as independent
from scripts.paper_execution_core import simulate_round_trip

SCOPE = "twse_intraday_trade_proxy_research_only"
RULE = "previous_close_bounded_watch_v1"
CASH = 100000
SLOT = 10000
MAX_WATCH = 20
LEGACY_MAX_WATCH = 10
WATCH_RULE_V2 = "prior_close_diverse_watch_v2"
LIQUIDITY_RULE = "prior_official_transaction_count_v1"
ACTIVITY_RULE = "prior_same_report_activity_only_v1"
ARCHIVE_ROOT = Path(__file__).resolve().parents[1]/"data"/"backtest"/"raw"/"twse"
MAX_FRAMES = 24
MAX_AGE = 60
ADAPTIVE_RULE = "matched_nonoverlap_pair_v1"
ARMS = ("momentum", "gentle")
MIN_PAIRS = 5
PAIR_WINDOW = 10
STAGED_RULE = "prospective_five_frame_split_v1"
BATCH_SLOT = SLOT//2
WINDOW_RULE = "bounded_fresh_trade_window_v1"
WINDOW_MAX_SECONDS = 40
WINDOW_MAX_ATTEMPTS = 5
WINDOW_RETRY_SECONDS = 5
WINDOW_REQUEST_RESERVE = 8
WINDOW_FETCH_TIMEOUT = 6
WINDOW_FALLBACK_BATCH = 10
WINDOW_TRANSPORT_BATCH = 8  # Two successful sub-batches can still satisfy 16/20.
BURST_IDENTITY_MAX_AGE = 300  # Identity only; never quote prices or timestamps.
SESSION_BURST_ATTEMPTS = 3
SESSION_BURST_GAP_SECONDS = 75
CHECK_RULE = "prospective_capture_health_v1"
MAX_CHECKS = 64
CHECK_OUTCOMES = ("recorded","no_fresh_window_marks","window_expired","replay_or_watch_guard")
BATCH_POLICY_RULE = "prospective_opening_batch_v1"
BATCH_MODES = ("full_first","split_first")
BATCH_HISTORY = 12
BATCH_MIN_WINDOWS = 3
OPENING_RULE = "prospective_preopen_readiness_v1"
OPENING_STATES = ("ready_liquidity","ready_activity_only","ready_fallback","blocked_baseline","blocked_identity")


def session(now):
    if now.tzinfo is None:
        raise ValueError("timezone required")
    local = now.astimezone(close.TZ)
    return local.weekday() < 5 and dt.time(9) <= local.time() <= dt.time(13,30)

def preopen(now):
    if now.tzinfo is None: raise ValueError("timezone required")
    t=now.astimezone(close.TZ)
    return t.weekday()<5 and dt.time(8,25)<=t.time()<dt.time(9)

def liquidity_source(day):
    return "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date="+day.replace("-","")+"&type=ALLBUT0999&response=json"

def archived_liquidity(archive, day, eligible, now):
    """Read prior official daily transaction counts with matching closes.
    The caller must determine independent versus same-report provenance.
    Never use the archive as an intraday price source.
    The whole prospective watch is fixed before any quotes are requested.
    """
    if not isinstance(archive,dict) or archive.get("date")!=day or archive.get("source")!=liquidity_source(day):
        return None
    try:
        fetched=close.timestamp(archive["fetched_at"])
        local=fetched.astimezone(close.TZ)
        if fetched>now or local.date()<close.date(day) or (local.date()==close.date(day) and local.time()<dt.time(13,30)):
            return None
        required=("證券代號","成交筆數","收盤價")
        candidates=[t for t in archive["tables"] if isinstance(t,dict) and isinstance(t.get("fields"),list) and all(t["fields"].count(k)==1 for k in required)]
        if len(candidates)!=1:
            return None
        table=candidates[0]
        code_i,count_i,price_i=(table["fields"].index(k) for k in required)
        if not isinstance(table["data"],list):
            return None
        counts=Counter(r[code_i] for r in table["data"] if isinstance(r,list) and len(r)>code_i and isinstance(r[code_i],str))
        by_code={r["code"]:r for r in eligible}
        values={}
        for r in table["data"]:
            if not isinstance(r,list) or len(r)<=max(code_i,count_i,price_i):
                continue
            code=r[code_i]
            if not isinstance(code,str) or code not in by_code or counts[code]!=1:
                continue
            raw_count=r[count_i]; raw_price=r[price_i]
            if not isinstance(raw_count,str) or not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)",raw_count):
                continue
            if not isinstance(raw_price,str) or not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?",raw_price):
                continue
            count=int(raw_count.replace(",","")); price=Decimal(raw_price.replace(",",""))
            if count>0 and price==Decimal(str(by_code[code]["close"])):
                values[code]=count
        # A sparse or discrepant archive must not silently narrow the watch.
        if len(values)<MAX_WATCH or len(values)*5<len(eligible)*4:
            return None
        evidence={"rule":LIQUIDITY_RULE,"report_day":day,"source":archive["source"],
                  "fetched_at":fetched.isoformat(),"report_sha256":close.digest(archive),
                  "matched_count":len(values)}
        return values,evidence
    except (KeyError,TypeError,ValueError,ArithmeticError):
        return None

def watch(snapshot, ref, now, minimum=close.MINIMUM_ROWS, legacy=False, *, liquidity_archive=None):
    latest, rows, covered, universe = close.market_view(snapshot,ref,now,minimum)
    today = now.astimezone(close.TZ).date()
    if not latest or close.date(latest) >= today or not universe or covered < 30 or covered/universe < .6:
        return None
    change=lambda r:r["close"]/r["previous_close"]-1
    ranked=sorted(rows.values(),key=lambda r:(-change(r),r["code"]))
    if legacy:
        picks=[r for r in ranked if 0<change(r)<=.10][:LEGACY_MAX_WATCH]
        return {"baseline_day":latest,"rows":{r["code"]:{"isin":r["isin"],"close":r["close"]} for r in picks}} if picks else None
    # Diversified bounded discovery from all eligible official prior closes:
    # eight rising, six near flat, six declining; fill vacancies from remaining
    # non-extreme moves. No claim of contemporaneous whole-market coverage.
    eligible=[r for r in ranked if abs(change(r))<=.10]
    # No new session can claim the user's 16/20 gate with fewer than 20
    # eligible ordinary shares. Historical smaller watches remain replayable.
    if len(eligible)<MAX_WATCH:
        return None
    status=snapshot.get("status",{}).get("TWSE",{})
    source=status.get("source")
    same_report=source==liquidity_source(latest)
    # The official fallback baseline is dated and identity-verified, but its
    # transaction count can only guide observation bandwidth. It must never
    # count as an independent price cross-check or as a fresh quote.
    counts=archived_liquidity(liquidity_archive,latest,eligible,now)
    evidence_key=None
    if counts and not same_report:
        evidence_key="liquidity"
    elif (counts and same_report and status.get("fallback_scope")=="listed_ordinary_only"
          and status.get("report_date")==latest and status.get("ok") is True):
        evidence_key="activity"
    if evidence_key:
        quantity,evidence=counts
        if evidence_key=="activity":
            evidence=dict(evidence,rule=ACTIVITY_RULE,independent_close_check=False)
        # Trade frequency, not prior return, drives observation bandwidth
        # within the existing up/flat/down strata. No profitability claim.
        ranked_liquid=sorted((r for r in eligible if r["code"] in quantity),key=lambda r:(-quantity[r["code"]],r["code"]))
        up=[r for r in ranked_liquid if change(r)>.01][:8]
        neutral=[r for r in ranked_liquid if abs(change(r))<=.01][:6]
        down=[r for r in ranked_liquid if change(r)<-.01][:6]
        pool=ranked_liquid
    else:
        up=[r for r in eligible if change(r)>.01][:8]
        neutral=sorted((r for r in eligible if abs(change(r))<=.01),key=lambda r:(abs(change(r)),r["code"]))[:6]
        down=sorted((r for r in eligible if change(r)<-.01),key=lambda r:(-change(r),r["code"]))[:6]
        pool=eligible
    picks=up+neutral+down
    chosen={r["code"] for r in picks}
    picks += [r for r in pool if r["code"] not in chosen][:MAX_WATCH-len(picks)]
    if not picks:
        return None
    result={"baseline_day":latest,"selection_rule":WATCH_RULE_V2,
            "market_covered":covered,"market_universe":universe,"eligible_count":len(eligible),
            "rows":{r["code"]:{"isin":r["isin"],"close":r["close"]} for r in picks}}
    if evidence_key:
        result[evidence_key]=evidence
        for code,row in result["rows"].items():
            row["prior_trade_count"]=quantity[code]
    return result

def watch_for_session(snapshot, ref, now, old, minimum=close.MINIMUM_ROWS, *, liquidity_archive=None):
    # A newly available archive cannot change membership during a session.
    legacy=bool(old and "selection_rule" not in old["watch"])
    if old and not any(k in old["watch"] for k in ("liquidity","activity")):
        liquidity_archive=None
    return watch(snapshot,ref,now,minimum,legacy,liquidity_archive=liquidity_archive)

def fetch_prior_opening_archive(day,market,*,root):
    """One targeted official prior TWSE report; no other venue or live price."""
    if market!="twse": raise ValueError("Only TWSE may be prepared")
    date=day.strftime("%Y%m%d")
    url=liquidity_source(day.isoformat())
    req=urllib.request.Request(url,headers={"User-Agent":"ZhifuPro/3.0","Accept":"application/json"})
    with urllib.request.urlopen(req,timeout=10) as response:
        if response.geturl()!=url: raise ValueError("Unexpected prior report destination")
        body=response.read(4_000_001)
        if len(body)>4_000_000: raise ValueError("Prior report too large")
    raw=json.loads(body)
    if not isinstance(raw,dict) or raw.get("stat")!="OK" or raw.get("date")!=date or not isinstance(raw.get("tables"),list):
        raise ValueError("Prior official report date not verified")
    tables=[t for t in raw["tables"] if isinstance(t,dict) and isinstance(t.get("fields"),list) and
            all(k in t["fields"] for k in ("證券代號","成交筆數","收盤價")) and isinstance(t.get("data"),list) and t["data"]]
    if len(tables)!=1:raise ValueError("Prior official transaction table ambiguous")
    target=root/"twse"/(date+".json")
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_bytes(close.canonical(dict(source=url,date=day.isoformat(),fetched_at=dt.datetime.now(dt.timezone.utc).isoformat(),tables=tables)))

def prepare_opening(snapshot,ref,now,archive_dir=ARCHIVE_ROOT,*,minimum=close.MINIMUM_ROWS,archive_fetch=fetch_prior_opening_archive,clock=None):
    """Readiness only; no MIS request, signal, trade or learning outcome.
    If the exact prior official report is missing, fetch it to a temporary
    directory, cross-check actual closes/transaction count coverage, and
    publish only that validated dated TWSE archive without overwriting.
    """
    clock=clock or (lambda:dt.datetime.now(close.TZ))
    if not preopen(now): return None
    wl=watch(snapshot,ref,now,minimum) if ref is not None else None
    if not wl:
        return dict(status="blocked_identity" if ref is None else "blocked_baseline",watch=None,archive_repaired=False)
    archived=archive_dir/(wl["baseline_day"].replace("-","")+".json")
    raw=None; repaired=False
    if archived.exists():
        try:
            if archived.stat().st_size<=4_000_000: raw=json.loads(archived.read_text(encoding="utf-8"))
        except (OSError,ValueError): pass
    else:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                archive_fetch(close.date(wl["baseline_day"]),"twse",root=Path(tmp))
                source=Path(tmp)/"twse"/archived.name
                if source.stat().st_size<=4_000_000:
                    raw=json.loads(source.read_text(encoding="utf-8"))
                    observed=clock()
                    candidate=watch(snapshot,ref,observed,minimum,liquidity_archive=raw)
                    if preopen(observed) and candidate and "liquidity" in candidate:
                        archived.parent.mkdir(parents=True,exist_ok=True)
                        temp=archived.with_name("."+archived.name+".preopen.tmp")
                        try:
                            temp.write_bytes(close.canonical(raw))
                            os.link(temp,archived)
                            repaired=True
                        except FileExistsError:
                            # Concurrent verified historical archive wins; never replace.
                            raw=json.loads(archived.read_text(encoding="utf-8")) if archived.stat().st_size<=4_000_000 else None
                        finally:
                            temp.unlink(missing_ok=True)
                    else: raw=None
        except (OSError,ValueError,urllib.error.URLError,TimeoutError) as exc:
            print("Prior official liquidity preparation unavailable:",type(exc).__name__)
            raw=None
    observed=clock()
    if not preopen(observed): return None
    wl=watch(snapshot,ref,observed,minimum,liquidity_archive=raw)
    if not wl: return dict(status="blocked_baseline",watch=None,archive_repaired=False)
    return dict(status="ready_liquidity" if "liquidity" in wl else "ready_activity_only" if "activity" in wl else "ready_fallback",watch=wl,archive_repaired=repaired)

def validate_opening_readiness(state,now):
    r=state.get("opening_readiness")
    if r is None: return None
    keys={"rule","checked_at","status","baseline_day","watch_count","minimum","market_covered","market_universe","archive_repaired"}
    if not isinstance(r,dict) or set(r)!=keys or r["rule"]!=OPENING_RULE or r["status"] not in OPENING_STATES or type(r["archive_repaired"]) is not bool:
        raise ValueError("Invalid opening readiness")
    stamp=close.timestamp(r["checked_at"])
    if not preopen(stamp) or stamp>now: raise ValueError("Invalid preopen time")
    n,m,c,u=(r[k] for k in ("watch_count","minimum","market_covered","market_universe"))
    if not all(type(v) is int and v>=0 for v in (n,m,c,u)): raise ValueError("Invalid preopen counts")
    if r["status"].startswith("ready"):
        if not 1<=(stamp.astimezone(close.TZ).date()-close.date(r["baseline_day"])).days<=4 or not 1<=n<=MAX_WATCH or m!=(n*4+4)//5 or not 30<=c<=u or c*5<u*3 or (r["archive_repaired"] and r["status"]!="ready_liquidity"):
            raise ValueError("Preopen baseline was not sufficient")
    elif r["baseline_day"] is not None or any((n,m,c,u,r["archive_repaired"])):
        raise ValueError("Blocked opening must not claim verified coverage")
    return r

def record_opening_readiness(state,prepared,now):
    if not prepared or not preopen(now): return state,False
    previous=state.get("opening_readiness")
    if previous and now<=close.timestamp(previous["checked_at"]):return state,False
    w=prepared["watch"]
    record=dict(rule=OPENING_RULE,checked_at=now.isoformat(),status=prepared["status"],
                baseline_day=w["baseline_day"] if w else None,watch_count=len(w["rows"]) if w else 0,minimum=min_marks(w) if w else 0,
                market_covered=w["market_covered"] if w else 0,market_universe=w["market_universe"] if w else 0,archive_repaired=prepared["archive_repaired"])
    result=dict(state,opening_readiness=record)
    validate(result,now)
    return result,True

def min_marks(wl):
    n=len(wl["rows"])
    return (n*4+4)//5 if wl.get("selection_rule")==WATCH_RULE_V2 else n

def enough_marks(wl,current):
    return set(current)<=set(wl["rows"]) and len(current)>=min_marks(wl)

def marks(payload, watchlist, now):
    """Recheck source, scope, receipt age, uniqueness, and same-day chronology."""
    if not isinstance(payload,dict) or not isinstance(payload.get("rows"),list):
        return {}
    try:
        receipt=close.timestamp(payload["as_of"])
        if not 0 <= (now-receipt).total_seconds() <= MAX_AGE or not session(receipt):
            return {}
    except (KeyError,TypeError,ValueError):
        return {}
    rows = [r for r in payload["rows"] if isinstance(r,dict) and isinstance(r.get("code"),str)]
    counts = Counter(r["code"] for r in rows)
    result={}
    for r in rows:
        try:
            code=r["code"]; stamp=close.timestamp(r["quote_time"])
            if (code not in watchlist["rows"] or counts[code]!=1 or r["market"]!="tse"
                or r["source"]!=mis.SOURCE or r["status"]!="fresh_trade"
                or not close.positive(r["price"]) or not session(stamp)
                or stamp.astimezone(close.TZ).date()!=now.astimezone(close.TZ).date()
                or not 0 <= (receipt-stamp).total_seconds() <= MAX_AGE
                or not 0 <= (now-stamp).total_seconds() <= MAX_AGE):
                continue
            result[code]={"quote_time":stamp.isoformat(),"price":r["price"]}
        except (KeyError,TypeError,ValueError):
            continue
    return result

def window_marks(window,wl,now,previous=None):
    """Replay a prospective bounded observation window, never a price average.
    Select the newest independently verified trade for each fixed identity.
    Reject conflicting values for the same identity/timestamp. Enforce the
    existing freshness threshold both at each receipt and at decision time.
    """
    if (not isinstance(window,dict) or window.get("rule")!=WINDOW_RULE or
        window.get("source")!=mis.SOURCE or not isinstance(window.get("attempts"),list)
        or len(window["attempts"])>WINDOW_MAX_ATTEMPTS):
        raise ValueError("Invalid capture window")
    started=close.timestamp(window["started_at"])
    if not session(started) or not session(now) or started.astimezone(close.TZ).date()!=now.astimezone(close.TZ).date() or not 0<=(now-started).total_seconds()<=WINDOW_MAX_SECONDS or (previous is not None and started<=previous):
        raise ValueError("Invalid capture window bounds")
    latest={}; seen={}; conflicts=set(); last_receipt=None
    for attempt in window["attempts"]:
        receipt=close.timestamp(attempt["received_at"])
        requested=attempt["requested"]
        values=attempt["marks"]
        if (not session(receipt) or not started<=receipt<=now or (last_receipt is not None and receipt<=last_receipt)
            or not isinstance(requested,list) or not requested or len(requested)!=len(set(requested))
            or not set(requested)<=set(wl["rows"]) or not isinstance(values,dict) or not set(values)<=set(requested)):
            raise ValueError("Invalid window receipt or identity")
        for code,q in values.items():
            stamp=close.timestamp(q["quote_time"])
            if (not session(stamp) or stamp.astimezone(close.TZ).date()!=now.astimezone(close.TZ).date()
                or not 0<=(receipt-stamp).total_seconds()<=MAX_AGE or not close.positive(q["price"])
                or (previous is not None and stamp<=previous)):
                raise ValueError("Invalid trade at window receipt")
            key=(code,stamp)
            if key in seen and seen[key]!=q["price"]:
                conflicts.add(code)
            seen[key]=q["price"]
            if code not in latest or stamp>latest[code][0]:
                latest[code]=(stamp,{"quote_time":stamp.isoformat(),"price":q["price"]})
        last_receipt=receipt
    return {code:q for code,(stamp,q) in latest.items() if code not in conflicts and 0<=(now-stamp).total_seconds()<=MAX_AGE}

def plan(watchlist, current):
    if set(current)!=set(watchlist["rows"]):
        return {"state":"observe_incomplete","picks":[]}
    # This is a bounded momentum experiment, not a full-market recommendation.
    changes={k:q["price"]/watchlist["rows"][k]["close"]-1 for k,q in current.items()}
    chosen=sorted((k for k in changes if 0 < changes[k] <= .03),key=lambda k:(-changes[k],k))[:5]
    return {"state":"research_plan" if chosen else "observe_risk_or_no_candidate","picks":chosen}

def arm_candidates(watchlist,current):
    """Same allowed risk band and equal slots, different ranking, no expansion."""
    if not enough_marks(watchlist,current):
        return {arm:[] for arm in ARMS}
    changes={k:q["price"]/watchlist["rows"][k]["close"]-1 for k,q in current.items()}
    eligible=[k for k in changes if 0 < changes[k] <= .03]
    return {"momentum":sorted(eligible,key=lambda k:(-changes[k],k))[:5],
            "gentle":sorted(eligible,key=lambda k:(changes[k],k))[:5]}

def policy(pairs):
    recent=pairs[-PAIR_WINDOW:]
    means={arm:round(sum(p[arm] for p in recent)/len(recent),2) if recent else None for arm in ARMS}
    if len(recent)<MIN_PAIRS:
        selected,reason="momentum","warmup"
    elif max(means.values())<=0:
        selected,reason="observe","both_nonpositive"
    else:
        selected=max(ARMS,key=lambda arm:(means[arm],arm=="momentum"))
        reason="paired_cost_comparison"
    return {"selected":selected,"reason":reason,"paired_count":len(recent),"mean_proxy_pnl":means}

def adaptive_plan(watchlist,current,pairs):
    arms=arm_candidates(watchlist,current)
    decision=policy(pairs)
    selected=arms.get(decision["selected"],[])
    if not enough_marks(watchlist,current):
        state="observe_incomplete"
    elif decision["selected"]=="observe":
        state="observe_policy_paused"
    else:
        state="research_plan" if selected else "observe_risk_or_no_candidate"
    return {"state":state,"picks":selected}, {"rule":ADAPTIVE_RULE,"arms":arms,"policy":decision}

def outcome(a,b,c):
    """Only future, distinct, same-session trades can proxy entry and exit."""
    picks=a["plan"]["picks"]
    if not picks or not all(f["plan"]["state"]!="observe_incomplete" for f in (a,b,c)):
        return None
    total=0
    for code in picks:
        q=b["marks"].get(code); z=c["marks"].get(code)
        if q is None or z is None:
            return None
        signal=close.timestamp(a["observed_at"])
        enter=close.timestamp(q["quote_time"]); leave=close.timestamp(z["quote_time"])
        if not signal < enter <= close.timestamp(b["observed_at"]) < leave <= close.timestamp(c["observed_at"]):
            return None
        shares=int(((Decimal(SLOT)-20)/(Decimal(str(q["price"]))*Decimal("1.003"))).to_integral_value(rounding=ROUND_FLOOR))
        if shares<1:
            return None
        try:
            total+=int(simulate_round_trip(signal.isoformat(),enter.isoformat(),leave.isoformat(),q["price"],z["price"],shares,SLOT)["net_pnl"])
        except ValueError:
            return None
    return total

def pair_outcome(a,b,c):
    # Both arms must have been committed prospectively, use equal numbers of
    # slots, and differ in composition. Never learn from legacy v1 signals.
    if any("adaptive" not in f for f in (a,b,c)):
        return None
    arms=a["adaptive"]["arms"]
    if not arms["momentum"] or len(arms["momentum"])!=len(arms["gentle"]) or set(arms["momentum"])==set(arms["gentle"]):
        return None
    values={arm:outcome(dict(a,plan={"state":"research_plan","picks":arms[arm]}),b,c) for arm in ARMS}
    return values if all(v is not None for v in values.values()) else None

def paired_history(sessions):
    # Disjoint triples aligned within each session. Never cross a trading day
    # or count two overlapping hypotheses as independent evidence.
    pairs=[]
    for day in sessions:
        frames=day["frames"]
        for j in range(0,len(frames)-2,3):
            result=pair_outcome(*frames[j:j+3])
            if result is not None:
                pairs.append(result)
    return pairs

def staged_plan(decision):
    # Commit picks and timing *before* later prices exist. Each arm receives
    # the same independent per-symbol capital; never use personal holdings.
    return {"rule":STAGED_RULE,"picks":list(decision["picks"]),
            "slot_budget":SLOT,"batch_budget":BATCH_SLOT,
            "single_schedule":[1,4],"split_schedule":[[1,3],[2,4]]}

def stage_leg(code, signal, buy, sell, cap):
    q=buy["marks"].get(code); z=sell["marks"].get(code)
    if not q or not z:
        return None
    at=close.timestamp(signal["observed_at"])
    b=close.timestamp(q["quote_time"]); e=close.timestamp(z["quote_time"])
    if not at<b<=close.timestamp(buy["observed_at"])<e<=close.timestamp(sell["observed_at"]):
        return None
    shares=int(((Decimal(cap)-20)/(Decimal(str(q["price"]))*Decimal("1.003"))).to_integral_value(rounding=ROUND_FLOOR))
    if shares<1:
        return None
    try:
        result=simulate_round_trip(at.isoformat(),b.isoformat(),e.isoformat(),q["price"],z["price"],shares,cap)
    except ValueError:
        return None
    return {"code":code,"buy_time":b.isoformat(),"sell_time":e.isoformat(),
            "buy_proxy":q["price"],"sell_proxy":z["price"],"shares":shares,"capital_cap":cap,
            **{k:int(result[k]) for k in ("buy_debit","sell_credit","net_pnl")}}

def staged_trial(frames):
    if len(frames)!=5 or any(f.get("staged",{}).get("rule")!=STAGED_RULE for f in frames):
        return None
    a,b,c,d,e=frames
    picks=a["staged"]["picks"]
    if not picks or any(f["plan"]["state"]=="observe_incomplete" for f in frames):
        return None
    observed=[close.timestamp(f["observed_at"]) for f in frames]
    if any(t.astimezone(close.TZ).date()!=observed[0].astimezone(close.TZ).date() for t in observed) or any(x>=y for x,y in zip(observed,observed[1:])):
        return None
    single=[]; split=[]
    for code in picks:
        legs=[stage_leg(code,a,b,e,SLOT),stage_leg(code,a,b,d,BATCH_SLOT),stage_leg(code,a,c,e,BATCH_SLOT)]
        if any(x is None for x in legs):
            return None
        single.append(legs[0]);split.extend(legs[1:])
    return {"signal_at":a["observed_at"],"closed_at":e["observed_at"],"observed_at":[f["observed_at"] for f in frames],
            "picks":picks,"single_legs":single,"split_legs":split,
            "single_net_pnl":sum(x["net_pnl"] for x in single),"split_net_pnl":sum(x["net_pnl"] for x in split)}

def staged_history(sessions,now):
    trials=[]; incomplete=0; pending=None
    for day in sessions:
        frames=[f for f in day["frames"] if "staged" in f]
        pending=None
        for start in range(0,len(frames),5):
            block=frames[start:start+5]
            a=block[0]
            if not a["staged"]["picks"]:
                continue
            if len(block)==5:
                out=staged_trial(block)
                if out is None:
                    incomplete+=1
                else:
                    trials.append(out)
            elif day is sessions[-1] and day["day"]==now.astimezone(close.TZ).date().isoformat() and session(now):
                # Partial evidence is a planned step, never a reported fill.
                pending={"signal_at":a["observed_at"],"steps_observed":len(block)-1,
                         "picks":a["staged"]["picks"]}
            else:
                incomplete+=1
    return {"rule":STAGED_RULE,"completed":len(trials),"incomplete":incomplete,
            "last_trial":trials[-1] if trials else None,"pending":pending}

def empty():
    return {"scope":SCOPE,"rule":RULE,"schema_version":1,"real_orders":False,"production_eligible":False,"sessions":[]}

def batch_policy(checks,watch_rule,watch_count):
    """Choose only from prior actual acquisition checks of compatible scope.
    Failed/unverified windows contribute zero operational utility, NOT a
    fabricated quote count. This is a heuristic, not a matched market trial.
    Always explore both arms; cap the same initial request and window limits.
    """
    comparable=[c for c in checks if c.get("watch_rule")==watch_rule and c.get("watch_count")==watch_count and
                c.get("opening_policy",{}).get("rule")==BATCH_POLICY_RULE][-BATCH_HISTORY:]
    counts={k:0 for k in BATCH_MODES}
    totals={k:0 for k in BATCH_MODES}
    for c in comparable:
        mode=c["opening_policy"]["mode"]
        counts[mode]+=1
        totals[mode]+=1000*c["fresh_count"]//watch_count if c["fresh_count"] is not None else 0
    full,split=BATCH_MODES
    if watch_count<=WINDOW_FALLBACK_BATCH:
        mode,reason=full,"small_watch"
    elif min(counts.values())<BATCH_MIN_WINDOWS:
        mode,reason=min(BATCH_MODES,key=lambda k:(counts[k],BATCH_MODES.index(k))),"warmup"
    else:
        mode=full if totals[full]*counts[split]>=totals[split]*counts[full] else split
        reason="recent_utility"
        if all(c["opening_policy"]["mode"]==mode for c in comparable[-3:]):
            mode=split if mode==full else full
            reason="periodic_probe"
    return dict(rule=BATCH_POLICY_RULE,mode=mode,reason=reason,full_windows=counts[full],split_windows=counts[split],
                full_utility=totals[full],split_utility=totals[split])


def validate_batch_policy(policy,watch_count):
    keys={"rule","mode","reason","full_windows","split_windows","full_utility","split_utility"}
    if not isinstance(policy,dict) or set(policy)!=keys or policy["rule"]!=BATCH_POLICY_RULE or policy["mode"] not in BATCH_MODES or policy["reason"] not in ("small_watch","warmup","recent_utility","periodic_probe"):
        raise ValueError("Invalid acquisition batch policy")
    f,s,u,v=(policy[k] for k in ("full_windows","split_windows","full_utility","split_utility"))
    if not all(type(x) is int and x>=0 for x in (f,s,u,v)) or f+s>BATCH_HISTORY or u>1000*f or v>1000*s:
        raise ValueError("Invalid acquisition utility totals")
    mode,reason=policy["mode"],policy["reason"]
    if watch_count<=WINDOW_FALLBACK_BATCH:
        if mode!="full_first" or reason!="small_watch": raise ValueError("Small watch must use full request")
    elif min(f,s)<BATCH_MIN_WINDOWS:
        if reason!="warmup" or mode!=("full_first" if f<=s else "split_first"): raise ValueError("Invalid exploration policy")
    else:
        preferred="full_first" if u*s>=v*f else "split_first"
        expected=preferred if reason=="recent_utility" else ("split_first" if preferred=="full_first" else "full_first")
        if reason not in ("recent_utility","periodic_probe") or mode!=expected: raise ValueError("Invalid adaptive batch selection")


def validate_capture_checks(state,now):
    """Separate bounded acquisition evidence from trade observations.
    A failed check never creates a frame, signal, fill or learning sample.
    """
    checks=state.get("capture_checks",[])
    if not isinstance(checks,list) or len(checks)>MAX_CHECKS:
        raise ValueError("Invalid capture check history")
    sessions={d["day"]:d for d in state["sessions"]}
    prior=None; recorded=set()
    keys={"rule","source","checked_at","watch_rule","watch_count","minimum","outcome",
          "fresh_count","frame_at","attempt_count","transport_failures","stale_rows","missing_trade_rows"}
    for index,check in enumerate(checks):
        if not isinstance(check,dict) or set(check) not in (keys,keys|{"opening_policy","opening_requested"}) or check["rule"]!=CHECK_RULE or check["source"]!=mis.SOURCE or check["outcome"] not in CHECK_OUTCOMES:
            raise ValueError("Invalid capture check")
        stamp=close.timestamp(check["checked_at"])
        if not session(stamp) or stamp>now or (prior is not None and stamp<=prior):
            raise ValueError("Invalid capture check time")
        day=stamp.astimezone(close.TZ).date().isoformat()
        n=check["watch_count"]; m=check["minimum"]; rule=check["watch_rule"]
        numbers=(n,m,check["attempt_count"],check["transport_failures"],check["stale_rows"],check["missing_trade_rows"])
        if not all(type(v) is int for v in numbers) or not 1<=n<=MAX_WATCH or rule not in (RULE,WATCH_RULE_V2):
            raise ValueError("Invalid capture coverage")
        if (rule==RULE and not (n<=LEGACY_MAX_WATCH and m==n)) or (rule==WATCH_RULE_V2 and m!=(n*4+4)//5):
            raise ValueError("Invalid check gate")
        attempts=check["attempt_count"]
        if not 1<=attempts<=WINDOW_MAX_ATTEMPTS or not 0<=check["transport_failures"]<=attempts or not 0<=check["stale_rows"]+check["missing_trade_rows"]<=attempts*MAX_WATCH or min(check["stale_rows"],check["missing_trade_rows"])<0:
            raise ValueError("Invalid acquisition diagnostic counts")
        if "opening_policy" in check:
            policy=check["opening_policy"]
            validate_batch_policy(policy,n)
            initial=check["opening_requested"]
            if type(initial) is not int or initial!=(n if policy["mode"]=="full_first" else min(n,WINDOW_FALLBACK_BATCH)):
                raise ValueError("Opening request size does not match selected batch")
            prefix=checks[:index]
            comparable=sum(c.get("watch_rule")==rule and c.get("watch_count")==n and "opening_policy" in c for c in prefix)
            # A full ring may have truncated older evidence. Verify each
            # decision whose complete bounded lookback is still retained.
            if (len(checks)<MAX_CHECKS or comparable>=BATCH_HISTORY) and policy!=batch_policy(prefix,rule,n):
                raise ValueError("Acquisition policy not derived from prior checks")
        d=sessions.get(day)
        if d and (len(d["watch"]["rows"])!=n or min_marks(d["watch"])!=m or d["watch"].get("selection_rule",RULE)!=rule):
            raise ValueError("Check watch does not match frozen session")
        frame=check["frame_at"]; fresh=check["fresh_count"]
        if check["outcome"]=="recorded":
            hit=next((f for f in d["frames"] if f["observed_at"]==frame),None) if d else None
            if not hit or frame in recorded or type(fresh) is not int or fresh!=len(hit["marks"]) or not 1<=fresh<=n or not 0<=(stamp-close.timestamp(frame)).total_seconds()<=60:
                raise ValueError("Recorded check must match one actual frame")
            recorded.add(frame)
        elif frame is not None or (check["outcome"]=="no_fresh_window_marks" and (type(fresh) is not int or fresh!=0)) or (check["outcome"]!="no_fresh_window_marks" and fresh is not None):
            raise ValueError("Failed check cannot masquerade as actual observation")
        prior=stamp
    return checks

def record_capture_check(state,wl,diagnostics,changed,now):
    """Record only the current actual bounded window, never replay old logs."""
    if not session(now) or not diagnostics:
        return state,False
    attempts=[d for d in diagnostics if type(d.get("attempt")) is int and "requested" in d]
    final=diagnostics[-1].get("state")
    if not attempts or final not in CHECK_OUTCOMES or (final=="recorded")!=changed:
        return state,False
    previous=state.get("capture_checks",[])
    if previous and now<=close.timestamp(previous[-1]["checked_at"]):
        return state,False
    def count(reason):
        values=[d.get("source_diagnostics",{}).get("reasons",{}).get(reason,0) for d in attempts]
        if any(type(v) is not int or not 0<=v<=MAX_WATCH for v in values):
            raise ValueError("Invalid raw reason total")
        return sum(values)
    f=state["sessions"][-1]["frames"][-1] if changed else None
    check={"rule":CHECK_RULE,"source":mis.SOURCE,"checked_at":now.isoformat(),
           "watch_rule":wl.get("selection_rule",RULE),"watch_count":len(wl["rows"]),"minimum":min_marks(wl),
           "outcome":final,"fresh_count":len(f["marks"]) if f else 0 if final=="no_fresh_window_marks" else None,
           "frame_at":f["observed_at"] if f else None,"attempt_count":len(attempts),
           "transport_failures":sum(d.get("state")=="transport_unavailable" for d in attempts),
           "stale_rows":count("stale_trade"),"missing_trade_rows":count("missing_trade_price")}
    opening=attempts[0].get("opening_policy")
    if opening is not None:
        if opening!=batch_policy(previous,check["watch_rule"],check["watch_count"]):
            raise ValueError("Opening acquisition policy changed after request")
        check.update(opening_policy=opening,opening_requested=attempts[0]["requested"])
    result=dict(state,capture_checks=(previous+[check])[-MAX_CHECKS:])
    validate(result,now)
    return result,True

def validate(state,now):
    if (not isinstance(state,dict) or any(state.get(k)!=v for k,v in empty().items() if k!="sessions")
        or state.get("real_orders") is not False or state.get("production_eligible") is not False or not isinstance(state.get("sessions"),list)):
        raise ValueError("Invalid isolated intraday ledger")
    prior_day=None
    prior_pairs=[]
    seen_adaptive=False
    seen_v2=False
    seen_staged=False
    seen_window=False
    for day in state["sessions"]:
        date=close.date(day["day"])
        if prior_day is not None and date<=prior_day:
            raise ValueError("Nonmonotonic trading day")
        wl=day["watch"]
        if not 1<=(date-close.date(wl["baseline_day"])).days<=4:
            raise ValueError("Invalid watch date")
        v2=wl.get("selection_rule")==WATCH_RULE_V2
        if v2:
            seen_v2=True
            counts=[wl.get(k) for k in ("eligible_count","market_covered","market_universe")]
            if (not all(type(n) is int for n in counts) or not 1<=len(wl["rows"])==min(MAX_WATCH,counts[0])
                or not len(wl["rows"])<=counts[0]<=counts[1]<=counts[2] or counts[1]<30 or counts[1]*5<counts[2]*3):
                raise ValueError("Invalid diversified watch coverage")
        elif seen_v2 or "selection_rule" in wl or not 1<=len(wl["rows"])<=LEGACY_MAX_WATCH:
            raise ValueError("Invalid legacy watch or selection downgrade")
        frames=day["frames"]
        if not isinstance(frames,list) or not 1<=len(frames)<=MAX_FRAMES:
            raise ValueError("Invalid frame count")
        liquidity=wl.get("liquidity")
        activity=wl.get("activity")
        if "liquidity" in wl and "activity" in wl:
            raise ValueError("Cannot claim independent and same-report activity together")
        evidence=liquidity if "liquidity" in wl else activity
        if "liquidity" in wl or "activity" in wl:
            if ("activity" in wl and (not isinstance(activity,dict) or activity.get("rule")!=ACTIVITY_RULE
                or activity.get("independent_close_check") is not False or set(activity)!={"rule","report_day","source","fetched_at","report_sha256","matched_count","independent_close_check"})):
                raise ValueError("Invalid same-report activity provenance")
            if (not v2 or not isinstance(evidence,dict) or evidence.get("rule")!=(ACTIVITY_RULE if "activity" in wl else LIQUIDITY_RULE)
                or evidence.get("report_day")!=wl["baseline_day"] or evidence.get("source")!=liquidity_source(wl["baseline_day"])
                or not close.HEX.fullmatch(evidence.get("report_sha256",""))
                or type(evidence.get("matched_count")) is not int or not MAX_WATCH<=evidence["matched_count"]<=wl["eligible_count"]
                or evidence["matched_count"]*5<wl["eligible_count"]*4):
                raise ValueError("Invalid liquidity evidence")
            fetched=close.timestamp(evidence["fetched_at"])
            local=fetched.astimezone(close.TZ)
            if (fetched>close.timestamp(day["frames"][0]["observed_at"]) or local.date()<close.date(wl["baseline_day"])
                or (local.date()==close.date(wl["baseline_day"]) and local.time()<dt.time(13,30))):
                raise ValueError("Liquidity report not available before observation")
        for code,r in wl["rows"].items():
            if ("prior_trade_count" in r)!=(evidence is not None) or (evidence is not None and (type(r["prior_trade_count"]) is not int or r["prior_trade_count"]<=0)):
                raise ValueError("Invalid prior transaction count")
            if not close.CODE.fullmatch(code) or not close.valid_isin(r["isin"]) or not close.positive(r["close"]):
                raise ValueError("Invalid watch identity")
        previous=None
        last_marks={}
        for idx,f in enumerate(frames):
            t=close.timestamp(f["observed_at"])
            if t>now or t.astimezone(close.TZ).date()!=date or not session(t) or (previous is not None and t<=previous):
                raise ValueError("Invalid observation time")
            if (not close.HEX.fullmatch(f.get("identity_sha256","")) or not close.HEX.fullmatch(f.get("snapshot_sha256",""))
                or not f["marks"] or not set(f["marks"])<=set(wl["rows"])):
                raise ValueError("Missing marks")
            for code,q in f["marks"].items():
                stamp=close.timestamp(q["quote_time"])
                if (not session(stamp) or stamp.astimezone(close.TZ).date()!=date or not 0<=(t-stamp).total_seconds()<=MAX_AGE
                    or not close.positive(q["price"]) or (code in last_marks and stamp<=last_marks[code])
                    or (previous is not None and stamp<=previous)):
                    raise ValueError("Stale or repeated quote")
                last_marks[code]=stamp
            if "capture_window" in f:
                seen_window=True
                if f["marks"]!=window_marks(f["capture_window"],wl,t,previous):
                    raise ValueError("Capture window marks not reproducible")
            elif seen_window:
                raise ValueError("Capture window policy downgrade")
            if "adaptive" in f:
                seen_adaptive=True
                expected_plan,expected_adaptive=adaptive_plan(wl,f["marks"],prior_pairs)
                if f["plan"]!=expected_plan or f["adaptive"]!=expected_adaptive:
                    raise ValueError("Adaptive decision not reproducible from prior mature pairs")
            elif v2 or seen_adaptive or f["plan"]!=plan(wl,f["marks"]):
                raise ValueError("Legacy plan not reproducible or policy downgrade")
            if "staged" in f:
                seen_staged=True
                if "adaptive" not in f or f["staged"]!=staged_plan(f["plan"]):
                    raise ValueError("Staged plan not prospectively reproducible")
            elif seen_staged:
                raise ValueError("Staged policy downgrade")
            # Close a matched trial only after validating the current decision:
            # even its outcome is unavailable to that decision, avoiding overlap.
            if idx>=2 and idx%3==2:
                result=pair_outcome(*frames[idx-2:idx+1])
                if result is not None:
                    prior_pairs.append(result)
            previous=t
        prior_day=date
    validate_capture_checks(state,now)
    validate_opening_readiness(state,now)
    return state

def advance(state,snapshot,ref,payload,now,minimum=close.MINIMUM_ROWS,*,window=None,liquidity_archive=None):
    validate(state,now)
    if not session(now):
        return state,False
    today=now.astimezone(close.TZ).date().isoformat()
    sessions=state["sessions"]
    old=sessions[-1] if sessions and sessions[-1]["day"]==today else None
    wl=watch_for_session(snapshot,ref,now,old,minimum,liquidity_archive=liquidity_archive)
    if wl is None:
        return state,False
    # Freeze prior-close universe for this session; never rewrite its history.
    if old and old["watch"]!=wl:
        return state,False
    frames=old["frames"] if old else []
    if len(frames)>=MAX_FRAMES:
        return state,False
    previous=close.timestamp(frames[-1]["observed_at"]) if frames else None
    if previous is not None and now<=previous:
        return state,False
    if window is not None:
        current=window_marks(window,wl,now,previous)
    else:
        current=marks(payload,wl,now)
        if previous is not None:
            current={k:q for k,q in current.items() if close.timestamp(q["quote_time"])>previous}
    if not current:
        return state,False
    decision,adaptive=adaptive_plan(wl,current,paired_history(sessions))
    frame={"observed_at":now.isoformat(),"identity_sha256":ref["source_sha256"],
           "snapshot_sha256":close.digest(snapshot),"marks":current,"plan":decision,"adaptive":adaptive,"staged":staged_plan(decision)}
    if window is not None:
        frame["capture_window"]=window
    day={"day":today,"watch":wl,"frames":frames+[frame]}
    result=dict(state,sessions=(sessions[:-1] if old else sessions)+[day])
    validate(result,now)
    return result,True

def report(state,now):
    validate(state,now)
    current=state["sessions"][-1] if state["sessions"] else None
    frames=current["frames"] if current else []
    outcomes=[p for day in state["sessions"] for i in range(len(day["frames"])-2)
              if (p:=outcome(*day["frames"][i:i+3])) is not None]
    pairs=paired_history(state["sessions"])
    return {"scope":SCOPE,"rule":RULE,"observed_sessions":len(state["sessions"]),
            "adaptive_rule":ADAPTIVE_RULE,"completed_matched_pairs":len(pairs),"next_policy":policy(pairs),
            "staged":staged_history(state["sessions"],now),
            "last_day":current["day"] if current else None,
            "last_observation":frames[-1] if frames else None,"completed_proxy_trials":len(outcomes),
            "last_proxy_pnl":outcomes[-1] if outcomes else None,"virtual_cash_per_trial":CASH,
            "max_plan_allocation":SLOT*5,"real_orders":False,"execution_verified":False,
            "production_eligible":False,"portfolio_performance_verified":False}

def mobile_summary(state, now, release_sha):
    """Recompute read-only display evidence from the immutable isolated ledger."""
    import re
    if not re.fullmatch(r"[0-9a-f]{40}", release_sha or ""):
        raise ValueError("Release SHA required")
    base=report(state,now)
    days=state["sessions"]
    latest=days[-1] if days else None
    frames=latest["frames"] if latest else []
    last=frames[-1] if frames else None
    picks=last["plan"]["picks"] if last else []
    checks=state.get("capture_checks",[])
    last_check=checks[-1] if checks and (not last or close.timestamp(checks[-1]["checked_at"])>=close.timestamp(last["observed_at"])) else None
    opening=state.get("opening_readiness")
    if opening and any(close.timestamp(opening["checked_at"])<=close.timestamp(t) for t in
                       (last["observed_at"] if last else None,last_check["checked_at"] if last_check else None) if t):
        opening=None
    watch_rule=WATCH_RULE_V2 if opening and opening["watch_count"] else None if opening else last_check["watch_rule"] if last_check else latest["watch"].get("selection_rule",RULE) if latest else None
    watch_count=opening["watch_count"] if opening else last_check["watch_count"] if last_check else len(latest["watch"]["rows"]) if latest else 0
    next_batch=dict(watch_rule=watch_rule,watch_count=watch_count,policy=batch_policy(checks,watch_rule,watch_count)) if watch_count else None
    return {"schema_version":1,"scope":SCOPE,"rule":RULE,"release_sha":release_sha,
            "generated_at":now.astimezone(close.TZ).isoformat(),"source":mis.SOURCE,"ledger_sha256":close.digest(state),
            "observed_sessions":base["observed_sessions"],"observed_frames":sum(len(d["frames"]) for d in days),
            "last_day":base["last_day"],"last_observed_at":last["observed_at"] if last else None,
            "last_frame_count":len(frames),"watch_count":len(latest["watch"]["rows"]) if latest else 0,
            "marks_count":len(last["marks"]) if last else 0,
            "watch_selection_rule":latest["watch"].get("selection_rule",RULE) if latest else None,
            "watch_min_marks":min_marks(latest["watch"]) if latest else 0,
            "watch_market_covered":latest["watch"].get("market_covered") if latest else None,
            "watch_market_universe":latest["watch"].get("market_universe") if latest else None,
            "watch_eligible_count":latest["watch"].get("eligible_count") if latest else None,
            "watch_liquidity":({k:latest["watch"]["liquidity"][k] for k in ("rule","report_day","matched_count")}
                               if latest and "liquidity" in latest["watch"] else None),
            "watch_activity":({k:latest["watch"]["activity"][k] for k in ("rule","report_day","matched_count","independent_close_check")}
                               if latest and "activity" in latest["watch"] else None),
            "latest_capture_check":last_check,"next_capture_policy":next_batch,"opening_readiness":opening,
            "plan_state":last["plan"]["state"] if last else "waiting_first_observation",
            "pick_codes":picks,"previous_picks":frames[-2]["plan"]["picks"] if len(frames)>1 else None,
            "completed_proxy_trials":base["completed_proxy_trials"],"last_proxy_pnl":base["last_proxy_pnl"],
            "adaptive_rule":ADAPTIVE_RULE,"completed_matched_pairs":base["completed_matched_pairs"],"staged":base["staged"],
            "next_policy":base["next_policy"],"last_decision_policy":last["adaptive"]["policy"] if last and "adaptive" in last else None,
            "virtual_cash_per_trial":CASH,"slot_budget":SLOT,"max_plan_allocation":SLOT*5,
            "planned_budget_cap":SLOT*len(picks),"unallocated_budget":CASH-SLOT*len(picks),
            "real_orders":False,"execution_verified":False,"production_eligible":False,
            "portfolio_performance_verified":False}

def capture_with_retry(state,snapshot,ref,wl,*,clock=None,fetch=None,sleep=None,minimum=close.MINIMUM_ROWS):
    """At most three independent requests only while no fresh usable mark exists.
    Never combine quotes from different requests or relax freshness/identity gates.
    A single valid partial observation is recorded immediately.
    """
    clock=clock or (lambda:dt.datetime.now(close.TZ))
    fetch=fetch or mis.fetch_quotes
    sleep=sleep or time.sleep
    diagnostics=[]
    channels=["tse_"+k+".tw" for k in wl["rows"]]
    for attempt in range(1,4):
        now=clock()
        if not session(now):
            diagnostics.append({"attempt":attempt,"state":"outside_session"})
            break
        try:
            payload=fetch(channels)
        except (urllib.error.URLError,TimeoutError):
            diagnostics.append({"attempt":attempt,"state":"transport_unavailable"})
        except json.JSONDecodeError:
            diagnostics.append({"attempt":attempt,"state":"invalid_json"})
        else:
            now=clock()
            valid=marks(payload,wl,now) if session(now) else {}
            last=state["sessions"][-1] if state["sessions"] else None
            if last and last["day"]==now.astimezone(close.TZ).date().isoformat():
                previous=close.timestamp(last["frames"][-1]["observed_at"])
                usable={k:q for k,q in valid.items() if close.timestamp(q["quote_time"])>previous}
            else:
                usable=valid
            entry={"attempt":attempt,"state":"fresh_usable" if usable else "no_fresh_usable",
                   "requested":len(channels),"source_fresh":payload.get("fresh",len(payload.get("rows",[]))),
                   "valid_marks":len(valid),"new_marks":len(usable),"min_marks":min_marks(wl),
                   "source_diagnostics":payload.get("diagnostics",{})}
            diagnostics.append(entry)
            if usable:
                result,changed=advance(state,snapshot,ref,payload,now,minimum)
                entry["state"]="recorded" if changed else "replay_or_watch_guard"
                return result,changed,diagnostics
        if attempt<3:
            sleep(5)
    return state,False,diagnostics

def acquisition_order(wl,checks,start):
    """Rotate request priority, never the frozen stock universe or strategy.

    Count only prior same-session, same-scope actual acquisition checks.
    A coprime stride spreads early request opportunities even across failed
    windows; a failed/empty window still consumes its priority position.
    No quote prices, candidate ranking, or future outcomes enter this order.
    """
    codes=sorted(wl["rows"])
    n=len(codes)
    if not n:
        return codes,0
    day=start.astimezone(close.TZ).date()
    scope=wl.get("selection_rule",RULE)
    completed=sum(c["watch_rule"]==scope and c["watch_count"]==n and
                  close.timestamp(c["checked_at"]).astimezone(close.TZ).date()==day and
                  close.timestamp(c["checked_at"])<start for c in checks)
    stride=max(1,n//3)
    while math.gcd(stride,n)!=1:
        stride+=1
    offset=(completed*stride)%n
    return codes[offset:]+codes[:offset],offset


def recovery_batch(wl, checks, start):
    """Use only earlier compatible acquisition checks, never price evidence.

    When repeated transport losses have consumed the request budget, begin
    the *follow-up* subset requests at eight symbols rather than waiting
    for another failed ten-symbol subset. Keep the independently selected
    initial full/split request and every existing time/coverage limit.
    """
    n=len(wl["rows"])
    scope=wl.get("selection_rule",RULE)
    recent=[c for c in checks if c["watch_rule"]==scope and c["watch_count"]==n
            and close.timestamp(c["checked_at"])<start][-5:]
    stressed=sum(c["transport_failures"]>=2 and
                 (c["fresh_count"] is None or c["fresh_count"]<min_marks(wl)) for c in recent)
    return WINDOW_TRANSPORT_BATCH if n>WINDOW_FALLBACK_BATCH and len(recent)==5 and stressed>=3 else WINDOW_FALLBACK_BATCH


def capture_bounded_window(state,snapshot,ref,wl,*,clock=None,fetch=None,sleep=None,minimum=close.MINIMUM_ROWS,liquidity_archive=None):
    """Collect only same-source trade observations within a fixed live window.
    Query insufficient/soon-expiring identities again, no cross-window reuse.
    Stop at the unchanged coverage threshold or hard request/time limits.
    """
    clock=clock or (lambda:dt.datetime.now(close.TZ))
    fetch=fetch or (lambda channels:mis.fetch_quotes(channels,timeout=WINDOW_FETCH_TIMEOUT))
    sleep=sleep or time.sleep
    start=clock()
    diagnostics=[]
    if not session(start):
        return state,False,[{"state":"outside_session"}]
    validate(state,start)
    last=state["sessions"][-1] if state["sessions"] else None
    previous=close.timestamp(last["frames"][-1]["observed_at"]) if last and last["day"]==start.astimezone(close.TZ).date().isoformat() else None
    if previous is not None and start<=previous:
        return state,False,[{"state":"replay_guard"}]
    window={"rule":WINDOW_RULE,"source":mis.SOURCE,"started_at":start.isoformat(),"attempts":[]}
    opening=batch_policy(state.get("capture_checks",[]),wl.get("selection_rule",RULE),len(wl["rows"]))
    # Keep request order independent of prices and strategy, but avoid
    # permanent early-request advantage for alphabetically low symbols.
    order,rotation_offset=acquisition_order(wl,state.get("capture_checks",[]),start)
    priority={code:rank for rank,code in enumerate(order)}
    requested_counts=Counter()
    fallback_batch=recovery_batch(wl,state.get("capture_checks",[]),start)
    for attempt in range(1,WINDOW_MAX_ATTEMPTS+1):
        before=clock()
        if not session(before) or not 0<=(before-start).total_seconds()<=WINDOW_MAX_SECONDS-WINDOW_REQUEST_RESERVE:
            break
        available=window_marks(window,wl,before,previous)
        if len(available)>=min_marks(wl):
            break
        # Refresh quotes with less than the request reserve remaining, otherwise
        # ask only for currently missing identities. Preserve fixed daily watch.
        requested=[k for k in order if k not in available or (before-close.timestamp(available[k]["quote_time"])).total_seconds()>MAX_AGE-WINDOW_REQUEST_RESERVE]
        if not requested:
            break
        # Initial full-scope read, then bounded rotating sub-batches. A failed
        # or stale response does not starve the other identities, and no
        # separate source or relaxed freshness is introduced.
        if attempt>1 or opening["mode"]=="split_first":
            requested=sorted(requested,key=lambda k:(requested_counts[k],priority[k]))[:WINDOW_FALLBACK_BATCH if attempt==1 else fallback_batch]
        requested_counts.update(requested)
        entry={"attempt":attempt,"requested":len(requested),"min_marks":min_marks(wl),"batch_mode":"full" if attempt==1 and opening["mode"]=="full_first" else "rotating_subset"}
        if attempt==1:
            entry["opening_policy"]=opening
            entry["request_rotation_offset"]=rotation_offset
            entry["initial_followup_batch_size"]=fallback_batch
        try:
            payload=fetch(["tse_"+k+".tw" for k in requested])
        except urllib.error.HTTPError as exc:
            # Do not retry an explicit refusal/rate limit or a server-directed
            # wait within this burst. Keep the existing ledger reason stable.
            # Log only a fixed reason, not URL, headers, or response content.
            directed_wait=bool(exc.headers and exc.headers.get("Retry-After"))
            stop=exc.code in (401,403,429) or 300<=exc.code<400 or directed_wait
            entry.update(state="transport_unavailable",
                         transport_reason="rate_limited" if exc.code==429 else
                         "source_refused" if exc.code in (401,403) or 300<=exc.code<400 else
                         "server_directed_wait" if directed_wait else "http_error",
                         transport_stop=stop)
        except (urllib.error.URLError,TimeoutError,ConnectionError) as exc:
            reason=getattr(exc,"reason",exc)
            entry.update(state="transport_unavailable",
                         transport_reason="timeout" if isinstance(reason,TimeoutError) else "connection_unavailable",
                         transport_stop=False)
        except json.JSONDecodeError:
            entry["state"]="invalid_json"
        else:
            now=clock()
            if now<before or not session(now) or not 0<=(now-start).total_seconds()<=WINDOW_MAX_SECONDS:
                entry["state"]="window_expired"
                diagnostics.append(entry)
                return state,False,diagnostics
            try:
                receipt=close.timestamp(payload["as_of"])
            except (KeyError,TypeError,ValueError):
                receipt=None
            prior_receipt=close.timestamp(window["attempts"][-1]["received_at"]) if window["attempts"] else None
            if receipt is None or not before<=receipt<=now or (prior_receipt is not None and receipt<=prior_receipt):
                entry["state"]="invalid_receipt"
            else:
                valid=marks(payload,wl,now)
                valid={k:q for k,q in valid.items() if k in requested and (previous is None or close.timestamp(q["quote_time"])>previous)}
                window["attempts"].append({"received_at":receipt.isoformat(),"requested":requested,"marks":valid})
                entry.update(state="observed",source_fresh=payload.get("fresh",len(payload.get("rows",[]))),valid_marks=len(valid),
                             window_marks=len(window_marks(window,wl,now,previous)),source_diagnostics=payload.get("diagnostics",{}))
        now=clock()
        entry["request_elapsed_seconds"]=round((now-before).total_seconds(),3)
        diagnostics.append(entry)
        if now<before or not session(now) or not 0<=(now-start).total_seconds()<=WINDOW_MAX_SECONDS:
            return state,False,diagnostics+[{"state":"window_expired"}]
        if entry.get("transport_stop"):
            break
        # Both successful responses and timeouts already spend part (or all)
        # of the start-to-start pacing interval. A second full idle wait can
        # expire otherwise valid trade marks while waiting for other identities.
        # Keep >=5s between starts, no more than five requests, the same 40s
        # deadline, and stop on explicit refusals or directed waits above.
        delay=max(0,WINDOW_RETRY_SECONDS-(now-before).total_seconds())
        if entry["state"]=="transport_unavailable" and len(requested)<=WINDOW_FALLBACK_BATCH:
            fallback_batch=WINDOW_TRANSPORT_BATCH
        if len(window_marks(window,wl,now,previous))>=min_marks(wl) or attempt==WINDOW_MAX_ATTEMPTS or (now-start).total_seconds()+delay>WINDOW_MAX_SECONDS-WINDOW_REQUEST_RESERVE:
            break
        if delay:
            sleep(delay)
    decision=clock()
    if not session(decision) or not 0<=(decision-start).total_seconds()<=WINDOW_MAX_SECONDS:
        return state,False,diagnostics+[{"state":"window_expired"}]
    current=window_marks(window,wl,decision,previous)
    # Log only distinct validated receipt identities, not their prices. This
    # separates source coverage from trades that expired or conflicted before
    # the common decision cutoff; the latter never count as current marks.
    received_codes={code for receipt in window["attempts"] for code in receipt["marks"]}
    quality={"distinct_receipt_marks":len(received_codes),
             "expired_or_conflicted_at_decision":len(received_codes-set(current))}
    if not current:
        return state,False,diagnostics+[{"state":"no_fresh_window_marks","window_marks":0,"min_marks":min_marks(wl),**quality}]
    result,changed=advance(state,snapshot,ref,None,decision,minimum,window=window,liquidity_archive=liquidity_archive)
    diagnostics.append({"state":"recorded" if changed else "replay_or_watch_guard","window_marks":len(current),
                        "min_marks":min_marks(wl),"receipts":len(window["attempts"]),"elapsed_seconds":round((decision-start).total_seconds(),3),**quality})
    return result,changed,diagnostics

def run_session_burst(observe, *, clock=lambda:dt.datetime.now(close.TZ), sleep=time.sleep):
    """Run up to three independent observations, even if the scheduler is late.

    The gap is larger than the freshness window. Each call starts afresh,
    reloads the persisted ledger, and uses the existing live source and gates.
    No synthetic time, quote reuse, or backfill is permitted. Preopen and
    out-of-session invocations are still single calls.
    """
    started=clock()
    result=observe()
    if not session(started) or result is False:
        return 1
    day=started.astimezone(close.TZ).date()
    count=1
    for _ in range(SESSION_BURST_ATTEMPTS-1):
        ended=clock()
        if ended<started or ended.astimezone(close.TZ).date()!=day or not session(ended):
            break
        # Leave time for the complete independent bounded observation window.
        earliest=ended+dt.timedelta(seconds=SESSION_BURST_GAP_SECONDS)
        if not session(earliest+dt.timedelta(seconds=WINDOW_MAX_SECONDS)):
            break
        sleep(SESSION_BURST_GAP_SECONDS)
        started=clock()
        if started<earliest or started.astimezone(close.TZ).date()!=day or not session(started+dt.timedelta(seconds=WINDOW_MAX_SECONDS)):
            break
        count+=1
        if observe() is False:
            break
    return count


class BurstIdentityReference:
    """In-memory, bounded same-day identity reuse; no market price reuse.

    Every independent observation still loads the ledger and close snapshot,
    validates official identity, and makes new live quote requests. A fresh
    identity request is required at the start of each process or after expiry.
    """
    def __init__(self, *, clock=None, fetch=None, minimum=close.MINIMUM_ROWS):
        self.clock=clock or (lambda:dt.datetime.now(close.TZ))
        self.fetch=fetch or close.verify_live
        self.minimum=minimum
        self.reference=None

    def get(self):
        now=self.clock()
        if self.reference is not None:
            retrieved=close.timestamp(self.reference["retrieved_at"])
            age=(now-retrieved).total_seconds()
            if age<0:
                raise ValueError("Burst identity clock rollback")
            if retrieved.astimezone(close.TZ).date()==now.astimezone(close.TZ).date() and age<=BURST_IDENTITY_MAX_AGE:
                close.reference_rows(self.reference,now,self.minimum)
                print("TWSE burst: reuse validated identity only; age seconds",round(age,3))
                return self.reference
        ref=self.fetch()
        observed=self.clock()
        close.reference_rows(ref,observed,self.minimum)
        if not 0<=(observed-close.timestamp(ref["retrieved_at"])).total_seconds()<=BURST_IDENTITY_MAX_AGE:
            raise ValueError("Burst identity not freshly retrieved")
        self.reference=ref
        return ref


def run_once(args, *, identity=None, independent_probe=None):
    now=dt.datetime.now(close.TZ)
    state=json.loads(args.ledger.read_text()) if args.ledger.exists() else empty()
    validate(state,now)
    if args.summary:
        result=mobile_summary(state,now,args.release_sha)
        args.summary.write_bytes(close.canonical(result))
        print(json.dumps(result,ensure_ascii=False))
        return
    if args.preopen and preopen(now):
        try: ref=close.verify_live()
        except (OSError,ValueError,urllib.error.URLError,TimeoutError) as exc:
            print("Preopen listed identity unavailable:",type(exc).__name__)
            ref=None
        try:
            snapshot=json.loads(args.snapshot.read_text())
            prepared=prepare_opening(snapshot,ref,dt.datetime.now(close.TZ))
        except (OSError,ValueError,urllib.error.URLError,TimeoutError) as exc:
            print("Preopen verified baseline unavailable:",type(exc).__name__)
            prepared=dict(status="blocked_baseline" if ref else "blocked_identity",watch=None,archive_repaired=False)
        now=dt.datetime.now(close.TZ)
        state,changed=record_opening_readiness(state,prepared,now)
        if changed:
            temp=args.ledger.with_suffix(".tmp")
            temp.write_bytes(close.canonical(state));temp.replace(args.ledger)
        print("TWSE preopen readiness:",json.dumps(state.get("opening_readiness"),ensure_ascii=False))
        return
    if not session(now):
        print("TWSE intraday: outside regular observation window; no new observation")
        return
    if state["sessions"] and state["sessions"][-1]["day"]==now.date().isoformat() and len(state["sessions"][-1]["frames"])>=MAX_FRAMES:
        print("TWSE intraday: existing daily observation capacity reached; no additional requests")
        return False
    ref=identity.get() if identity is not None else close.verify_live()
    snapshot=json.loads(args.snapshot.read_text())
    now=dt.datetime.now(close.TZ)
    old=state["sessions"][-1] if state["sessions"] and state["sessions"][-1]["day"]==now.date().isoformat() else None
    baseline=watch_for_session(snapshot,ref,now,old)
    liquidity_archive=None
    if baseline and (old is None or any(k in old["watch"] for k in ("liquidity","activity"))):
        # Read the existing official archive, never add an extra live request.
        archived=ARCHIVE_ROOT/(baseline["baseline_day"].replace("-","")+".json")
        try:
            if archived.stat().st_size<=4_000_000:
                liquidity_archive=json.loads(archived.read_text(encoding="utf-8"))
        except (OSError,ValueError) as exc:
            print("Prior liquidity archive unavailable:",type(exc).__name__)
    wl=watch_for_session(snapshot,ref,now,old,liquidity_archive=liquidity_archive)
    if not wl or not session(now) or (old and old["watch"]!=wl):
        print("TWSE intraday: no eligible bounded watch list")
        return
    previous = close.timestamp(old["frames"][-1]["observed_at"]) if old else None
    # Reuse one verified same-origin TLS connection only within this bounded
    # observation; no reuse across the 75-second independent burst intervals.
    with mis.QuoteWindowTransport(timeout=WINDOW_FETCH_TIMEOUT) as transport:
        state,changed,diagnostics=capture_bounded_window(
            state,snapshot,ref,wl,fetch=transport.fetch,liquidity_archive=liquidity_archive)
    now=dt.datetime.now(close.TZ)
    print("TWSE intraday capture diagnostics:",json.dumps(diagnostics,ensure_ascii=False,sort_keys=True))
    state,check_changed=record_capture_check(state,wl,diagnostics,changed,now)
    if changed or check_changed:
        temp=args.ledger.with_suffix(".tmp")
        temp.write_bytes(close.canonical(state)); temp.replace(args.ledger)
    print("TWSE intraday capture:",changed,json.dumps(report(state,now),ensure_ascii=False))
    print("TWSE acquisition check recorded:",check_changed)
    if any(d.get("transport_stop") is True for d in diagnostics):
        print("TWSE burst stopped after explicit source refusal or directed wait; no further requests this invocation")
        return False
    # Optional independent source capability test, isolated from every ledger,
    # suggested action and simulated fill. No cross-source coverage arithmetic.
    # A completed sufficient MIS window needs no additional provider requests.
    if diagnostics[-1].get("window_marks", 0) < min_marks(wl):
        provider = independent.BurstProbe() if independent_probe is None else independent_probe
        probe = provider.check(list(wl["rows"]), min_marks(wl), previous=previous)
        if probe is None:
            print("Independent feed: skipped further requests after", provider.stop_reason)
        else:
            print("Independent feed capability:", json.dumps(probe, sort_keys=True))

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--ledger",type=Path,default=Path("data/listed-intraday.json"))
    p.add_argument("--snapshot",type=Path,default=Path("data/quotes.json"))
    p.add_argument("--summary",type=Path)
    p.add_argument("--preopen",action="store_true")
    p.add_argument("--session-burst",action="store_true")
    p.add_argument("--release-sha")
    args=p.parse_args()
    if bool(args.summary)!=bool(args.release_sha):
        p.error("summary and release-sha must be supplied together")
    if args.session_burst and args.summary:
        p.error("session burst cannot generate a release summary")
    if args.session_burst:
        identity=BurstIdentityReference()
        independent_probe=independent.BurstProbe()
        count=run_session_burst(lambda:run_once(args,identity=identity,independent_probe=independent_probe))
        print("TWSE independent observation invocations:",count)
    else:
        run_once(args)

if __name__=="__main__":
    main()
