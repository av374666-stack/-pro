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
            dated=url.startswith("https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?")
            with urllib.request.urlopen(req,timeout=15 if dated else 60) as response:
                if dated:
                    if response.geturl()!=url: raise ValueError("Unexpected TWSE report destination")
                    body=response.read(4_000_001)
                    if len(body)>4_000_000: raise ValueError("TWSE report too large")
                    return json.loads(body)
                return json.load(response)
        except Exception:
            if attempt==2: raise
            time.sleep(5*(attempt+1))
def twse_report_url(day):
    return "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date="+day.strftime("%Y%m%d")+"&type=ALLBUT0999&response=json"

def twse_report_rows(payload, day):
    """Exact completed-date official report, never infer price from a change."""
    if not isinstance(payload,dict): raise ValueError("Unexpected TWSE report")
    if payload.get("stat")!="OK":
        if payload.get("date") in (None,"",day.strftime("%Y%m%d")) and any(x in str(payload.get("stat","")) for x in ("沒有","查無")): return []
        raise ValueError("Unverified TWSE report status")
    if payload.get("date")!=day.strftime("%Y%m%d") or not isinstance(payload.get("tables"),list):
        raise ValueError("Wrong TWSE report date")
    required=("證券代號","證券名稱","收盤價","成交筆數")
    tables=[t for t in payload["tables"] if isinstance(t,dict) and isinstance(t.get("fields"),list)
            and all(t["fields"].count(k)==1 for k in required)]
    if len(tables)!=1: raise ValueError("Ambiguous TWSE close table")
    table=tables[0]
    title=r"^"+str(day.year-1911)+r"年0?"+str(day.month)+r"月0?"+str(day.day)+r"日\s+每日收盤行情"
    if not isinstance(table.get("title"),str) or not re.match(title,table["title"]) or not isinstance(table.get("data"),list):
        raise ValueError("Wrong TWSE report table date")
    ci,ni,pi,ti=(table["fields"].index(k) for k in required)
    seen=set(); rows=[]
    for row in table["data"]:
        if not isinstance(row,list) or len(row)<=max(ci,ni,pi,ti):
            raise ValueError("Malformed TWSE report row")
        code,name,price=row[ci],row[ni],row[pi]
        if not isinstance(code,str) or not re.fullmatch(r"[0-9A-Z]+",code) or code in seen or not isinstance(name,str) or not name.strip():
            raise ValueError("Duplicate or malformed TWSE report security")
        seen.add(code)
        # Suspended/no-trade instruments are not invented closes.
        if not isinstance(price,str) or not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?",price): continue
        value=decimal.Decimal(price.replace(",",""))
        if value<=0: continue
        rows.append(dict(code=code,name=name.strip(),close=str(value),market="TWSE",
                         date=day.isoformat(),source=twse_report_url(day),previous_close=None))
    if len(rows)<100: raise ValueError("Incomplete TWSE close report")
    return rows

