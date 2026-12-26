"""Read-only TWSE raw daily-report research; never authorizes investment picks.

Four-digit venue codes are not historical ordinary-share identity evidence.
Backfilled reports do not prove original publication timestamps. Raw closing
prices lack a verified complete corporate-action ledger, costs and execution.
This module quantifies real-data readiness and nonoverlapping raw-price
baseline errors; it cannot produce total-return labels or trade P&L.
"""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
from urllib.parse import urlsplit, parse_qs

TZ = timezone(timedelta(hours=8))
HORIZONS = (1, 5, 20, 126)
CODE = re.compile(r"[1-9][0-9]{3}")
DAYFILE = re.compile(r"[0-9]{8}\.json")

def verified_report(payload, path, as_of, min_rows=700):
    day = datetime.strptime(path.stem,"%Y%m%d").date()
    if day > as_of or day.weekday() >= 5 or payload.get("date") != day.isoformat():
        raise ValueError("Report date mismatch")
    source = urlsplit(payload["source"])
    if (source.scheme,source.netloc,source.path) != ("https","www.twse.com.tw","/rwd/zh/afterTrading/MI_INDEX"):
        raise ValueError("Unexpected TWSE report source")
    if parse_qs(source.query) != {"date":[path.stem],"type":["ALLBUT0999"],"response":["json"]}:
        raise ValueError("TWSE report query mismatch")
    fetched = datetime.fromisoformat(payload["fetched_at"])
    if fetched.tzinfo is None or not day <= fetched.astimezone(TZ).date() <= as_of:
        raise ValueError("Invalid archival timestamp")
    title_date = f"{day.year-1911}年{day.month:02d}月{day.day:02d}日"
    title_alt = f"{day.year-1911}年{day.month}月{day.day:02d}日"
    titles = {title_date,title_alt,f"{day.year-1911}年{day.month}月{day.day}日",f"{day.year-1911}年{day.month:02d}月{day.day}日"}
    matches=[]
    for table in payload["tables"]:
        fields=table.get("fields",[])
        title=table.get("title","")
        if all(k in fields for k in ("證券代號","證券名稱","成交股數","收盤價")) and "每日收盤行情" in title:
            if not any(title.startswith(x+" ") for x in titles):
                raise ValueError("Official table title date mismatch")
            if len(set(fields)) != len(fields):
                raise ValueError("Duplicate table fields")
            matches.append(table)
    if len(matches)!=1:
        raise ValueError("Ambiguous or missing daily close table")
    table=matches[0]
    if not isinstance(table["data"],list) or len(table["data"])<min_rows:
        raise ValueError("Unexpectedly incomplete daily report")
    fields=table["fields"]
    selected = [fields.index(k) for k in ("證券代號","證券名稱","成交股數","收盤價")]
    counts=Counter()
    rows={}
    for row in table["data"]:
        if not isinstance(row,list) or len(row)!=len(fields):
            raise ValueError("Malformed official table row")
        code,name,volume,close=(str(row[i]).strip() for i in selected)
        if not CODE.fullmatch(code):
            continue
        counts[code]+=1
        try:
            value=float(close.replace(",",""))
            traded=int(volume.replace(",",""))
            if name and math.isfinite(value) and value>0 and traded>0:
                rows[code]=(name,value)
        except (ValueError,OverflowError):
            continue
    rows={k:v for k,v in rows.items() if counts[k]==1}
    return day,rows,len(table["data"])

def preceding_weekday(day):
    day -= timedelta(days=1)
    while day.weekday()>=5:
        day -= timedelta(days=1)
    return day

def contiguous_recent(reports):
    if not reports:
        return []
    out=[]
    day=max(reports)
    while day in reports:
        out.append((day,reports[day]))
        day=preceding_weekday(day)
    # Missing weekdays (including unverified holidays) stop the segment.
    return list(reversed(out))

def contiguous_segments(reports):
    """Partition all evidence; never assume a missing weekday is a holiday."""
    segments=[]
    for day,rows in sorted(reports.items()):
        if not segments or preceding_weekday(day)!=segments[-1][-1][0]:
            segments.append([])
        segments[-1].append((day,rows))
    return segments

def same_name(segment, code, name):
    return all(code in rows and rows[code][0]==name for _,rows in segment)

# Predeclared research-only calibration. No hyperparameter selection on test data.
CAL_MIN_FOLDS = 3
CAL_MIN_ROWS = 300
CAL_CLIP = 0.25
CAL_RIDGE = 0.0025

def clip_return(value):
    return max(-CAL_CLIP,min(CAL_CLIP,value))

