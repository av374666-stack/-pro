"""Publish only reconciled annual ETF inputs; rolling 365-day cash is not annual cash."""
import datetime as dt
import json
import math
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def positive(v):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and v>0
def annual_yield(record):
    if record.get("verified") is not True or record.get("complete") is not True or record.get("split_verified") is not True:
        raise ValueError("Unverified coverage or corporate actions")
    year=int(record["year"])
    close=record["year_end_close"]
    day=dt.date.fromisoformat(record["close_date"])
    if day.year!=year or day.month!=12 or not positive(close): raise ValueError("Invalid closing price")
    if not record.get("sources"): raise ValueError("Missing sources")
    total=0
    seen=set()
    for event in record["dividends"]:
        date=dt.date.fromisoformat(event["ex_date"])
        cash=event["cash"]
        factor=event["shares_at_year_end_per_ex_date_share"]
        key=event["event_id"]
        if key in seen or date.year!=year or date>day or not positive(cash) or not positive(factor): raise ValueError("Invalid dividend event")
        seen.add(key)
        total+=cash/factor
    return total/close*100
def build(records,years):
    groups={}
    for r in records:
        key=(r["market"],r["code"])
        groups.setdefault(key,[]).append(r)
    rows=[]
    for (market,code),items in groups.items():
        selected=[r for r in items if r["year"] in years]
        if len(selected)!=len(years) or {r["year"] for r in selected}!=set(years): continue
        try: yields={str(r["year"]):annual_yield(r) for r in selected}
        except (ValueError,KeyError,TypeError): continue
        sources=sorted({s for r in selected for s in r["sources"]})
        rows.append(dict(market=market,code=code,verified=True,annual_yield_pct=yields,source_url=sources[0],sources=sources,as_of=max(r["close_date"] for r in selected)))
    return sorted(rows,key=lambda r:-sum(r["annual_yield_pct"].values())/len(years))
def main():
    today=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
    years=list(range(today.year-3,today.year))
    source=ROOT/"data"/"etf-annual-verified-input.json"
    records=json.loads(source.read_text(encoding="utf-8"))["rows"] if source.exists() else []
    rows=build(records,years)
    target=ROOT/"data"/"etf-annual.json"
    tmp=target.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(years=years,rows=rows,status="verified_rows_only" if rows else "no_verified_inputs",method="calendar-year ex-date cash adjusted to year-end share basis / year-end close"),ensure_ascii=False,indent=2),encoding="utf-8")
    tmp.replace(target)
    print("Verified ETFs:",len(rows))
if __name__=="__main__": main()
