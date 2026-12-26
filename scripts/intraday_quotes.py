"""Read-only TWSE MIS quote adapter; never treats closing prices as live trades."""
import datetime as dt
import math
import json
import urllib.request
from zoneinfo import ZoneInfo
from urllib.parse import urlencode, urlsplit
TZ=ZoneInfo("Asia/Taipei")
SOURCE="https://mis.twse.com.tw/stock/api/getStockInfo.jsp"

def normalize(row, now, max_age=60):
    try:
        market=row["ex"]
        code=row["c"]
        if market not in ("tse","otc") or not isinstance(code,str) or not code.isalnum():
            return None
        stamp=dt.datetime.fromtimestamp(int(row["tlong"])/1000,TZ)
        price=float(row["z"])
        age=(now-stamp).total_seconds()
        if stamp.date()!=now.astimezone(TZ).date() or not 0<=age<=max_age or not math.isfinite(price) or price<=0:
            return None
        if stamp.weekday()>=5 or not dt.time(9)<=stamp.time()<=dt.time(13,30):
            return None
        return dict(code=code,market=market,price=price,quote_time=stamp.isoformat(),age_seconds=age,source=SOURCE,status="fresh_trade")
    except (KeyError,ValueError,TypeError,OverflowError,OSError):
        return None

def fetch_quotes(channels):
    if not 1<=len(channels)<=20 or any(not isinstance(c,str) or not __import__("re").fullmatch(r"(tse|otc)_[0-9]{4,6}[A-Z]?\.tw",c) for c in channels):
        raise ValueError("Invalid bounded quote request")
    url=SOURCE+"?"+urlencode({"ex_ch":"|".join(channels),"json":1,"delay":0})
    req=urllib.request.Request(url,headers={"Accept":"application/json","User-Agent":"Mozilla/5.0"})
    with urllib.request.urlopen(req,timeout=15) as response:
        destination=urlsplit(response.geturl())
        if (destination.scheme,destination.netloc,destination.path)!=("https","mis.twse.com.tw","/stock/api/getStockInfo.jsp"):
            raise ValueError("Unexpected quote destination")
        raw=response.read(2_000_001)
        if len(raw)>2_000_000:
            raise ValueError("Oversized quote response")
        payload=json.loads(raw)
    now=dt.datetime.now(TZ)
    rows=[q for r in payload.get("msgArray",[]) if (q:=normalize(r,now)) and q["market"]+"_"+q["code"]+".tw" in channels]
    return dict(as_of=now.isoformat(),requested=len(channels),fresh=len(rows),rows=rows,automatic_orders=False)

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