def fit_prior_calibration(prior, signal_date, min_folds, min_rows):
    # Each completed historical date fold has equal weight; never count thousands
    # of correlated cross-sectional observations as independent time folds.
    if any(f["outcome_date"] > signal_date for f in prior):
        raise ValueError("Training outcome has not matured")
    usable=[f for f in prior if f["rows"]]
    count=sum(len(f["rows"]) for f in usable)
    if len(usable)<min_folds or count<min_rows:
        return None
    per_fold=[]
    for f in usable:
        pairs=[(clip_return(x),clip_return(y)) for x,y in f["rows"]]
        n=len(pairs)
        per_fold.append((sum(x for x,_ in pairs)/n,
                         sum(y for _,y in pairs)/n,
                         sum(x*x for x,_ in pairs)/n,
                         sum(x*y for x,y in pairs)/n))
    mx,my,mxx,mxy=(sum(v[i] for v in per_fold)/len(per_fold) for i in range(4))
    slope=(mxy-mx*my)/(max(0.,mxx-mx*mx)+CAL_RIDGE)
    intercept=my-slope*mx
    return {"intercept":intercept,"slope":slope,
            "training_folds":len(usable),"training_raw_outcomes":count,
            "last_training_outcome_date":max(f["outcome_date"] for f in usable).isoformat()}

def calibrate(model, estimate):
    return clip_return(model["intercept"]+model["slope"]*clip_return(estimate))

def prior_error_radius(prior_residuals):
    # Exploratory empirical residual bound, not a calibrated financial interval.
    # Only earlier held-out date folds, never current fold residuals.
    if len(prior_residuals)<3:
        return None
    fold_q=[]
    for values in prior_residuals:
        if not values:
            continue
        ordered=sorted(values)
        fold_q.append(ordered[max(0,math.ceil(.90*len(ordered))-1)])
    return max(fold_q) if len(fold_q)>=3 else None

def evaluate(segment,horizon,*,min_calibration_folds=CAL_MIN_FOLDS,min_calibration_rows=CAL_MIN_ROWS):
    return evaluate_segments([segment],horizon,min_calibration_folds=min_calibration_folds,min_calibration_rows=min_calibration_rows)

