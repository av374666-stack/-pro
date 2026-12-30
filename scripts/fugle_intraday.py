"""Optional, isolated Fugle trade-feed capability check.

Only aggregate diagnostic counts leave memory. Never use these data in the
public MIS ledger or decision engine. Requires explicit permission and a key.
See https://developer.fugle.tw/docs/data/http-api/intraday/trades/
"""
import datetime as dt
import json
import math
import os
import re
import time
import urllib.error
import urllib.request
from collections import Counter
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Taipei")
EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
ROOT = "https://api.fugle.tw/marketdata/v1.0/stock/intraday/trades/"
MAX_SYMBOLS = 20
MAX_SECONDS = 40
MAX_AGE = 60
MAX_BYTES = 65536
# Terminal capability states must not trigger further requests during the same
# 75-second-spaced observation burst. Never carry these across invocations.
INVOCATION_STOP_STATES = frozenset({
    "disabled", "missing_or_invalid_key", "invalid_watch",
    "authentication_denied", "permission_denied", "redirect_blocked",
    "rate_limited", "server_directed_wait", "private_transport_stop",
})
SYMBOL = re.compile(r"[0-9]{4,6}[A-Z]?")

def session(now):
    if now.tzinfo is None:
        return False
    local = now.astimezone(TZ)
    return local.weekday() < 5 and dt.time(9) <= local.time() <= dt.time(13, 30)

def parse_trade(payload, symbol, now):
    """Return only the latest valid timestamp; never return quote prices."""
    if not session(now):
        return None, "outside_session"
    if not isinstance(payload, dict) or any(payload.get(k) != v for k, v in {
        "symbol": symbol, "exchange": "TWSE", "market": "TSE",
        "type": "EQUITY", "date": now.astimezone(TZ).date().isoformat()
    }.items()):
        return None, "identity_or_date"
    if payload.get("isTrial", False) is not False:
        return None, "trial_trade"
    rows = payload.get("data")
    if not isinstance(rows, list) or len(rows) > 1:
        return None, "invalid_response"
    if not rows:
        return None, "empty_trades"
    row = rows[0]
    if not isinstance(row, dict):
        return None, "invalid_trade"
    if row.get("isTrial", False) is not False:
        return None, "trial_trade"
    serial, micros = row.get("serial"), row.get("time")
    size, volume, price = row.get("size"), row.get("volume"), row.get("price")
    if type(serial) is not int or not 0 < serial < 99999999:
        return None, "invalid_serial"
    if (type(size) is not int or type(volume) is not int or
            not 0 < size <= volume or type(price) not in (int, float)):
        return None, "invalid_trade"
    try:
        if not math.isfinite(price) or price <= 0:
            return None, "invalid_trade"
        if type(micros) is not int or not 10**15 <= micros < 10**16:
            return None, "invalid_timestamp"
        stamp = (EPOCH + dt.timedelta(microseconds=micros)).astimezone(TZ)
    except (OverflowError, ValueError):
        return None, "invalid_timestamp"
    if stamp.date() != now.astimezone(TZ).date() or not session(stamp):
        return None, "outside_trade_session"
    age = (now - stamp).total_seconds()
    if age < 0:
        return None, "future_trade"
    if age > MAX_AGE:
        return None, "stale_trade"
    return stamp, "fresh"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def fetch_trade(symbol, key, timeout):
    if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):
        raise ValueError("invalid symbol")
    url = ROOT + symbol + "?limit=1&sort=desc"
    req = urllib.request.Request(url, headers={"X-API-KEY": key, "Accept": "application/json"})
    # No redirect, no URL query credential, no proxy inherited from environment.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(req, timeout=timeout) as response:
        if response.geturl() != url:
            raise ValueError("unexpected endpoint")
        if response.headers and response.headers.get("Retry-After"):
            # Respect a provider-directed wait, including a 200 response.
            raise urllib.error.HTTPError(ROOT, response.status, "provider directed wait", response.headers, None)
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("oversized response")
    return json.loads(raw)

