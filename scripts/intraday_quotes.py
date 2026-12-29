"""Read-only TWSE MIS quote adapter; never treats closing prices as live trades."""
import datetime as dt
import math
import time
import json
import http.client
import ssl
import urllib.error
import urllib.request
from collections import Counter
from zoneinfo import ZoneInfo
from urllib.parse import urlencode, urlsplit
TZ=ZoneInfo("Asia/Taipei")
SOURCE="https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
HOST="mis.twse.com.tw"
PATH="/stock/api/getStockInfo.jsp"
MAX_RESPONSE_BYTES=2_000_000
QUOTE_HEADERS={"Accept":"application/json","User-Agent":"Mozilla/5.0","Cache-Control":"no-cache","Pragma":"no-cache"}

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

def validate_request(channels,timeout):
    if not 1<=len(channels)<=20 or any(not isinstance(c,str) or not __import__("re").fullmatch(r"(tse|otc)_[0-9]{4,6}[A-Z]?\.tw",c) for c in channels):
        raise ValueError("Invalid bounded quote request")
    if type(timeout) not in (int,float) or not math.isfinite(timeout) or not 1<=timeout<=15:
        raise ValueError("Invalid bounded quote timeout")
    if len(set(channels))!=len(channels):
        raise ValueError("Duplicate bounded quote request")
def query(channels,nonce):
    return urlencode({"ex_ch":"|".join(channels),"json":1,"delay":0,"_":nonce})

def fetch_quotes(channels,*,timeout=15):
    validate_request(channels,timeout)
    url=SOURCE+"?"+query(channels,int(time.time()*1000))
    req=urllib.request.Request(url,headers=QUOTE_HEADERS)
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


class NoQuoteRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class QuoteWindowTransport:
    """One bounded, read-only same-origin HTTPS session.

    Reuse only a live TLS connection, never a payload, quote or timestamp.
    A server close or ordinary transport failure releases the connection;
    the caller's existing paced window alone decides if another request is
    allowed. Explicit refusal, redirects and Retry-After halt this instance.
    Respect an explicitly configured HTTPS proxy instead of bypassing it.
    """
    MAX_REQUESTS=5

    def __init__(self, *, timeout=6):
        validate_request(["tse_2330.tw"],timeout)
        self.timeout=timeout
        self.connection=None
        self.closed=False
        self.halted=False
        self.attempts=0
        self.last_nonce=0
        self.mode="proxy" if urllib.request.getproxies().get("https") and not urllib.request.proxy_bypass(HOST) else "same_origin_tls"
        self.opener=urllib.request.build_opener(NoQuoteRedirect()) if self.mode=="proxy" else None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _drop(self):
        if self.connection is not None:
            self.connection.close()
            self.connection=None

    def close(self):
        self._drop()
        self.closed=True

    def _checked_body(self,response):
        status=response.status
        headers=response.headers
        if status!=200 or (headers and headers.get("Retry-After")):
            raise urllib.error.HTTPError(SOURCE,status,"MIS response not accepted",headers,None)
        raw=response.read(MAX_RESPONSE_BYTES+1)
        if len(raw)>MAX_RESPONSE_BYTES:
            raise ValueError("Oversized quote response")
        return raw

    def fetch(self,channels):
        validate_request(channels,self.timeout)
        if self.closed or self.halted or self.attempts>=self.MAX_REQUESTS:
            raise ValueError("Closed or exhausted quote window transport")
        self.attempts+=1
        # Cache-busting nonce is not a quote timestamp, and advances per call.
        self.last_nonce=max(self.last_nonce+1,int(time.time()*1000))
        qs=query(channels,self.last_nonce)
        reused=False
        try:
            if self.opener is not None:
                # Keep the caller's configured network path and reject redirects.
                req=urllib.request.Request(SOURCE+"?"+qs,headers=QUOTE_HEADERS)
                with self.opener.open(req,timeout=self.timeout) as response:
                    if response.geturl()!=SOURCE+"?"+qs:
                        raise ValueError("Unexpected quote destination")
                    raw=self._checked_body(response)
            else:
                reused=self.connection is not None and self.connection.sock is not None
                if self.connection is None:
                    self.connection=http.client.HTTPSConnection(
                        HOST,443,timeout=self.timeout,context=ssl.create_default_context())
                # Relative target and fixed TLS host; http.client never follows a redirect.
                self.connection.request("GET",PATH+"?"+qs,headers=QUOTE_HEADERS)
                response=self.connection.getresponse()
                try:
                    raw=self._checked_body(response)
                    if response.will_close:
                        self._drop()
                finally:
                    response.close()
            payload=json.loads(raw)
        except urllib.error.HTTPError as exc:
            self._drop()
            if exc.code in (401,403,429) or 300<=exc.code<400 or (exc.headers and exc.headers.get("Retry-After")):
                self.halted=True
            # Do not inspect or print the HTTP response body.
            raise
        except ssl.SSLError as exc:
            self._drop();self.halted=True
            raise ValueError("MIS TLS verification or protocol failure") from exc
        except urllib.error.URLError as exc:
            self._drop()
            if isinstance(exc.reason,ssl.SSLError):
                self.halted=True
                raise ValueError("MIS TLS verification or protocol failure") from exc
            raise
        except (TimeoutError,ConnectionError,OSError,http.client.HTTPException) as exc:
            self._drop()
            # Report a fixed transport reason; no second request here.
            reason=TimeoutError("MIS transport timeout") if isinstance(exc,TimeoutError) else ConnectionError("MIS transport unavailable")
            raise urllib.error.URLError(reason) from exc
        except (ValueError,TypeError):
            self._drop()
            raise
        # Decode each response again against its actual receipt time. No price
        # or previous receipt is retained by this transport.
        now=dt.datetime.now(TZ)
        result=decode_quotes(payload,channels,now)
        result["diagnostics"].update(connection_mode=self.mode,connection_reused=reused)
        return result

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