def evaluate_segments(segments,horizon,*,min_calibration_folds=CAL_MIN_FOLDS,min_calibration_rows=CAL_MIN_ROWS):
    if horizon not in HORIZONS:
        raise ValueError("Unknown research horizon")
    previous=None
    for segment in segments:
        for day,_ in segment:
            if previous is not None and day<=previous:
                raise ValueError("Segments overlap or are not chronological")
            previous=day
        if any(preceding_weekday(b[0])!=a[0] for a,b in zip(segment,segment[1:])):
            raise ValueError("Missing weekday within a research segment")
    folds=[]
    candidates=observed=missing=top_selected=top_observed=0
    top_raw=[]
    prior=[]; calibration_folds=[]; prior_residuals=[]
    for segment in segments:
        for t in range(horizon,len(segment)-horizon,horizon+1):
            current=segment[t][1]
            earlier=segment[t-horizon][1]
            # The entire candidate set is determined strictly from the past window.
            signals=[]
            for code,(name,close) in current.items():
                if same_name(segment[t-horizon:t+1],code,name):
                    signals.append((code,name,close,close/earlier[code][1]-1))
            signals.sort(key=lambda x:(-x[3],x[0]))
            top={x[0] for x in [x for x in signals if x[3]>0][:5]}
            top_selected+=len(top)
            candidates+=len(signals)
            # Train before reading this fold's future outcomes. The previous fold's
            # label ends at most at today's close, while this target starts today.
            model=fit_prior_calibration(prior,segment[t][0],min_calibration_folds,min_calibration_rows)
            radius=prior_error_radius(prior_residuals) if model is not None else None
            calibrated_errors=[]; interval_hits=0; training_pairs=[]
            abs_err=[]; zero_err=[]; top_out=[]
            exit_rows=segment[t+horizon][1]
            for code,name,close,estimate in signals:
                if not same_name(segment[t:t+horizon+1],code,name):
                    missing+=1
                    continue
                actual=exit_rows[code][1]/close-1
                observed+=1
                abs_err.append(abs(actual-estimate))
                zero_err.append(abs(actual))
                training_pairs.append((estimate,actual))
                if model is not None:
                    err=abs(actual-calibrate(model,estimate))
                    calibrated_errors.append(err)
                    if radius is not None and err<=radius:
                        interval_hits+=1
                if code in top:
                    top_observed+=1
                    top_out.append(actual)
            if top_out:
                top_raw.append(sum(top_out)/len(top_out))
            if abs_err:
                folds.append({"signal_date":segment[t][0].isoformat(),
                              "outcome_date":segment[t+horizon][0].isoformat(),
                              "candidate_count":len(signals),
                              "observed_count":len(abs_err),
                              "raw_momentum_mae":sum(abs_err)/len(abs_err),
                              "zero_return_mae":sum(zero_err)/len(zero_err)})
            if calibrated_errors:
                calibration_folds.append({
                    "signal_date":segment[t][0].isoformat(),
                    "outcome_date":segment[t+horizon][0].isoformat(),
                    **model,"candidate_count":len(signals),
                    "observed_count":len(calibrated_errors),
                    "missing_count":len(signals)-len(calibrated_errors),
                    "calibrated_mae":sum(calibrated_errors)/len(calibrated_errors),
                    "zero_mae":sum(zero_err)/len(zero_err),
                    "momentum_mae":sum(abs_err)/len(abs_err),
                    "past_oos_error_radius":radius,
                    "interval_observed_count":len(calibrated_errors) if radius is not None else 0,
                    "interval_hit_count":interval_hits})
                prior_residuals.append(calibrated_errors)
            # Label maturity is explicitly recorded; only use it in future folds.
            if training_pairs:
                prior.append({"outcome_date":segment[t+horizon][0],"rows":training_pairs})
    mean=lambda xs:sum(xs)/len(xs) if xs else None
    interval_n=sum(f["interval_observed_count"] for f in calibration_folds)
    interval_hits=sum(f["interval_hit_count"] for f in calibration_folds)
    calibrated={
        "method":"expanding_date_fold_ridge_calibration_v1",
        "status":"research_oos_only" if calibration_folds else "insufficient_mature_training_folds",
        "minimum_mature_folds":min_calibration_folds,"minimum_training_raw_outcomes":min_calibration_rows,
        "training_clip":CAL_CLIP,"fixed_ridge":CAL_RIDGE,
        "independent_oos_date_folds":len(calibration_folds),
        "oos_raw_outcomes":sum(f["observed_count"] for f in calibration_folds),
        "oos_missing":sum(f["missing_count"] for f in calibration_folds),
        "calibrated_mae":mean([f["calibrated_mae"] for f in calibration_folds]),
        "same_fold_zero_mae":mean([f["zero_mae"] for f in calibration_folds]),
        "same_fold_momentum_mae":mean([f["momentum_mae"] for f in calibration_folds]),
        "exploratory_interval_observations":interval_n,
        "exploratory_interval_hit_rate":interval_hits/interval_n if interval_n else None,
        "uncertainty_verified":False,"production_eligible":False,
        "fold_details":calibration_folds}
    return {"trading_session_horizon":horizon,"independent_date_folds":len(folds),
            "segments_with_complete_windows":sum(len(s)>=2*horizon+1 for s in segments),
            "past_only_candidates":candidates,"observed_raw_outcomes":observed,
            "missing_or_changed_identity_outcomes":missing,
            "raw_momentum_mae":mean([f["raw_momentum_mae"] for f in folds]),
            "zero_return_mae":mean([f["zero_return_mae"] for f in folds]),
            "top5_research_only_selected":top_selected,"top5_observed":top_observed,
            "top5_missing":top_selected-top_observed,
            "top5_equal_fold_mean_observed_raw_change":mean(top_raw),
            "fold_details":folds,"calibration_research":calibrated,"production_eligible":False}

def analyze(archive, as_of):
    reports={}
    invalid=[]
    raw_count=0
    evidence=[]
    names=sorted(p for p in archive.glob("*.json") if DAYFILE.fullmatch(p.name))
    cutoff=as_of-timedelta(days=400)
    for path in names:
        try:
            nominal=datetime.strptime(path.stem,"%Y%m%d").date()
            if not cutoff<=nominal<=as_of:
                continue
            data=path.read_bytes()
            day,rows,count=verified_report(json.loads(data),path,as_of)
            reports[day]=rows
            raw_count+=count
            evidence.append({"date":day.isoformat(),"sha256":hashlib.sha256(data).hexdigest(),
                             "raw_rows":count,"usable_four_digit_rows":len(rows)})
        except (KeyError,ValueError,TypeError,AttributeError,OSError,OverflowError) as exc:
            invalid.append({"file":path.name,"reason":type(exc).__name__})
    segments=contiguous_segments(reports)
    segment=segments[-1] if segments else []
    return {"schema_version":3,"scope":"TWSE raw-close research, four-digit codes not ordinary-share classifications",
            "as_of":as_of.isoformat(),"archived_file_count":len(names),"verified_recent_report_count":len(reports),
            "verified_recent_raw_rows":raw_count,"invalid_recent_reports":invalid,
            "latest_contiguous_weekday_sessions":len(segment),
            "verified_contiguous_segments":len(segments),
            "longest_contiguous_weekday_sessions":max(map(len,segments),default=0),
            "segment_start":segment[0][0].isoformat() if segment else None,
            "segment_end":segment[-1][0].isoformat() if segment else None,
            "latest_usable_four_digit_rows":len(segment[-1][1]) if segment else 0,
            "historical_membership_verified":False,"corporate_actions_verified":False,
            "publication_time_verified":False,"net_return_verified":False,"production_eligible":False,
            "research_horizons":[evaluate_segments(segments,h) for h in HORIZONS],"source_report_hashes":evidence}

