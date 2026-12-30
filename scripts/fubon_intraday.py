"""Private Fubon Neo read-only capability adapter; never publishes quotes.

Official API: https://www.fbs.com.tw/TradeAPI/docs/market-data/http-api/intraday/trades/
The native SDK must be initialized outside this module on an authorized private
host with a market-data-only key. Never pass account objects or credentials
here, and never invoke from public Pages or the public capture workflow.
"""
import datetime as dt
import time
import urllib.error

from scripts import fugle_intraday as common

SOURCE = "fubon_neo_intraday_trades"


def sdk_trade_request(reststock, symbol):
    """One provider-specific SDK call. The private caller owns hard timeouts.

    Do not invoke repeatedly after a failure. No account/trade API is used.
    The SDK exception text could contain sensitive data: never emit it.
    """
    if not isinstance(symbol, str) or not common.SYMBOL.fullmatch(symbol):
        raise ValueError("invalid symbol")
    try:
        return reststock.intraday.trades(symbol=symbol, limit=1, sort="desc")
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        if type(status) is int and (status in (401, 403, 429) or 300 <= status < 400):
            raise urllib.error.HTTPError("", status, "provider error", {}, None) from None
        raise common.PrivateTransportStop() from None


def probe(watch, minimum=16, *, allowed=False, fetch=None, previous=None,
          clock=None, monotonic=None):
    """Capability only. fetch(symbol, timeout) must be externally deadline-bound.

    A private runner must verify credentials and provider permissions, and
    isolate the SDK in a killable process; no raw native SDK call is used here
    automatically. Fail closed without affirmative opt-in and a transport.
    """
    result = common.empty_summary(SOURCE, watch, minimum)
    if allowed is not True:
        return result
    if not callable(fetch):
        result["state"] = "private_transport_unavailable"
        return result
    # This product's independent feed gate is fixed, not caller configurable.
    if len(watch) != 20 or minimum != 16:
        result["state"] = "invalid_watch"
        return result
    return common.probe_window(
        watch, minimum, summary=result, previous=previous,
        clock=clock or (lambda: dt.datetime.now(common.TZ)),
        monotonic=monotonic or time.monotonic, fetch=fetch)
