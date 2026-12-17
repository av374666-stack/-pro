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
    if fetched.tzinfo is None or fetched.astimezone(TZ).date() < day:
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

def same_name(segment, code, name):
    return all(code in rows and rows[code][0]==name for _,rows in segment)

def evaluate(segment,horizon):
    folds=[]
    candidates=observed=missing=top_selected=top_observed=0
    top_raw=[]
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
    mean=lambda xs:sum(xs)/len(xs) if xs else None
    return {"trading_session_horizon":horizon,"independent_date_folds":len(folds),
            "past_only_candidates":candidates,"observed_raw_outcomes":observed,
            "missing_or_changed_identity_outcomes":missing,
            "raw_momentum_mae":mean([f["raw_momentum_mae"] for f in folds]),
            "zero_return_mae":mean([f["zero_return_mae"] for f in folds]),
            "top5_research_only_selected":top_selected,"top5_observed":top_observed,
            "top5_missing":top_selected-top_observed,
            "top5_equal_fold_mean_observed_raw_change":mean(top_raw),
            "fold_details":folds,"production_eligible":False}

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
    segment=contiguous_recent(reports)
    return {"schema_version":1,"scope":"TWSE raw-close research, four-digit codes not ordinary-share classifications",
            "as_of":as_of.isoformat(),"archived_file_count":len(names),"verified_recent_report_count":len(reports),
            "verified_recent_raw_rows":raw_count,"invalid_recent_reports":invalid,
            "latest_contiguous_weekday_sessions":len(segment),
            "segment_start":segment[0][0].isoformat() if segment else None,
            "segment_end":segment[-1][0].isoformat() if segment else None,
            "latest_usable_four_digit_rows":len(segment[-1][1]) if segment else 0,
            "historical_membership_verified":False,"corporate_actions_verified":False,
            "publication_time_verified":False,"net_return_verified":False,"production_eligible":False,
            "research_horizons":[evaluate(segment,h) for h in HORIZONS],"source_report_hashes":evidence}

def self_test():
    day=date(2026,12,14)
    path=Path("20261214.json")
    row={"source":"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date=20261214&type=ALLBUT0999&response=json",
         "date":day.isoformat(),"fetched_at":"2026-12-17T00:00:00+00:00",
         "tables":[{"title":"115年12月14日 每日收盤行情(測試)",
         "fields":["證券代號","證券名稱","成交股數","收盤價"],
         "data":[["2330","example","1,000","100"],["2317","example2","0","99"],["0050","ETF","100","50"]]}]}
    assert verified_report(row,path,day,min_rows=1)[1]=={"2330":("example",100.)}
    for bad in (dict(row,date="2026-12-13"),dict(row,source=row["source"].replace("www.twse.com.tw","other.test")),
                dict(row,tables=[dict(row["tables"][0],title="115年12月15日 每日收盤行情(測試)")])):
        try: verified_report(bad,path,day,min_rows=1)
        except ValueError: pass
        else: raise AssertionError("Bad report accepted")
    dup=dict(row,tables=[dict(row["tables"][0],data=row["tables"][0]["data"]+[row["tables"][0]["data"][0]])])
    assert not verified_report(dup,path,day,min_rows=1)[1]
    segment=[(date(2026,12,7)+timedelta(days=i),{"2330":("A",100+i),"2317":("B",100+2*i)}) for i in range(5)]
    e=evaluate(segment,1)
    assert e["independent_date_folds"]==2 and e["past_only_candidates"]==4 and e["observed_raw_outcomes"]==4
    assert not e["production_eligible"]
    segment[2][1].pop("2317")
    e=evaluate(segment,1)
    assert e["missing_or_changed_identity_outcomes"]==1 and e["top5_missing"]==1
    assert evaluate(segment,20)["raw_momentum_mae"] is None
    assert len(contiguous_recent({date(2026,12,11):{},date(2026,12,14):{},date(2026,12,16):{}}))==1
    print("TWSE raw-price source, chronological-fold and missing-evidence tests passed")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--archive",type=Path,default=Path("data/backtest/raw/twse"))
    p.add_argument("--as-of",type=date.fromisoformat,default=datetime.now(TZ).date())
    p.add_argument("--output",type=Path)
    p.add_argument("--self-test",action="store_true")
    a=p.parse_args()
    if a.self_test:
        self_test();return
    result=analyze(a.archive,a.as_of)
    summary={k:v for k,v in result.items() if k!="source_report_hashes"}
    summary["research_horizons"]=[{k:v for k,v in item.items() if k!="fold_details"} for item in summary["research_horizons"]]
    print(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False))
    if a.output:
        a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    if not result["verified_recent_report_count"]:
        raise SystemExit("No verified recent archived reports; no research result")
if __name__=="__main__":
    main()