def historical_close(market, day):
    if market=="TWSE":
        url=twse_report_url(day)
        return {r["code"]:r["close"] for r in twse_report_rows(fetch(url),day)},url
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
    status_now=snapshot.get("status",{}).get("TWSE",{})
    previous_fallback=status_now.get("fallback_scope")=="listed_ordinary_only"
    if existing==expected and not previous_fallback:
        return snapshot,False,"already_ready"
    def candidate_for(fresh, source, fallback=False):
        # Require independently dated official previous closes, not signed
        # daily changes. The official current identity gates breadth.
        attach_previous(fresh,loader)
        ids=close.reference_rows(ref,now,minimum)
        other=[r for r in snapshot.get("rows",[]) if r.get("market")!="TWSE"
               or (fallback and r.get("code") not in ids)]
        status=dict(snapshot.get("status",{}))
        status["TWSE"]={"ok":True,"count":len(fresh),"source":source}
        if fallback:
            status["TWSE"].update(fallback_scope="listed_ordinary_only",report_date=expected.isoformat())
        candidate=dict(snapshot,rows=fresh+other,status=status,fetched_at=local.isoformat())
        if verified_day(candidate)!=expected:
            raise ValueError("Repaired snapshot did not pass ordinary identity and breadth gate")
        return candidate
    primary_old=False
    try:
        fresh=normalize("TWSE",fetcher(SOURCES["TWSE"]))
        days={close.date(r["date"]) for r in fresh}
        if len(days)!=1: raise ValueError("Mixed-date TWSE snapshot")
        day=next(iter(days))
        if day>expected or (existing and day<existing and existing!=expected):
            raise ValueError("Official snapshot is not a verified completed session")
        if day==expected:
            return candidate_for(fresh,SOURCES["TWSE"]),True,"repaired"
        primary_old=True
        print("TWSE primary has older session:",day.isoformat(),"expected:",expected.isoformat())
    except Exception as exc:
        print("TWSE primary preparation unavailable:",type(exc).__name__)
    if existing==expected and previous_fallback:
        return snapshot,False,"dated_report_already_ready"
    # Try the explicitly requested date, never a substituted older or
    # undated report. Update current ordinary holdings universe only; retain
    # other instruments and other markets. The old snapshot is untouched.
    try:
        ids=close.reference_rows(ref,now,minimum)
        source=twse_report_url(expected)
        report=twse_report_rows(fetcher(source),expected)
        if not report: raise ValueError("No expected completed report")
        fresh=[r for r in report if r["code"] in ids and ids[r["code"]][1]<=expected]
        return candidate_for(fresh,source,True),True,"repaired_dated_report"
    except Exception as exc:
        print("TWSE dated report preparation unavailable:",type(exc).__name__)
        if primary_old and existing:
            return snapshot,False,"expected_report_unavailable"
        raise ValueError("Neither official source verified the expected completed session") from exc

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

def repair_evening_candidate(candidate,prior,now,*,verifier=None,fetcher=fetch,loader=historical_close,minimum=None,clock=None):
    """Apply the same listed-only fallback to the regular evening refresh.
    Failure must not prevent the unchanged other-venue refresh from publishing.
    """
    from scripts import listed_autopilot as close
    local=now.astimezone(close.TZ)
    if local.weekday()>=5 or local.time()<datetime.time(14,30): return candidate
    twse=[r for r in candidate.get("rows",[]) if r.get("market")=="TWSE"]
    if candidate.get("status",{}).get("TWSE",{}).get("ok") is True and twse and {r.get("date") for r in twse}=={local.date().isoformat()}:
        return candidate
    try:
        ref=(verifier or close.verify_live)()
        now=(clock or (lambda:datetime.datetime.now(close.TZ)))()
        if now.astimezone(close.TZ).date()!=local.date(): return candidate
        seed=candidate
        # A later stale OpenAPI request must not demote a previously validated
        # current-day fallback solely because the ordinary endpoint failed.
        if prior.get("status",{}).get("TWSE",{}).get("fallback_scope")=="listed_ordinary_only":
            day,_,covered,universe=close.market_view(prior,ref,now,minimum or close.MINIMUM_ROWS)
            if day==local.date().isoformat() and covered>=30 and covered*5>=universe*3:
                seed=dict(candidate,rows=[r for r in prior["rows"] if r.get("market")=="TWSE"]+
                          [r for r in candidate["rows"] if r.get("market")!="TWSE"],
                          status=dict(candidate["status"],TWSE=prior["status"]["TWSE"]))
        result,changed,reason=twse_preopen_repair(seed,ref,now,fetcher=fetcher,loader=loader,
                                              minimum=minimum,allow_after_close=True)
        print("TWSE evening preparation:",reason,"changed",changed)
        return result
    except Exception as exc:
        print("TWSE evening preparation unavailable:",type(exc).__name__)
        return candidate

def main():
    path=pathlib.Path("data/quotes.json")
    old_snapshot=json.loads(path.read_text(encoding="utf-8")) if path.exists() and path.stat().st_size else {}
    old=old_snapshot.get("rows",[])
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
    now=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
    result=repair_evening_candidate(dict(fetched_at=now.isoformat(timespec="seconds"),rows=rows,status=status),old_snapshot,now)
    path.parent.mkdir(exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(result,ensure_ascii=False),encoding="utf-8")
    tmp.replace(path)
    print("Validated rows:",len(result["rows"]))
if __name__=="__main__":
    import sys
    if sys.argv[1:]==["--twse-preopen"]: run_twse_preopen()
    elif sys.argv[1:]==["--twse-prepare"]: run_twse_preopen(allow_after_close=True)
    elif not sys.argv[1:]: main()
    else: raise SystemExit("Unknown quote refresh arguments")
