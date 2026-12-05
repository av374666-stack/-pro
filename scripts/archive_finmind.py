"""Independent FinMind raw archive. Never certifies completeness or official equivalence."""
import datetime as dt
import json
import os
import pathlib
import urllib.parse
import urllib.request
import re
import time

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
    # Explicit pilot classification; do not infer all ETF codes from a prefix.
    etfs={"0050","0056","00878"}
    report=[]
    for code in codes:
        code=code.strip()
        for dataset in DATASETS:
            if code in etfs and dataset not in DATASETS[:2]:
                report.append(dict(code=code,dataset=dataset,status="not_applicable",verified=False))
                print(code,dataset,"NOT_APPLICABLE_ETF",flush=True)
                continue
            for attempt in range(3):
                try:
                    count=archive(dataset,code,str(start),str(end))
                    report.append(dict(code=code,dataset=dataset,status="raw_downloaded",rows=count,verified=False))
                    print(code,dataset,count,flush=True)
                    break
                except Exception as exc:
                    if attempt<2:
                        time.sleep(2**attempt)
                        continue
                    failures+=1
                    report.append(dict(code=code,dataset=dataset,status="failed",error=type(exc).__name__,verified=False))
                    print(code,dataset,"UNVERIFIED",type(exc).__name__,flush=True)
    ROOT.mkdir(parents=True,exist_ok=True)
    (ROOT/"pilot-status.json").write_text(json.dumps(dict(start=str(start),end=str(end),verified=False,datasets=report),ensure_ascii=False,indent=2),encoding="utf-8")
    if failures: raise SystemExit(1)
if __name__=="__main__": main()
