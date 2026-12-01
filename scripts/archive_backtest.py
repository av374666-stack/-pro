"""Archive official daily market reports, preserving historical constituents.
Raw reports are not certified total-return or point-in-time financial data.
"""
import datetime as dt
import json
import pathlib
import urllib.request
import time
import os

ROOT=pathlib.Path(__file__).resolve().parents[1]/"data"/"backtest"/"raw"
def archive(day):
    date=day.strftime("%Y%m%d")
    url=f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={date}&type=ALLBUT0999&response=json"
    path=ROOT/"twse"/(date+".json")
    if path.exists(): return False
    with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0"}),timeout=60) as response:
        raw=json.load(response)
    tables=raw.get("tables",[])
    matches=[t for t in tables if "證券代號" in t.get("fields",[]) and "收盤價" in t.get("fields",[]) and t.get("data")]
    if raw.get("stat")!="OK" or not matches: raise ValueError("No validated daily report")
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"source":url,"fetched_at":dt.datetime.now(dt.timezone.utc).isoformat(),"date":day.isoformat(),"tables":matches},ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    tmp.replace(path)
    return True

def main():
    today=dt.date.today()
    start=dt.date.fromisoformat(os.getenv("BACKTEST_START",str(today-dt.timedelta(days=3660))))
    limit=int(os.getenv("BACKTEST_BATCH","10"))
    attempts=0
    for n in range((today-start).days+1):
        day=start+dt.timedelta(days=n)
        if day.weekday()>=5 or (ROOT/"twse"/(day.strftime("%Y%m%d")+".json")).exists(): continue
        if attempts>=limit: break
        attempts+=1
        try: print(day,archive(day))
        except Exception as exc: print(day,"UNVERIFIED",str(exc))
        time.sleep(3)
if __name__=="__main__": main()