def mobile_summary(result, release_sha):
    if not re.fullmatch(r"[0-9a-f]{40}",release_sha or ""):
        raise ValueError("Release SHA required")
    if not result["verified_recent_report_count"]:
        raise ValueError("No verified report evidence")
    horizons=[]
    for h in result["research_horizons"]:
        if h["trading_session_horizon"] not in (5,20,126):
            continue
        c=h["calibration_research"]
        n=c["independent_oos_date_folds"]
        metrics=[c[k] for k in ("calibrated_mae","same_fold_zero_mae","same_fold_momentum_mae")]
        beat=all(isinstance(x,(float,int)) and math.isfinite(x) for x in metrics) and metrics[0]<min(metrics[1:])
        status="insufficient_independent_folds" if n<20 else "research_beats_baselines" if beat else "research_baselines_not_beaten"
        horizons.append({"sessions":h["trading_session_horizon"],"complete_segments":h["segments_with_complete_windows"],
                         "date_folds":h["independent_date_folds"],"oos_folds":n,"oos_rows":c["oos_raw_outcomes"],
                         "missing_oos_rows":c["oos_missing"],"mae":metrics[0],"zero_mae":metrics[1],
                         "momentum_mae":metrics[2],"status":status,"required_oos_folds":20,
                         "production_eligible":False})
    return {"schema_version":1,"scope":"twse_raw_close_multisegment_research_only","release_sha":release_sha,
            "as_of":result["as_of"],"latest_report":result["segment_end"],
            "verified_reports":result["verified_recent_report_count"],"verified_segments":result["verified_contiguous_segments"],
            "latest_segment_sessions":result["latest_contiguous_weekday_sessions"],
            "longest_segment_sessions":result["longest_contiguous_weekday_sessions"],
            "historical_membership_verified":False,"corporate_actions_verified":False,
            "publication_time_verified":False,"net_return_verified":False,"production_eligible":False,
            "horizons":horizons}

def fixture_weekdays(start,n):
    out=[]
    while len(out)<n:
        if start.weekday()<5:
            out.append(start)
        start+=timedelta(days=1)
    return out

