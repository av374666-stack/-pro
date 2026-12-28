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
def historical_close(market, day):
    if market=="TWSE":
        url="https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date="+day.strftime("%Y%m%d")+"&type=ALLBUT0999&response=json"
    else:
        roc=f"{day.year-1911}/{day.month:02d}/{day.day:02d}"
        url="https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes?date="+roc+"&id=&response=json"
    payload=fetch(url)
    if not isinstance(payload,dict): raise ValueError("Unexpected historical response")
    if "沒有" in str(payload.get("stat","")) or "查無" in str(payload.get("stat","")): return {},url
    tables=payload.get("tables",[])
    result={}
    for table in tables:
        fields=table.get("fields",[])
        code=next((i for i,f in enumerate(fields) if f in ("證券代號","代號","股票代號")),None)
        close=next((i for i,f in enumerate(fields) if f in ("收盤價","收盤")),None)
        if code is None or close is None: continue
        for row in table.get("data",[]):
            try:
                v=decimal.Decimal(str(row[close]).replace(",",""))
                if v.is_finite() and v>0: result[str(row[code]).strip()]=str(v)
            except (decimal.InvalidOperation,IndexError): continue
    if not result: raise ValueError("Unrecognized historical schema or empty session")
    return result,url

def attach_previous(rows, loader=historical_close):
    for market in SOURCES:
        dates={r["date"] for r in rows if r["market"]==market and r["date"]}
        for date in dates:
            group=[r for r in rows if r["market"]==market and r["date"]==date]
            day=datetime.date.fromisoformat(date)
            for offset in range(1,16):
                prev=day-datetime.timedelta(days=offset)
                if prev.weekday()>=5: continue
                try: prices,url=loader(market,prev)
                except Exception as exc:
                    print("Historical lookup unavailable",market,prev,str(exc))
                    break
                if not prices: continue
                for r in group:
                    if r["code"] in prices:
                        r["previous_close"]=prices[r["code"]]
                        r["previous_date"]=prev.isoformat()
                        r["previous_source"]=url
                break

def prior_weekday(day):
    day-=datetime.timedelta(days=1)
    while day.weekday()>=5: day-=datetime.timedelta(days=1)
    return day

def twse_preopen_repair(snapshot,ref,now,*,fetcher=fetch,loader=historical_close,minimum=None,allow_after_close=False):
    """Repair only verified Taiwan listed-market closing reference before open.
    Keep other venues byte-equivalent as JSON values; never use intraday prices.
    If the existing ordinary-share baseline is already ready, avoid a request.
    """
    from scripts import listed_autopilot as close
    if now.tzinfo is None: raise ValueError("Timezone required")
    local=now.astimezone(close.TZ)
    after_close=allow_after_close and datetime.time(14,30)<=local.time()
    if local.weekday()>=5 or not (datetime.time(8)<=local.time()<datetime.time(9) or after_close):
        return snapshot,False,"outside_preparation"
    if minimum is None: minimum=close.MINIMUM_ROWS
    def verified_day(value):
        day,rows,covered,universe=close.market_view(value,ref,now,minimum)
        if not day or not universe or covered<30 or covered*5<universe*3: return None
        if close.date(day)>local.date() or (not after_close and close.date(day)>=local.date()):return None
        return close.date(day)
    existing=verified_day(snapshot)
    expected=local.date() if after_close else prior_weekday(local.date())
    if existing==expected:
        return snapshot,False,"already_ready"
    fresh=normalize("TWSE",fetcher(SOURCES["TWSE"]))
    days={close.date(r["date"]) for r in fresh}
    if len(days)!=1: raise ValueError("Mixed-date TWSE snapshot")
    day=next(iter(days))
    if day>local.date() or (day==local.date() and not after_close) or (local.date()-day).days>4 or (existing and day<existing):
        raise ValueError("Official snapshot is not a verified completed session")
    # Require independent official previous close and date; never derive from
    # signed change or substitute previous intraday prices.
    attach_previous(fresh,loader)
    other=[r for r in snapshot.get("rows",[]) if r.get("market")!="TWSE"]
    status=dict(snapshot.get("status",{}))
    status["TWSE"]={"ok":True,"count":len(fresh),"source":SOURCES["TWSE"]}
    candidate=dict(snapshot,rows=fresh+other,status=status,fetched_at=local.isoformat())
    verified=verified_day(candidate)
    if verified!=day:
        raise ValueError("Repaired snapshot did not pass listed ordinary identity and breadth gate")
    if existing and day==existing:
        # The official endpoint confirms the older last session (e.g. holiday).
        # A verified existing baseline does not require a data-only commit.
        return snapshot,False,"official_prior_confirmed"
    return candidate,True,"repaired"

