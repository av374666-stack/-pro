"""Archive official daily market reports, preserving historical constituents.
Raw reports are not certified total-return or point-in-time financial data.
"""
import datetime as dt
import json
import pathlib
import urllib.request
import urllib.error
import time
import os

ROOT=pathlib.Path(__file__).resolve().parents[1]/"data"/"backtest"/"raw"
def archive(day, market='twse'):
    date=day.strftime("%Y%m%d")
    url=f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={date}&type=ALLBUT0999&response=json"
    if market=="tpex":
        url=f"https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes?date={day.strftime('%Y/%m/%d')}&id=&response=json"
    elif market!="twse": raise ValueError("Unknown market")
    path=ROOT/market/(date+".json")
    if path.exists(): return False
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0","Accept":"application/json"}),timeout=30) as response:
                raw=json.load(response)
            break
        except (urllib.error.URLError, TimeoutError) as exc:
            if isinstance(exc,urllib.error.HTTPError) and exc.code not in (429,500,502,503,504): raise
            if attempt==2: raise
            time.sleep(5*(2**attempt))
    tables=raw.get("tables",[])
    matches=[t for t in tables if any(k in t.get("fields",[]) for k in ("證券代號","代號","股票代號")) and any(k in t.get("fields",[]) for k in ("收盤價","收盤")) and t.get("data")]
    if raw.get("stat")!="OK" or not matches: raise ValueError("No validated daily report")
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"source":url,"fetched_at":dt.datetime.now(dt.timezone.utc).isoformat(),"date":day.isoformat(),"tables":matches},ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    tmp.replace(path)
    return True

def pending_days(start,today,state,market="twse"):
    days=[start+dt.timedelta(days=n) for n in range((today-start).days+1)]
    days=[d for d in days if d.weekday()<5 and not (ROOT/market/(d.strftime("%Y%m%d")+".json")).exists()]
    return sorted(days,key=lambda d:(state.get(d.isoformat(),{}).get("attempted_at",""),d))

def main():
    today=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
    start=dt.date.fromisoformat(os.getenv("BACKTEST_START",str(today-dt.timedelta(days=3660))))
    limit=max(1,int(os.getenv("BACKTEST_BATCH","10")))
    ROOT.mkdir(parents=True,exist_ok=True)
    market=os.getenv("BACKTEST_MARKET","twse")
    if market not in ("twse","tpex"): raise ValueError("Unknown market")
    ledger=ROOT/(market+"-progress.json")
    state=json.loads(ledger.read_text()) if ledger.exists() else {}
    archived=failed=0
    for day in pending_days(start,today,state,market)[:limit]:
        key=day.isoformat()
        record={"attempted_at":dt.datetime.now(dt.timezone.utc).isoformat(),"attempts":state.get(key,{}).get("attempts",0)+1}
        try:
            archive(day,market)
            record["status"]="archived"
            archived+=1
        except Exception as exc:
            record.update(status="unverified",error=str(exc))
            failed+=1
        state[key]=record
        tmp=ledger.with_suffix(".tmp")
        tmp.write_text(json.dumps(state,ensure_ascii=False),encoding="utf-8")
        tmp.replace(ledger)
        print(key,record["status"])
        time.sleep(3)
    print(f"{market}: archived={archived}, unverified={failed}",flush=True)
    summary=os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary,"a",encoding="utf-8") as f: f.write(f"\n{market}: archived={archived}, unverified={failed}\n")
if __name__=="__main__": main()
