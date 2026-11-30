import json, urllib.request, datetime, decimal, pathlib, re, time
SOURCES = {
 "TWSE": "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL",
 "TPEx": "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes",
}
def normalize(market, rows):
    if not isinstance(rows,list): raise ValueError("Expected list")
    result=[]
    for row in rows:
        code=str(row.get("Code",row.get("SecuritiesCompanyCode",""))).strip()
        name=str(row.get("Name",row.get("CompanyName",""))).strip()
        raw=row.get("ClosingPrice",row.get("Close"))
        if not code or not name or raw is None: raise ValueError("Unknown schema: "+str(list(row)))
        try: close=decimal.Decimal(str(raw).replace(",",""))
        except decimal.InvalidOperation: continue
        if not close.is_finite() or close<=0: continue
        date=str(row.get("Date","")).strip()
        if re.fullmatch(r"\d{7}",date): date=f"{int(date[:3])+1911}-{date[3:5]}-{date[5:]}"
        elif re.fullmatch(r"\d{8}",date): date=f"{date[:4]}-{date[4:6]}-{date[6:]}"
        previous=None
        # Official signed price change is usable only when explicitly numeric.
        # TWSE change can use an ex-rights reference rather than actual prior close;
        # therefore do not infer prior close from it.
        for key in ("PreviousClosingPrice","PreviousClose","PreviousDayClose"):
            try:
                v=decimal.Decimal(str(row.get(key,"")).replace(",",""))
                if v.is_finite() and v>0: previous=str(v); break
            except decimal.InvalidOperation: pass
        result.append(dict(code=code,name=name,close=str(close),market=market,date=date,source=SOURCES[market],previous_close=previous))
    if len(result)<100 or len({r["code"] for r in result})!=len(result): raise ValueError("Incomplete or duplicate market data")
    return result
def fetch(url):
    for attempt in range(3):
        try:
            req=urllib.request.Request(url,headers={"User-Agent":"ZhifuPro/2.0","Accept":"application/json"})
            with urllib.request.urlopen(req,timeout=60) as response: return json.load(response)
        except Exception:
            if attempt==2: raise
            time.sleep(5*(attempt+1))
def main():
    path=pathlib.Path("data/quotes.json")
    old=json.loads(path.read_text(encoding="utf-8")).get("rows",[]) if path.exists() else []
    prior={(r["market"],r["code"]):r for r in old}
    rows=[]
    for market,url in SOURCES.items():
        rows.extend(normalize(market,fetch(url)))
    for r in rows:
        prev=prior.get((r["market"],r["code"]),{})
        if not r.get("previous_close") and r["date"] and prev.get("date")==r["date"]:
            r["previous_close"]=prev.get("previous_close")
            r["previous_date"]=prev.get("previous_date")
        # A skipped trading session cannot be treated as the previous close.
    path.parent.mkdir(exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"fetched_at":datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(timespec="seconds"),"rows":rows},ensure_ascii=False),encoding="utf-8")
    tmp.replace(path)
    print("Validated rows:",len(rows))
if __name__=="__main__": main()
