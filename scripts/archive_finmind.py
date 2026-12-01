"""Independent FinMind raw archive. Never certifies completeness or official equivalence."""
import datetime as dt
import json
import os
import pathlib
import urllib.parse
import urllib.request
import re

ROOT=pathlib.Path(__file__).resolve().parents[1]/"data"/"backtest"/"backup"
DATASETS=("TaiwanStockPrice","TaiwanStockDividend","TaiwanStockFinancialStatements","TaiwanStockBalanceSheet","TaiwanStockCashFlowsStatement")
def archive(dataset,code,start,end):
    if dataset not in DATASETS or not re.fullmatch(r"[0-9A-Za-z]{4,12}",code): raise ValueError("Invalid dataset or code")
    if dt.date.fromisoformat(start)>dt.date.fromisoformat(end): raise ValueError("Invalid period")
    params=dict(dataset=dataset,data_id=code,start_date=start,end_date=end)
    url="https://api.finmindtrade.com/api/v4/data?"+urllib.parse.urlencode(params)
    token=os.getenv("FINMIND_TOKEN")
    request=urllib.request.Request(url,headers={"Authorization":"Bearer "+token} if token else {})
    with urllib.request.urlopen(request,timeout=60) as response:
        payload=json.load(response)
    rows=payload.get("data")
    if payload.get("status")!=200 or not isinstance(rows,list) or not rows: raise ValueError("Missing or unsuccessful dataset")
    if any(not isinstance(r,dict) or str(r.get("stock_id"))!=code for r in rows): raise ValueError("Unexpected security identifier")
    path=ROOT/dataset/code/(start+"_"+end+".json")
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(source=url,provider="FinMind",verified=False,fetched_at=dt.datetime.now(dt.timezone.utc).isoformat(),rows=rows),ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    tmp.replace(path)
    return len(rows)
def main():
    codes=os.environ["BACKTEST_CODES"].split(",")
    end=dt.date.today()
    start=end-dt.timedelta(days=3660)
    failures=0
    for code in codes:
        for dataset in DATASETS:
            try: print(code,dataset,archive(dataset,code.strip(),str(start),str(end)),flush=True)
            except Exception as exc:
                failures+=1
                print(code,dataset,"UNVERIFIED",type(exc).__name__,flush=True)
    if failures: raise SystemExit(1)
if __name__=="__main__": main()
