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
    datasets=dict(old.get("datasets",{}))
    status=dict(old.get("status",{}))
    for key, endpoint in SOURCES.items():
        # Preserve the existing TPEx snapshot; listed stocks are the active scope.
        if key.startswith("otc_"): continue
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
def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def archive_shards(result, root=None):
    """Write content-addressed lossless shards, including empty snapshots."""
    import gzip, hashlib
    root = root or PATH.parent / "fundamentals-shards"
    root.mkdir(parents=True, exist_ok=True)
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
            if not groups:
                groups["unknown"] = []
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

MAX_CURRENT_BYTES = 20 * 1024 * 1024
MAX_SHARD_BYTES = 90 * 1024 * 1024


def digest(payload):
    import hashlib
    return hashlib.sha256(payload).hexdigest()


def restore_shards(root, marker, current):
    """Strictly reconstruct every historical row and current snapshot.

    The manifest and complete dataset digest are bound to the compact file.
    A missing/corrupted shard cannot silently reduce historical coverage.
    """
    import gzip, re
    raw = (root / "manifest.json").read_bytes()
    if marker.get("schema_version") != 1 or digest(raw) != marker.get("manifest_sha256"):
        raise ValueError("Financial archive manifest integrity failure")
    manifest = json.loads(raw)
    if manifest.get("schema_version") != 1 or not isinstance(manifest.get("shards"), list):
        raise ValueError("Invalid financial archive manifest")
    groups = {}
    for entry in manifest["shards"]:
        key, year, index, name, sha, count = (entry[k] for k in ("dataset","year","snapshot","path","sha256","count"))
        if (key not in current or not re.fullmatch(r"[A-Za-z0-9_]+", key)
                or not re.fullmatch(r"(?:[0-9]+|unknown)", year)
                or not re.fullmatch(r"[0-9a-f]{64}", sha)
                or name != f"{key}-{year}-{sha}.json.gz"
                or type(index) is not int or index < 0 or type(count) is not int or count < 0):
            raise ValueError("Invalid financial shard identity")
        path = root / name
        if path.stat().st_size > MAX_SHARD_BYTES:
            raise ValueError("Financial shard exceeds publishing limit")
        with gzip.open(path, "rb") as f:
            payload = f.read(MAX_SHARD_BYTES+1)
        if len(payload)>MAX_SHARD_BYTES or digest(payload) != sha:
            raise ValueError("Financial shard content integrity failure")
        shard = json.loads(payload)
        metadata, rows = shard["metadata"], shard["rows"]
        if not isinstance(metadata,dict) or "rows" in metadata or not isinstance(rows,list) or len(rows)!=count:
            raise ValueError("Invalid financial shard payload")
        record = groups.setdefault(key, {}).setdefault(index, {"metadata":metadata,"rows":{},"years":set()})
        if record["metadata"] != metadata or year in record["years"]:
            raise ValueError("Inconsistent or repeated financial shard")
        record["years"].add(year)
        for position,row in rows:
            if type(position) is not int or position < 0 or position in record["rows"] or not isinstance(row,dict):
                raise ValueError("Invalid or repeated financial row")
            record["rows"][position] = row
    restored = {}
    if set(groups)!=set(current):
        raise ValueError("Incomplete financial archive datasets")
    for key,snapshots in groups.items():
        if sorted(snapshots)!=list(range(len(snapshots))):
            raise ValueError("Missing financial snapshot")
        ordered = []
        for i in range(len(snapshots)):
            rec = snapshots[i]
            by_position = rec["rows"]
            if sorted(by_position)!=list(range(len(by_position))):
                raise ValueError("Missing financial row")
            ordered.append(dict(rec["metadata"], rows=[by_position[j] for j in range(len(by_position))]))
        if canonical(ordered[-1]) != canonical(current[key]):
            raise ValueError("Current financial snapshot differs from archive")
        restored[key] = dict(ordered[-1], history=ordered[:-1])
    if digest(canonical(restored)) != marker.get("datasets_sha256"):
        raise ValueError("Financial archive full dataset integrity failure")
    return restored


def read_snapshot(path, root):
    old=json.loads(path.read_text(encoding="utf-8")) if path.exists() and path.stat().st_size else {}
    marker=old.pop("history_archive",None)
    if marker is not None:
        old["datasets"]=restore_shards(root,marker,old["datasets"])
    return old


def write_snapshot(result, path, root):
    """Publish a small compatible current file plus a reversible archive.

    Only one Git commit may publish these two components together.
    No history is removed until the complete reconstruction matches.
    """
    import tempfile
    datasets={key:dict(ds,history=ds.get("history",[]),rows=ds.get("rows",[]))
              for key,ds in result.get("datasets",{}).items()}
    archive_shards(dict(result,datasets=datasets), root)
    current={key:{k:v for k,v in ds.items() if k!="history"} for key,ds in datasets.items()}
    marker={"schema_version":1,"manifest_sha256":digest((root/"manifest.json").read_bytes()),
            "datasets_sha256":digest(canonical(datasets))}
    restored=restore_shards(root,marker,current)
    if canonical(restored)!=canonical(datasets):
        raise ValueError("Financial history migration is not lossless")
    compact=dict(result,datasets=current,history_archive=marker)
    payload=canonical(compact)
    if len(payload)>MAX_CURRENT_BYTES:
        raise ValueError("Current financial snapshot exceeds bounded publishing size")
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=path.name+".",suffix=".tmp",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(payload)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    return {"current_bytes":len(payload),"datasets":len(datasets),
            "history_snapshots":sum(len(ds["history"]) for ds in datasets.values()),
            "history_rows":sum(len(s["rows"]) for ds in datasets.values() for s in ds["history"]),
            "manifest_sha256":marker["manifest_sha256"]}


def main():
    import sys,tempfile
    root=PATH.parent/"fundamentals-shards"
    old=read_snapshot(PATH,root)
    if "--verify-migration" in sys.argv:
        # CI reads the actual checked-out archive, never requests new data.
        with tempfile.TemporaryDirectory() as tmp:
            path=pathlib.Path(tmp)/"fundamentals.json"
            archive=pathlib.Path(tmp)/"fundamentals-shards"
            result=write_snapshot(old,path,archive)
            expected={key:dict(ds,history=ds.get("history",[]),rows=ds.get("rows",[]))
                      for key,ds in old.get("datasets",{}).items()}
            replay=read_snapshot(path,archive)
            if canonical(replay["datasets"])!=canonical(expected) or replay.get("normalized")!=old.get("normalized"):
                raise ValueError("Actual financial migration verification failed")
            if not expected or not replay.get("normalized"):
                raise ValueError("No actual financial rows")
            print("PASS actual financial archive migration",json.dumps(result))
        return
    result=refresh(old)
    if not result.get("normalized"):
        raise ValueError("No normalized financial rows")
    print("PASS financial archive reconstruction",json.dumps(write_snapshot(result,PATH,root)))
    print(json.dumps(result["status"],ensure_ascii=False))
if __name__=="__main__": main()