def self_test():
    day=date(2026,12,14)
    path=Path("20261214.json")
    row={"source":"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date=20261214&type=ALLBUT0999&response=json",
         "date":day.isoformat(),"fetched_at":"2026-12-17T00:00:00+00:00",
         "tables":[{"title":"115年12月14日 每日收盤行情(測試)",
         "fields":["證券代號","證券名稱","成交股數","收盤價"],
         "data":[["2330","example","1,000","100"],["2317","example2","0","99"],["0050","ETF","100","50"]]}]}
    as_of=date(2026,12,17)
    assert verified_report(row,path,as_of,min_rows=1)[1]=={"2330":("example",100.)}
    try: verified_report(row,path,day,min_rows=1)
    except ValueError: pass
    else: raise AssertionError("Future archival observation accepted")
    for bad in (dict(row,date="2026-12-13"),dict(row,source=row["source"].replace("www.twse.com.tw","other.test")),
                dict(row,tables=[dict(row["tables"][0],title="115年12月15日 每日收盤行情(測試)")])):
        try: verified_report(bad,path,as_of,min_rows=1)
        except ValueError: pass
        else: raise AssertionError("Bad report accepted")
    dup=dict(row,tables=[dict(row["tables"][0],data=row["tables"][0]["data"]+[row["tables"][0]["data"][0]])])
    assert not verified_report(dup,path,as_of,min_rows=1)[1]
    segment=[(date(2026,12,7)+timedelta(days=i),{"2330":("A",100+i),"2317":("B",100+2*i)}) for i in range(5)]
    e=evaluate(segment,1)
    assert e["independent_date_folds"]==2 and e["past_only_candidates"]==4 and e["observed_raw_outcomes"]==4
    assert not e["production_eligible"]
    segment[2][1].pop("2317")
    e=evaluate(segment,1)
    assert e["missing_or_changed_identity_outcomes"]==1 and e["top5_missing"]==1
    assert evaluate(segment,20)["raw_momentum_mae"] is None
    assert len(contiguous_recent({date(2026,12,11):{},date(2026,12,14):{},date(2026,12,16):{}}))==1
    # Independent per-horizon training and future perturbation regression.
    synthetic=[(d,
                {"2330":("A",100+2*i),"2317":("B",100+i),
                 "2454":("C",100+((i%3)-1)*3+i)}) for i,d in enumerate(fixture_weekdays(date(2026,11,1),21))]
    cal=evaluate(synthetic,1,min_calibration_rows=1)["calibration_research"]
    assert cal["independent_oos_date_folds"]==7
    assert cal["oos_raw_outcomes"]==21 and not cal["production_eligible"]
    assert all(f["last_training_outcome_date"]<=f["signal_date"] for f in cal["fold_details"])
    assert all(f["interval_observed_count"]==0 for f in cal["fold_details"][:3])
    assert cal["exploratory_interval_observations"]==12
    changed=[(d,dict(rows)) for d,rows in synthetic]
    out_date=cal["fold_details"][0]["outcome_date"]
    for d,rows in changed:
        if d.isoformat()==out_date:
            rows["2330"]=("A",900.)
    new=evaluate(changed,1,min_calibration_rows=1)["calibration_research"]
    for key in ("intercept","slope","training_folds","training_raw_outcomes","last_training_outcome_date"):
        assert cal["fold_details"][0][key]==new["fold_details"][0][key],key
    assert evaluate(synthetic,5,min_calibration_rows=1)["calibration_research"]["status"]=="insufficient_mature_training_folds"
    assert evaluate(synthetic,126,min_calibration_rows=1)["calibration_research"]["calibrated_mae"] is None
    try:
        fit_prior_calibration([{"outcome_date":date(2026,12,17),"rows":[(.1,.2)]}],date(2026,12,16),1,1)
    except ValueError: pass
    else: raise AssertionError("Unmatured label accepted")
    # Two disjoint historical segments, never a label across an unknown weekday.
    left=[(d,{"2330":("A",100+i)}) for i,d in enumerate(fixture_weekdays(date(2026,3,2),9))]
    right=[(d,{"2330":("A",200+i)}) for i,d in enumerate(fixture_weekdays(date(2026,5,4),9))]
    assert len(contiguous_segments(dict(left+right)))==2
    multi=evaluate_segments([left,right],1,min_calibration_rows=1)
    assert multi["independent_date_folds"]==8
    assert multi["calibration_research"]["independent_oos_date_folds"]==5
    first_right=next(f for f in multi["calibration_research"]["fold_details"] if f["signal_date"]>=right[0][0].isoformat())
    assert first_right["last_training_outcome_date"]<right[0][0].isoformat()
    assert evaluate_segments([left,right],5)["independent_date_folds"]==0
    for bad in ([left+right],[right,left]):
        try: evaluate_segments(bad,1)
        except ValueError: pass
        else: raise AssertionError("Gap or chronology accepted")
    print("TWSE raw-price source, chronological-fold, multi-segment calibration leakage and missing-evidence tests passed")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--archive",type=Path,default=Path("data/backtest/raw/twse"))
    p.add_argument("--as-of",type=date.fromisoformat,default=datetime.now(TZ).date())
    p.add_argument("--output",type=Path)
    p.add_argument("--mobile-output",type=Path)
    p.add_argument("--release-sha")
    p.add_argument("--self-test",action="store_true")
    a=p.parse_args()
    if a.self_test:
        self_test();return
    result=analyze(a.archive,a.as_of)
    summary={k:v for k,v in result.items() if k!="source_report_hashes"}
    summary["research_horizons"]=[{k:v for k,v in item.items() if k!="fold_details"} for item in summary["research_horizons"]]
    for h in summary["research_horizons"]:
        h["calibration_research"]={k:v for k,v in h["calibration_research"].items() if k!="fold_details"}
    print(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False))
    if a.output:
        a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    if a.mobile_output:
        mobile=mobile_summary(result,a.release_sha)
        a.mobile_output.write_text(json.dumps(mobile,ensure_ascii=False,separators=(",",":"),allow_nan=False),encoding="utf-8")
    if not result["verified_recent_report_count"]:
        raise SystemExit("No verified recent archived reports; no research result")
if __name__=="__main__":
    main()