def run_twse_preopen(allow_after_close=False):
    from scripts import listed_autopilot as close
    now=datetime.datetime.now(close.TZ)
    if now.weekday()>=5 or not (datetime.time(8)<=now.time()<datetime.time(9) or (allow_after_close and datetime.time(14,30)<=now.time())):
        print("TWSE preparation: outside window; no network request")
        return
    path=pathlib.Path("data/quotes.json")
    snapshot=json.loads(path.read_text(encoding="utf-8"))
    try:
        ref=close.verify_live()
        result,changed,reason=twse_preopen_repair(snapshot,ref,datetime.datetime.now(close.TZ),allow_after_close=allow_after_close)
    except Exception as exc:
        # Keep the previous snapshot and other venue data unchanged on failure.
        print("TWSE preopen repair unavailable:",type(exc).__name__)
        raise
    if changed:
        tmp=path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result,ensure_ascii=False),encoding="utf-8")
        tmp.replace(path)
    print("TWSE preopen repair:",reason,"changed",changed)

def main():
    path=pathlib.Path("data/quotes.json")
    old=json.loads(path.read_text(encoding="utf-8")).get("rows",[]) if path.exists() and path.stat().st_size else []
    prior={(r["market"],r["code"]):r for r in old}
    rows=[]
    status={}
    for market,url in SOURCES.items():
        cached=[r for r in old if r.get("market")==market]
        try:
            fresh=normalize(market,fetch(url))
            for r in fresh:
                datetime.date.fromisoformat(r["date"])
            if cached and max(r["date"] for r in fresh)<max(r.get("date","") for r in cached):
                raise ValueError("Provider returned older snapshot")
            rows.extend(fresh)
            status[market]={"ok":True,"count":len(fresh),"source":url}
        except Exception as exc:
            rows.extend(cached)
            status[market]={"ok":False,"count":len(cached),"cached":True,"error":type(exc).__name__}
            print("Market refresh failed",market,type(exc).__name__)
    if not rows:
        raise RuntimeError("No validated quotes or cached data")
    for r in rows:
        prev=prior.get((r["market"],r["code"]),{})
        if not r.get("previous_close") and r["date"] and prev.get("date")==r["date"]:
            r["previous_close"]=prev.get("previous_close")
            r["previous_date"]=prev.get("previous_date")
            r["previous_source"]=prev.get("previous_source")
        # A skipped trading session cannot be treated as the previous close.
    attach_previous([r for r in rows if status[r["market"]]["ok"]])
    path.parent.mkdir(exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"fetched_at":datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(timespec="seconds"),"rows":rows,"status":status},ensure_ascii=False),encoding="utf-8")
    tmp.replace(path)
    print("Validated rows:",len(rows))
if __name__=="__main__":
    import sys
    if sys.argv[1:]==["--twse-preopen"]: run_twse_preopen()
    elif sys.argv[1:]==["--twse-prepare"]: run_twse_preopen(allow_after_close=True)
    elif not sys.argv[1:]: main()
    else: raise SystemExit("Unknown quote refresh arguments")
