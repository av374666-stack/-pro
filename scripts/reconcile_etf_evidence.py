"""Normalize TWSE monthly evidence for review; never promote incomplete records."""
import datetime as dt
import json
import math
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]/"data"
def close_candidate(raw,year):
    fields=raw["fields"]
    di=fields.index("日期")
    ci=fields.index("收盤價")
    rows=[]
    for row in raw["data"]:
        y,m,d=map(int,row[di].split("/"))
        date=dt.date(y+1911 if y<1911 else y,m,d)
        if date.year!=year or date.month!=12: raise ValueError("Unexpected report month")
        close=float(str(row[ci]).replace(",",""))
        if not math.isfinite(close) or close<=0: raise ValueError("Invalid close")
        rows.append((date,close))
    if not rows or len({d for d,c in rows})!=len(rows): raise ValueError("Empty or duplicate dates")
    date,close=max(rows)
    if date.day<25: raise ValueError("Incomplete December report")
    return dict(close_date=date.isoformat(),year_end_close=close)
def main():
    rows=[]
    for path in sorted((ROOT/"etf-evidence").glob("*-december.json")):
        code,year,_=path.stem.split("-")
        try:
            evidence=json.loads(path.read_text(encoding="utf-8"))
            candidate=close_candidate(evidence["raw"],int(year))
            rows.append(dict(code=code,market="TWSE",year=int(year),source=evidence["source"],verified=False,**candidate))
        except (ValueError,KeyError,TypeError) as exc:
            print(path.name,"REJECTED",str(exc))
    out=ROOT/"etf-close-candidates.json"
    tmp=out.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(rows=rows,status="pending_trading_calendar_dividend_and_split_reconciliation"),ensure_ascii=False,indent=2),encoding="utf-8")
    tmp.replace(out)
    print("Closing-price candidates:",len(rows))
if __name__=="__main__": main()