def probe(watch, minimum, *, previous=None, environ=None, clock=None, monotonic=None, fetch=None):
    """One bounded, read-only window; no price, symbol, timestamp or key in output.

    A success is an independent source capability result, not a decision/fill.
    Key alone never enables network access, and coverage cannot be combined
    with MIS. All candidate timestamps must remain fresh at the common cutoff.
    """
    environ = os.environ if environ is None else environ
    clock = clock or (lambda: dt.datetime.now(TZ))
    monotonic = monotonic or time.monotonic
    fetch = fetch or fetch_trade
    summary = empty_summary("fugle_intraday_trades", watch, minimum)
    if environ.get("FUGLE_INTRADAY_PROBE_ALLOWED") != "true":
        return summary
    key = environ.get("FUGLE_INTRADAY_API_KEY", "")
    if not isinstance(key, str) or not key or len(key) > 512 or not key.isascii() or any(c.isspace() for c in key):
        summary["state"] = "missing_or_invalid_key"
        return summary
    return probe_window(watch, minimum, summary=summary, previous=previous,
                        clock=clock, monotonic=monotonic,
                        fetch=lambda symbol, timeout: fetch(symbol, key, timeout))


def empty_summary(source, watch, minimum):
    return {"source": source, "state": "disabled", "watch_count": len(watch),
            "minimum": minimum, "requests": 0, "fresh_at_cutoff": 0,
            "coverage_pass": False, "reasons": {}, "public_ledger_modified": False}


class PrivateTransportStop(Exception):
    """Unknown private SDK failure: stop, without exposing error details."""


def probe_window(watch, minimum, *, summary, previous, clock, monotonic, fetch):
    """Shared read-only window. A transport must enforce the supplied timeout."""
    if (not 1 <= len(watch) <= MAX_SYMBOLS or not 1 <= minimum <= len(watch) or
            any(not isinstance(s, str) or not SYMBOL.fullmatch(s) for s in watch) or
            len(set(watch)) != len(watch)):
        summary["state"] = "invalid_watch"
        return summary
    start = clock()
    if not session(start):
        summary["state"] = "outside_session"
        return summary
    deadline = monotonic() + MAX_SECONDS
    stamps = {}
    reasons = Counter()
    summary["state"] = "completed"
    for symbol in watch:
        remaining = deadline - monotonic()
        before = clock()
        if remaining < 1 or not session(before) or before < start:
            summary["state"] = "bounded_stop"
            break
        summary["requests"] += 1
        try:
            payload = fetch(symbol, min(5, remaining))
        except PrivateTransportStop:
            summary["state"] = "private_transport_stop"
            reasons["private_transport_stop"] += 1
            break
        except urllib.error.HTTPError as exc:
            # Never print response, exception message, URL or headers.
            directed_wait = bool(exc.headers and exc.headers.get("Retry-After"))
            if exc.code in (401, 403, 429) or 300 <= exc.code < 400 or directed_wait:
                summary["state"] = {401:"authentication_denied", 403:"permission_denied",
                                    429:"rate_limited"}.get(exc.code, "redirect_blocked" if 300 <= exc.code < 400 else "server_directed_wait")
                reasons[summary["state"]] += 1
                break
            reasons["http_error"] += 1
        except (urllib.error.URLError, TimeoutError, OSError):
            reasons["transport_unavailable"] += 1
        except (ValueError, TypeError, OverflowError):
            reasons["invalid_response"] += 1
        else:
            received = clock()
            if received < before or monotonic() > deadline or not session(received):
                summary["state"] = "bounded_stop"
                break
            stamp, reason = parse_trade(payload, symbol, received)
            if stamp is not None and previous is not None and stamp <= previous:
                stamp, reason = None, "previous_decision_cutoff"
            reasons[reason] += 1
            if stamp is not None:
                stamps[symbol] = stamp
    cutoff = clock()
    if (session(cutoff) and cutoff >= start and monotonic() <= deadline and
            summary["state"] == "completed"):
        fresh = sum(0 <= (cutoff-s).total_seconds() <= MAX_AGE for s in stamps.values())
        summary["fresh_at_cutoff"] = fresh
        reasons["expired_at_cutoff"] = len(stamps) - fresh
        summary["coverage_pass"] = fresh >= minimum
    elif summary["state"] == "completed":
        summary["state"] = "bounded_stop"
    summary["reasons"] = dict(sorted(reasons.items()))
    return summary


class BurstProbe:
    """Invocation-local provider circuit breaker. No key, prices or rows cached.

    Keep MIS observations independent and unaffected. A terminal response
    prevents retrying this independent provider inside the same invocation,
    not during a later independent scheduled invocation.
    """
    def __init__(self, *, run=None):
        self.run = probe if run is None else run
        self.stop_reason = None

    def check(self, watch, minimum, *, previous=None):
        if self.stop_reason is not None:
            return None
        result = self.run(watch, minimum, previous=previous)
        if result["state"] in INVOCATION_STOP_STATES:
            self.stop_reason = result["state"]
        return result

