"""Archive official MOPS-derived TWSE OpenAPI disclosures without inventing values."""
import json, pathlib, datetime, urllib.request, time, os
BASE="https://openapi.twse.com.tw/v1/"
SOURCES={"income":"opendata/t187ap06_L_ci","balance":"opendata/t187ap07_L_ci","revenue":"opendata/t187ap05_L","dividend":"opendata/t187ap45_L"}
OTC_BASE="https://www.tpex.org.tw/openapi/v1/"
SOURCES.update({"otc_income":"mopsfin_t187ap06_O_ci","otc_balance":"mopsfin_t187ap07_O_ci","otc_revenue":"mopsfin_t187ap05_O","otc_dividend":"mopsfin_t187ap45_O"})
PATH=pathlib.Path("data/fundamentals.json")
def fetch(url):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"ZhifuPro/2.0","Accept":"application/json"}),timeout=60) as r:
                rows=json.load(r)
            if not isinstance(rows,list) or not rows or not all(isinstance(x,dict) for x in rows):
                raise ValueError("Empty or invalid official response")
            return rows
        except Exception:
            if attempt==2: raise
            time.sleep(5*(attempt+1))
def refresh(old, loader=fetch):
    now=datetime.datetime.now(datetime.timezone.utc).isoformat()
    datasets=old.get("datasets",{})
    status={}
    for key, endpoint in SOURCES.items():
        url=(OTC_BASE if key.startswith('otc_') else BASE)+endpoint
        try:
            rows=loader(url)
            if not isinstance(rows,list) or not rows or not all(isinstance(x,dict) for x in rows):
                raise ValueError("Invalid rows")
            if not any(any(k in r for k in ("公司代號","SecuritiesCompanyCode","CompanyCode")) for r in rows):
                raise ValueError("Unknown company schema")
            previous=datasets.get(key,{})
            history=previous.get("history",[])
            if previous.get("rows") and previous["rows"]!=rows:
                history=history+[{"fetched_at":previous["fetched_at"],"rows":previous["rows"],"source":previous["source"]}]
            datasets[key]={"source":url,"fetched_at":now,"rows":rows,"history":history}
            status[key]={"ok":True,"count":len(rows)}
        except Exception as e:
            status[key]={"ok":False,"error":str(e),"count":len(datasets.get(key,{}).get("rows",[]))}
    return {**old,"schema_version":1,"attempted_at":now,"datasets":datasets,"status":status}
def main():
    old=json.loads(PATH.read_text(encoding="utf-8")) if PATH.exists() and PATH.stat().st_size else {}
    result=refresh(old)
    PATH.parent.mkdir(exist_ok=True)
    tmp=PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(result,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    os.replace(tmp,PATH)
    print(json.dumps(result["status"],ensure_ascii=False))
if __name__=="__main__": main()
