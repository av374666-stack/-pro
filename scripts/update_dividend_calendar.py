import json, urllib.request, urllib.parse, datetime, pathlib, re
URLS=[
"https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL",
"https://openapi.twse.com.tw/v1/opendata/t187ap45_L",
"https://www.tpex.org.tw/openapi/v1/tpex_exright_daily",
"https://www.tpex.org.tw/openapi/v1/tpex_exright_prepost",
"https://www.twse.com.tw/rwd/zh/ETF/etfDiv?response=json",
"https://www.twse.com.tw/rwd/zh/ETF/ETFDIST?response=json"]
def date(v):
    s=str(v or "").strip().replace("民國","").replace("年","/").replace("月","/").replace("日","")
    m=re.fullmatch(r"(\d{2,4})[./-](\d{1,2})[./-](\d{1,2})",s)
    if not m:m=re.fullmatch(r"(\d{3,4})(\d{2})(\d{2})",s)
    if not m:
        for fmt in ("%b %d, %Y","%B %d, %Y","%d %b %Y"):
            try:return datetime.datetime.strptime(s,fmt).date().isoformat()
            except ValueError:pass
        return None
    y,a,b=map(int,m.groups())
    try:return datetime.date(y+1911 if y<1911 else y,a,b).isoformat()
    except ValueError:return None
def records(obj):
    if isinstance(obj,list):
        return [r for r in obj if isinstance(r,dict)]
    if not isinstance(obj,dict):return []
    out=[]
    fields=obj.get("fields")
    data=obj.get("data")
    if isinstance(fields,list) and isinstance(data,list):
        out.extend(dict(zip(fields,r)) for r in data if isinstance(r,list) and len(r)==len(fields))
    elif isinstance(data,list):out.extend(records(data))
    for t in obj.get("tables",[]):out.extend(records(t))
    return out
def key(s):return re.sub(r"[\s_　()（）]","",str(s)).lower()
def parse(rows,url):
    out={}
    for r in rows:
        r={key(k):v for k,v in r.items()}
        def pick(names,convert):
            return next((x for n in names if (x:=convert(r.get(key(n))))),None)
        code=pick(("公司代號","股票代號","證券代號","基金代號","ETF代號","SecuritiesCompanyCode","SecuritiesCode","Code","StockCode"),lambda v:str(v or "").strip())
        ex=pick(("除息日","除息日期","除權息日期","除權息日","除權除息日期","除權/除息日期","除息交易日","ExDividendDate","ExRrightsExDividendDate","ExRightDate","ExDate","Date"),date)
        pay=pick(("現金股利發放日","現金股利發放日期","現金股息發放日","現金股息發放日期","股利發放日","收益分配發放日","收益分配發放日期","收益分配給付日","發放日","發放日期","PaymentDate","CashDividendPaymentDate"),date)
        kind=pick(("除權息","除權息別","除權息類別","權息別","ExRrightsExDividend","ExRightsDiviend","Exdividend","Type"),lambda v:str(v or "").strip())
        if kind in ("權","除權"):continue
        if code and re.fullmatch(r"[0-9]{4,6}[A-Z]?",code) and ex:
            out.setdefault(code,[]).append(dict(ex=ex,pay=pay if pay and pay>=ex else None,source=url))
    return out
def merge(events):
    grouped={}
    for e in events:
        if not date(e.get("ex")):continue
        grouped.setdefault(e["ex"],[]).append(e)
    result=[]
    for ex,items in sorted(grouped.items()):
        pays=sorted({e["pay"] for e in items if date(e.get("pay")) and e["pay"]>=ex})
        sources=sorted({s for e in items for s in (e.get("sources") or [e.get("source")]) if s})
        result.append(dict(ex=ex,pay=pays[0] if len(pays)==1 else None,source=sources[0] if sources else None,sources=sources,pay_candidates=pays,conflict=len(pays)>1))
    return result
TSMC_URL="https://investor.tsmc.com/chinese/dividends"
TSMC_URLS=[TSMC_URL,"https://investor.tsmc.com/english/dividends"]
def tsmc_events(html):
    from html.parser import HTMLParser
    class Table(HTMLParser):
        def __init__(self):
            super().__init__(); self.rows=[]; self.row=None; self.cell=None
        def handle_starttag(self,tag,attrs):
            if tag=="tr":self.row=[]
            elif tag in ("td","th") and self.row is not None:self.cell=[]
        def handle_data(self,data):
            if self.cell is not None:self.cell.append(data)
        def handle_endtag(self,tag):
            if tag in ("td","th") and self.cell is not None:
                self.row.append("".join(self.cell).strip()); self.cell=None
            elif tag=="tr" and self.row is not None:
                self.rows.append(self.row); self.row=None
    p=Table();p.feed(html);out=[]
    for row in p.rows:
        if len(row)<6 or not re.fullmatch(r"[1-4]Q\d{2}",row[0].strip()):continue
        if "NT$" not in row[2]:continue
        ex,pay=date(row[3]),date(row[5])
        if ex and pay and pay>=ex:out.append(dict(ex=ex,pay=pay,source=TSMC_URL))
    return out
def main():
    p=pathlib.Path("data/dividend-calendar.json")
    old=json.loads(p.read_text()) if p.exists() else {"stocks":{}}
    evidence=old.get("evidence",old["stocks"]); status={}
    for url in URLS:
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0","Accept":"application/json"}),timeout=40) as f: rows=records(json.load(f))
            parsed=parse(rows,url)
            if not parsed and "t187ap45_L" in url and rows:
                status[url]={"ok":False,"not_applicable":True,"reason":"Dividend proposal dataset has no ex-date or payment date","keys":list(rows[0])}
                continue
            if not parsed:raise ValueError("no recognized records; keys="+str(list(rows[0]) if rows else []))
            for code,events in parsed.items():
                previous=[e for e in evidence.get(code,[]) if e.get("source")!=url or e["ex"] not in {x["ex"] for x in events}]
                evidence[code]=previous+events
            status[url]={"ok":True,"records":sum(map(len,parsed.values())),"keys":list(rows[0])}
        except Exception as e:status[url]={"ok":False,"error":str(e)}
    for tsmc_url in TSMC_URLS:
        try:
            with urllib.request.urlopen(urllib.request.Request(tsmc_url,headers={"User-Agent":"Mozilla/5.0","Accept":"text/html","Accept-Language":"zh-TW,en;q=0.8"}),timeout=40) as f: events=tsmc_events(f.read().decode("utf-8"))
            if not events:raise ValueError("no recognized TSMC common share rows")
            for event in events:event["source"]=tsmc_url
            evidence["2330"]=[e for e in evidence.get("2330",[]) if e.get("source")!=tsmc_url]+events
            status[tsmc_url]={"ok":True,"records":len(events)}
        except Exception as e:status[tsmc_url]={"ok":False,"error":str(e)}
    stocks={code:merge(events) for code,events in evidence.items()}
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps({"stocks":stocks,"evidence":evidence,"status":status,"updated":datetime.datetime.now(datetime.timezone.utc).isoformat()},ensure_ascii=False,indent=2))
    print(json.dumps(status,ensure_ascii=False))
    for code in ("0050","2330","00919"):print(code,json.dumps(stocks.get(code,[]),ensure_ascii=False))
if __name__=="__main__":main()
