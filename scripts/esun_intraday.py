"""E.SUN market-data-only trade capability adapter.

No SDK/login or credentials are created here. A private caller supplies an
authorized read-only transport and explicit attestations. Every normalized
trade is admitted by the shared intraday_source_gate; only aggregate results
leave this module. Official API:
https://www.esunsec.com.tw/trading-platforms/api-trading/docs/market-data/http-api/intraday/trades/
"""
import datetime as dt
import math
import time
import urllib.error
from collections import Counter
from zoneinfo import ZoneInfo

from scripts import fugle_intraday as common
from scripts.intraday_source_gate import evaluate_source

TZ = ZoneInfo("Asia/Taipei")
SOURCE = "esun_intraday"
MAX_AGE = 60
MAX_SECONDS = 40
MIN_INTERVAL = 1.05
REQUIRED = ("source_authorized", "terms_verified", "identity_verified",
            "timestamp_verified", "ordinary_share_verified")


def session(now):
    return common.session(now)


def _normalize_trade(payload, symbol, observed_at):
    """Create one in-memory row for the common gate; never persist or emit it."""
    if not session(observed_at):
        return None, "outside_session"
    if not isinstance(payload, dict) or any(payload.get(k) != v for k, v in {
        "symbol": symbol, "exchange": "TWSE", "market": "TSE",
        "type": "EQUITY", "date": observed_at.astimezone(TZ).date().isoformat()
    }.items()):
        return None, "identity_or_date"
    if payload.get("isTrial", False) is not False:
        return None, "trial_trade"
    rows = payload.get("data")
    if not isinstance(rows, list) or not rows:
        return None, "empty_trades"
    row = rows[0]
    if not isinstance(row, dict):
        return None, "invalid_trade"
    if row.get("isTrial", False) is not False:
        return None, "trial_trade"
    serial, micros = row.get("serial"), row.get("time")
    size, price = row.get("size"), row.get("price")
    if type(serial) is not int or serial <= 0:
        return None, "invalid_serial"
    if type(size) is not int or size <= 0 or type(price) not in (int, float):
        return None, "invalid_trade"
    try:
        if not math.isfinite(price) or price <= 0:
            return None, "invalid_trade"
        if type(micros) is not int or not 10**15 <= micros < 10**16:
            return None, "invalid_timestamp"
        stamp = (dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(microseconds=micros)).astimezone(TZ)
    except (OverflowError, ValueError, OSError):
        return None, "invalid_timestamp"
    if stamp.date() != observed_at.astimezone(TZ).date() or not session(stamp):
        return None, "outside_trade_session"
    age = (observed_at - stamp).total_seconds()
    if age < 0:
        return None, "future_trade"
    if age > MAX_AGE:
        return None, "stale_trade"
    return {"symbol":symbol, "source":SOURCE, "exchange":"TWSE", "market":"TSE",
            "security_type":"EQUITY", "trade_at":stamp.isoformat(),
            "observed_at":observed_at.isoformat(), "price":price, "is_trial":False}, "fresh"


def parse_trade(payload, symbol, now):
    """Public parser contract exposes timestamp/reason only, never the price."""
    row, reason = _normalize_trade(payload, symbol, now)
    return (dt.datetime.fromisoformat(row["trade_at"]) if row else None), reason


def sdk_trade_request(reststock, symbol):
    """One provider-specific read-only call. Parent must enforce a hard deadline."""
    if not isinstance(symbol, str) or not common.SYMBOL.fullmatch(symbol):
        raise ValueError("invalid symbol")
    try:
        return reststock.intraday.trades(symbol=symbol, limit=1, sort="desc")
    except Exception:
        raise common.PrivateTransportStop() from None


def empty_summary(watch, minimum):
    return {"source": SOURCE, "state": "disabled", "watch_count": len(watch),
            "minimum": minimum, "requests": 0, "fresh_at_cutoff": 0,
            "coverage_pass": False, "reasons": {}, "public_ledger_modified": False,
            "source_mixing": False, "raw_prices_returned": False,
            "brokerage_orders_allowed": False}


def probe_window(watch, minimum, *, summary, previous, attestations, clock, monotonic, sleep, fetch):
    if (len(watch) != 20 or minimum != 16 or
        any(not isinstance(s, str) or not common.SYMBOL.fullmatch(s) for s in watch) or
        len(set(watch)) != 20):
        summary["state"] = "invalid_watch"
        return summary
    start = clock()
    if not session(start):
        summary["state"] = "outside_session"
        return summary
    deadline = monotonic() + MAX_SECONDS
    observations = []
    reasons = Counter()
    summary["state"] = "completed"
    last_request = None
    for index, symbol in enumerate(watch):
        if index:
            wait = MIN_INTERVAL - (monotonic() - last_request)
            if wait > 0:
                sleep(wait)
        remaining = deadline - monotonic()
        before = clock()
        if remaining < 1 or not session(before) or before < start:
            summary["state"] = "bounded_stop"
            break
        last_request = monotonic()
        summary["requests"] += 1
        try:
            payload = fetch(symbol, min(5, remaining))
        except common.PrivateTransportStop:
            summary["state"] = "private_transport_stop"
            reasons["private_transport_stop"] += 1
            break
        except urllib.error.HTTPError as exc:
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
        except Exception:
            summary["state"] = "private_transport_stop"
            reasons["private_transport_stop"] += 1
            break
        else:
            received = clock()
            if received < before or monotonic() > deadline or not session(received):
                summary["state"] = "bounded_stop"
                break
            row, reason = _normalize_trade(payload, symbol, received)
            if row is not None and previous is not None and dt.datetime.fromisoformat(row["trade_at"]) <= previous:
                row, reason = None, "previous_decision_cutoff"
            reasons[reason] += 1
            if row is not None:
                observations.append(row)
    cutoff = clock()
    if session(cutoff) and cutoff >= start and monotonic() <= deadline and summary["state"] == "completed":
        gate = evaluate_source(source=SOURCE, watch=watch, observations=observations,
                               now=cutoff, attestations=attestations)
        summary["fresh_at_cutoff"] = gate.get("fresh_count", 0)
        summary["coverage_pass"] = gate.get("coverage_pass") is True
        summary["state"] = gate.get("state", "blocked")
        summary["gate_reason"] = gate.get("reason")
        summary["accepted_count"] = len(gate.get("accepted_symbols", []))
        reasons["expired_or_rejected_at_cutoff"] = max(0, len(observations)-summary["fresh_at_cutoff"])
    elif summary["state"] == "completed":
        summary["state"] = "bounded_stop"
    summary["reasons"] = dict(sorted(reasons.items()))
    return summary


def probe(watch, minimum=16, *, allowed=False, attestations=None, previous=None,
          clock=None, monotonic=None, sleep=None, fetch=None):
    """Opt-in, single-source, <=60s, 20-symbol probe through the shared safety gate."""
    result = empty_summary(watch, minimum)
    if allowed is not True:
        return result
    if not isinstance(attestations, dict) or any(attestations.get(k) is not True for k in REQUIRED):
        result["state"] = "source_attestation_incomplete"
        return result
    if not callable(fetch):
        result["state"] = "private_transport_unavailable"
        return result
    return probe_window(watch, minimum, summary=result, previous=previous,
        attestations=attestations, clock=clock or (lambda: dt.datetime.now(TZ)),
        monotonic=monotonic or time.monotonic, sleep=sleep or time.sleep, fetch=fetch)
