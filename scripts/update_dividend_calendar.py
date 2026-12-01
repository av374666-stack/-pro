import json, urllib.request, datetime, pathlib, re
URLS=["https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL","https://openapi.twse.com.tw/v1/opendata/t187ap45_L","https://www.tpex.org.tw/openapi/v1/tpex_exright_daily"]
def date(v):
    s=str(v or "").strip()
    m=re.fullmatch(r"(\d{2,4})[./-](\d{1,2})[./-](\d{1,2})",s)
    if not m:return None
    y,a,b=map(int,m.groups())
    try:return datetime.date(y+1911 if y<1911 else y,a,b).isoformat()
    except ValueError:return None
def parse(rows,url):
    out={}
    for r in rows:
        code=next((str(v).strip() for k,v in r.items() if k in ("公司代號","股票代號","證券代號","SecuritiesCompanyCode","SecuritiesCode","Code")), "")
        ex=next((date(v) for k,v in r.items() if k in ("除息日","除息日期","除權息日期","除權息日","Date","ExDividendDate")),None)
        pay=next((date(v) for k,v in r.items() if k in ("現金股利發放日","現金股利發放日期","現金股息發放日","股利發放日","PaymentDate")),None)
        if code and ex:out.setdefault(code,[]).append(dict(ex=ex,pay=pay,source=url))
    return out
def main():
    p=pathlib.Path("data/dividend-calendar.json")
    old=json.loads(p.read_text()) if p.exists() else {"stocks":{}}
    stocks=old["stocks"]; status={}
    for url in URLS:
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0"}),timeout=40) as f: rows=json.load(f)
            if not isinstance(rows,list):raise ValueError("unexpected schema")
            parsed=parse(rows,url)
            if not parsed:raise ValueError("no recognized records")
            for code,events in parsed.items():
                previous=[e for e in stocks.get(code,[]) if e.get("source")!=url or e["ex"] not in {x["ex"] for x in events}]
                stocks[code]=previous+events
            status[url]={"ok":True,"records":sum(map(len,parsed.values()))}
        except Exception as e:status[url]={"ok":False,"error":str(e)}
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps({"stocks":stocks,"status":status,"updated":datetime.datetime.now(datetime.timezone.utc).isoformat()},ensure_ascii=False,indent=2))
    print(json.dumps(status,ensure_ascii=False))
if __name__=="__main__":main()
