"""Archive official MOPS-derived TWSE OpenAPI disclosures without inventing values."""
import json, pathlib, datetime, urllib.request, time, os
BASE="https://openapi.twse.com.tw/v1/"
SOURCES={"income":"opendata/t187ap06_L_ci","balance":"opendata/t187ap07_L_ci","revenue":"opendata/t187ap05_L","dividend":"opendata/t187ap45_L"}
OTC_BASE="https://www.tpex.org.tw/openapi/v1/"
SOURCES.update({"otc_income":"mopsfin_t187ap06_O_ci","otc_balance":"mopsfin_t187ap07_O_ci","otc_revenue":"mopsfin_t187ap05_O","otc_dividend":"mopsfin_t187ap45_O"})
PATH=pathlib.Path("data/fundamentals.json")
def decode_response(raw, content_type):
    """Reject HTML/error envelopes; accept JSON and explicit CSV only."""
    import csv, io
    if not raw.strip():
        raise ValueError("Empty official response")
    text = raw.decode("utf-8-sig")
    if text.lstrip().startswith("<"):
        raise ValueError("HTML/XML response, not verified disclosure rows")
    if "csv" in content_type.lower():
        rows = list(csv.DictReader(io.StringIO(text)))
    else:
        rows = json.loads(text)
    if not isinstance(rows, list) or not rows or not all(isinstance(x, dict) for x in rows):
        raise ValueError("Empty or invalid official response")
    return rows

def fetch(url):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"ZhifuPro/3.0","Accept":"application/json, text/csv"}),timeout=60) as r:
                raw = r.read()
                content_type = r.headers.get("Content-Type", "")
                try:
                    return decode_response(raw, content_type)
                except (ValueError, UnicodeError) as exc:
                    import hashlib
                    raise ValueError(f"HTTP {r.status}; type={content_type}; bytes={len(raw)}; sha256={hashlib.sha256(raw).hexdigest()}; {type(exc).__name__}: {exc}") from exc
        except Exception:
            if attempt==2: raise
            time.sleep(5*(attempt+1))

def normalize(datasets):
    """Current snapshot only. Report dates are not original publication dates."""
    import math
    def num(v):
        try:
            n=float(str(v).replace(",",""))
            return n if math.isfinite(n) else None
        except (ValueError,TypeError): return None
    def code(r): return str(r.get("公司代號") or r.get("SecuritiesCompanyCode") or r.get("CompanyCode") or "")
    def period(r): return (str(r.get("年度") or r.get("Year") or ""),str(r.get("季別") or r.get("Season") or ""))
    def date(r):
        v=str(r.get("出表日期") or r.get("Date") or "")
        try: return datetime.date(int(v[:3])+1911,int(v[3:5]),int(v[5:7])).isoformat() if len(v)==7 else None
        except ValueError: return None
    def unique(rows):
        out={}
        for r in rows:
            k=code(r)
            if k: out[k]=None if k in out else r
        return out
    result=[]
    for prefix,market in (("","TWSE"),("otc_","TPEx")):
        income=datasets.get(prefix+"income",{})
        balance=datasets.get(prefix+"balance",{})
        revenue=datasets.get(prefix+"revenue",{})
        # Historical cumulative EPS: current YTD + prior full year - prior YTD.
        # Conflicting historical observations are excluded, not silently resolved.
        eps_history={}
        for snapshot in [*income.get("history",[]),income]:
            for record in snapshot.get("rows",[]):
                y,q=period(record)
                v=num(record.get("基本每股盈餘（元）"))
                if code(record) and y.isdigit() and q in ("1","2","3","4") and date(record) and v is not None:
                    eps_history.setdefault((code(record),int(y),q),set()).add(v)
        def historical_eps(k,y,q):
            values=eps_history.get((k,y,q),set())
            return next(iter(values)) if len(values)==1 else None
        def ttm(k,y,q,current):
            if current is None or not y.isdigit() or q not in ("1","2","3","4"): return None
            if q=="4": return current
            annual=historical_eps(k,int(y)-1,"4")
            prior=historical_eps(k,int(y)-1,q)
            return current+annual-prior if annual is not None and prior is not None else None
        bmap=unique(balance.get("rows",[]))
        rmap=unique(revenue.get("rows",[]))
        for k,i in unique(income.get("rows",[])).items():
            if not i or not date(i): continue
            b=bmap.get(k) or {}
            if period(i)!=period(b) or not date(b): b={}
            r=rmap.get(k) or {}
            assets=num(b.get("資產總計")); debt=num(b.get("負債總計"))
            sales=num(i.get("營業收入")); gross=num(i.get("營業毛利（毛損）"))
            year,quarter=period(i)
            dates=[date(i),date(b),date(r)]
            row=dict(code=k,market=market,as_of=max(x for x in dates if x),source_url=income.get("source"),report_year=year,report_quarter=quarter,
                ytd_eps=num(i.get("基本每股盈餘（元）")),ytd_parent_profit=num(i.get("淨利（淨損）歸屬於母公司業主")),ytd_revenue=sales,
                debt_pct=100*debt/assets if assets and assets>0 and debt is not None and debt>=0 else None,
                gross_margin_pct=100*gross/sales if sales and sales>0 and gross is not None else None,
                book_value_per_share=num(b.get("每股參考淨值")),monthly_revenue=num(r.get("營業收入-當月營收")) if date(r) else None,
                revenue_growth_pct=num(r.get("營業收入-去年同月增減(%)")) if date(r) else None,
                ttm_eps=ttm(k,year,quarter,num(i.get("基本每股盈餘（元）"))),roe_pct=None,operating_cash_flow=None,profit_growth_pct=None,cash_dividend=None,industry_pe=None,
                historical_verified=False,source_dates={"income":date(i),"balance":date(b),"revenue":date(r)},source_urls={"income":income.get("source"),"balance":balance.get("source"),"revenue":revenue.get("source")})
            row["ttm_eps_method"] = ("annual_report" if quarter=="4" else "cumulative_period_bridge") if row["ttm_eps"] is not None else None
            row["publication_date_verified"] = False
            result.append(row)
    return result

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
    return {**old,"schema_version":1,"attempted_at":now,"datasets":datasets,"status":status,"normalized":normalize(datasets)}
