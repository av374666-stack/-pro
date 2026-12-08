"""Raw official evidence collector; never automatically certify split completeness."""
import datetime as dt
import json
import pathlib
import urllib.request
import urllib.parse
import time
import hashlib
import urllib.error
ROOT=pathlib.Path(__file__).resolve().parents[1]/"data"/"etf-evidence"
def save(name,url):
    req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0","Accept":"application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req,timeout=45) as response:
                body=response.read()
                content_type=response.headers.get("Content-Type","")
            raw=json.loads(body.decode("utf-8-sig"))
            break
        except (ValueError, OSError) as exc:
            if attempt==2: raise ValueError(f"Source response rejected: {exc}") from exc
            time.sleep(2**attempt)
    if not isinstance(raw,(dict,list)) or not raw: raise ValueError("Empty response")
    if isinstance(raw,dict) and raw.get("stat") not in (None,"OK"): raise ValueError(str(raw.get("stat")))
    if isinstance(raw,dict) and not (raw.get("data") or raw.get("tables")): raise ValueError("No report rows")
    ROOT.mkdir(parents=True,exist_ok=True)
    p=ROOT/(name+".json")
    tmp=p.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(source=url,fetched_at=dt.datetime.now(dt.timezone.utc).isoformat(),verified=False,content_type=content_type,sha256=hashlib.sha256(body).hexdigest(),raw=raw),ensure_ascii=False),encoding="utf-8")
    tmp.replace(p)
    return len(raw) if isinstance(raw,list) else len(raw.get("data") or raw.get("tables") or [])
def main():
    year=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).year
    jobs=[]
    for code in ("0050","0056","00878"):
        for y in range(year-3,year):
            jobs.append((f"{code}-{y}-december","https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?"+urllib.parse.urlencode(dict(date=f"{y}1201",stockNo=code,response="json"))))
    jobs.append(("twse-etf-dividends","https://openapi.twse.com.tw/v1/ETF/etf_div"))
    failed=0
    for name,url in jobs:
        try:
            count=save(name,url)
            print(name,"archived, pending reconciliation, rows/tables:",count,flush=True)
        except Exception as exc:
            failed+=1
            print(name,"FAILED",str(exc),flush=True)
        time.sleep(2)
    if failed: raise SystemExit(1)
if __name__=="__main__": main()
