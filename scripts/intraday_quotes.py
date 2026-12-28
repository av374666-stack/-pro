"""Read-only TWSE MIS quote adapter; never treats closing prices as live trades."""
import datetime as dt
import math
import time
import json
import urllib.request
from collections import Counter
from zoneinfo import ZoneInfo
from urllib.parse import urlencode, urlsplit
TZ=ZoneInfo("Asia/Taipei")
SOURCE="https://mis.twse.com.tw/stock/api/getStockInfo.jsp"

def classify(row, now, max_age=60):
    """Return a fresh trade or a fixed reason code; do not expose raw payload."""
    if not isinstance(row,dict):
        return None,"malformed_row"
    market=row.get("ex"); code=row.get("c")
    if market not in ("tse","otc") or not isinstance(code,str) or not code.isalnum():
        return None,"invalid_identity"
    try:
        stamp=dt.datetime.fromtimestamp(int(row["tlong"])/1000,TZ)
    except (KeyError,ValueError,TypeError,OverflowError,OSError):
        return None,"invalid_timestamp"
    if stamp.date()!=now.astimezone(TZ).date():
        return None,"different_trade_date"
    if stamp.weekday()>=5 or not dt.time(9)<=stamp.time()<=dt.time(13,30):
        return None,"outside_trade_session"
    age=(now-stamp).total_seconds()
    if age<0:
        return None,"future_trade"
    if age>max_age:
        return None,"stale_trade"
    try:
        price=float(row["z"])
    except (KeyError,ValueError,TypeError,OverflowError):
        return None,"missing_trade_price"
    if not math.isfinite(price) or price<=0:
        return None,"invalid_trade_price"
    return dict(code=code,market=market,price=price,quote_time=stamp.isoformat(),age_seconds=age,source=SOURCE,status="fresh_trade"),"fresh"

def normalize(row, now, max_age=60):
    return classify(row,now,max_age)[0]

def decode_quotes(payload,channels,now):
    requested=set(channels)
    source_rows=payload.get("msgArray") if isinstance(payload,dict) else None
    reasons=Counter()
    stale_age=Counter()
    if not isinstance(source_rows,list):
        reasons["missing_response_rows"]+=1
        source_rows=[]
    seen=Counter()
    for r in source_rows:
        if isinstance(r,dict) and isinstance(r.get("ex"),str) and isinstance(r.get("c"),str):
            key=r["ex"]+"_"+r["c"]+".tw"
            if key in requested:
                seen[key]+=1
    rows=[]
    for r in source_rows:
        key=r["ex"]+"_"+r["c"]+".tw" if isinstance(r,dict) and isinstance(r.get("ex"),str) and isinstance(r.get("c"),str) else None
        if key is None:
            reasons["malformed_identity"]+=1
        elif key not in requested:
            reasons["unrequested_identity"]+=1
        elif seen[key]!=1:
            reasons["duplicate_identity"]+=1
        else:
            q,reason=classify(r,now)
            reasons[reason]+=1
            if reason=="stale_trade":
                # Only aggregated age bands, no stale price or raw data.
                stamp=dt.datetime.fromtimestamp(int(r["tlong"])/1000,TZ)
                age=(now-stamp).total_seconds()
                stale_age["over_60_to_120s" if age<=120 else "over_120_to_300s" if age<=300 else "over_300s"]+=1
            if q is not None:
                rows.append(q)
    # All values are bounded aggregate counts, never raw response or credentials.
    diagnostic={"returned_rows":len(source_rows),"requested_identities_seen":len(seen),
                "requested_identities_missing":len(requested-set(seen)),
                "reasons":dict(sorted(reasons.items())),"stale_age_bands":dict(sorted(stale_age.items()))}
    return dict(as_of=now.isoformat(),requested=len(channels),fresh=len(rows),rows=rows,
                diagnostics=diagnostic,automatic_orders=False)

def fetch_quotes(channels,*,timeout=15):
    if not 1<=len(channels)<=20 or any(not isinstance(c,str) or not __import__("re").fullmatch(r"(tse|otc)_[0-9]{4,6}[A-Z]?\.tw",c) for c in channels):
        raise ValueError("Invalid bounded quote request")
    if type(timeout) not in (int,float) or not math.isfinite(timeout) or not 1<=timeout<=15:
        raise ValueError("Invalid bounded quote timeout")
    if len(set(channels))!=len(channels):
        raise ValueError("Duplicate bounded quote request")
    url=SOURCE+"?"+urlencode({"ex_ch":"|".join(channels),"json":1,"delay":0,"_":int(time.time()*1000)})
    req=urllib.request.Request(url,headers={"Accept":"application/json","User-Agent":"Mozilla/5.0","Cache-Control":"no-cache","Pragma":"no-cache"})
    with urllib.request.urlopen(req,timeout=timeout) as response:
        destination=urlsplit(response.geturl())
        if (destination.scheme,destination.netloc,destination.path)!=("https","mis.twse.com.tw","/stock/api/getStockInfo.jsp"):
            raise ValueError("Unexpected quote destination")
        raw=response.read(2_000_001)
        if len(raw)>2_000_000:
            raise ValueError("Oversized quote response")
        payload=json.loads(raw)
    now=dt.datetime.now(TZ)
    return decode_quotes(payload,channels,now)

if __name__=="__main__":
    import sys
    now=dt.datetime(2026,12,8,10,0,tzinfo=TZ)
    row=dict(ex="tse",c="2330",z="100",tlong=str(int(now.timestamp()*1000)))
    assert normalize(row,now)["price"]==100
    assert normalize(row,now+dt.timedelta(seconds=61)) is None
    assert normalize(dict(row,z="-"),now) is None
    assert normalize(row,now-dt.timedelta(seconds=1)) is None
    print("Intraday freshness tests passed")
    if "--probe" in sys.argv:
        print(json.dumps(fetch_quotes(["tse_2330.tw","tse_0050.tw","otc_6488.tw"]),ensure_ascii=False))