def archive_shards(result, root=None):
    """Additive, lossless snapshot shards; legacy database remains authoritative."""
    import gzip, hashlib
    root = root or PATH.parent / "fundamentals-shards"
    root.mkdir(parents=True, exist_ok=True)
    def canonical(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    manifest = {"schema_version": 1, "shards": []}
    for key, dataset in sorted(result.get("datasets", {}).items()):
        snapshots = [*dataset.get("history", []), {k:v for k,v in dataset.items() if k != "history"}]
        for index, snapshot in enumerate(snapshots):
            groups = {}
            for position, row in enumerate(snapshot.get("rows", [])):
                year = str(row.get("年度") or row.get("Year") or "")
                if year.isdigit() and len(year) <= 4:
                    year = str(int(year) + 1911 if int(year) < 1911 else int(year))
                else:
                    year = "unknown"
                groups.setdefault(year, []).append([position, row])
            for year, rows in sorted(groups.items()):
                payload = canonical({"metadata": {k:v for k,v in snapshot.items() if k != "rows"}, "rows": rows})
                digest = hashlib.sha256(payload).hexdigest()
                name = f"{key}-{year}-{digest}.json.gz"
                target = root / name
                if not target.exists():
                    tmp = target.with_suffix(".tmp")
                    tmp.write_bytes(gzip.compress(payload, mtime=0))
                    os.replace(tmp, target)
                if gzip.decompress(target.read_bytes()) != payload:
                    raise ValueError("Shard integrity failure: " + name)
                manifest["shards"].append({"dataset": key, "year": year, "snapshot": index, "path": name, "count": len(rows), "sha256": digest})
    tmp = root / "manifest.tmp"
    tmp.write_bytes(canonical(manifest))
    os.replace(tmp, root / "manifest.json")
    return manifest

def main():
    old=json.loads(PATH.read_text(encoding="utf-8")) if PATH.exists() and PATH.stat().st_size else {}
    if "--normalize-only" in __import__("sys").argv:
        result={**old,"normalized":normalize(old.get("datasets",{}))}
        if not result["normalized"]:
            raise ValueError("No normalized financial rows")
    else:
        result=refresh(old)
    archive_shards(result)
    PATH.parent.mkdir(exist_ok=True)
    tmp=PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(result,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    os.replace(tmp,PATH)
    print(json.dumps(result["status"],ensure_ascii=False))
if __name__=="__main__": main()
