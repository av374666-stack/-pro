"""Single fail-closed admission gate for listed-stock intraday paper research."""
from datetime import datetime, time
from decimal import Decimal, InvalidOperation
import re
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Taipei")
MIN_WATCH, MIN_FRESH, MAX_AGE_SECONDS = 20, 16, 60
SOURCES = frozenset({"twse_mis", "fubon_neo_intraday_trades", "fugle_intraday_trades", "esun_intraday", "yuanta_spark_intraday"})
# Broker/product labels are not proof of independent market-data lineage.
# E.SUN's official documentation identifies Fugle as the technology provider.
PROVIDER_FAMILIES = {
    "twse_mis": "twse_mis",
    "fubon_neo_intraday_trades": "fubon_neo",
    "fugle_intraday_trades": "fugle",
    "esun_intraday": "fugle",
    "yuanta_spark_intraday": "yuanta_spark",
}
SYMBOL = re.compile(r"[0-9]{4,6}")
REQUIRED_ATTESTATIONS = ("source_authorized", "terms_verified", "identity_verified", "timestamp_verified", "ordinary_share_verified")


def independent_sources(first, second):
    """True only when both known feeds have distinct documented provider families."""
    a, b = PROVIDER_FAMILIES.get(first), PROVIDER_FAMILIES.get(second)
    return a is not None and b is not None and a != b


def _timestamp(value, field):
    if not isinstance(value, str):
        raise ValueError("invalid " + field)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("invalid " + field) from exc
    if parsed.tzinfo is None:
        raise ValueError("timezone required for " + field)
    return parsed.astimezone(TZ)


def _price(value):
    if isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() and result > 0 else None


def evaluate_source(*, source, watch, observations, now, attestations):
    """Evaluate one provider only. Raw prices are never returned or persisted."""
    if not isinstance(source, str) or source not in SOURCES:
        return _blocked("unknown_source")
    if not isinstance(now, datetime) or now.tzinfo is None:
        return _blocked("invalid_clock")
    local_now = now.astimezone(TZ)
    if local_now.weekday() >= 5 or not time(9) <= local_now.time() <= time(13, 30):
        return _blocked("outside_session")
    if not isinstance(watch, (list, tuple)) or len(watch) != MIN_WATCH:
        return _blocked("watch_must_contain_20")
    if any(not isinstance(s, str) or not SYMBOL.fullmatch(s) for s in watch):
        return _blocked("invalid_watch_symbol")
    if len(set(watch)) != MIN_WATCH:
        return _blocked("duplicate_watch_symbol")
    if not isinstance(attestations, dict) or any(attestations.get(k) is not True for k in REQUIRED_ATTESTATIONS):
        return _blocked("source_attestation_incomplete")
    if not isinstance(observations, list):
        return _blocked("invalid_observations")

    by_symbol = {}
    for row in observations:
        if not isinstance(row, dict):
            continue
        symbol = row.get("symbol")
        if not isinstance(symbol, str) or symbol not in watch or symbol in by_symbol:
            continue
        if (row.get("source") != source or row.get("exchange") != "TWSE"
                or row.get("market") != "TSE" or row.get("security_type") != "EQUITY"
                or row.get("is_trial") is not False or _price(row.get("price")) is None):
            continue
        try:
            trade_at = _timestamp(row.get("trade_at"), "trade_at")
            observed_at = _timestamp(row.get("observed_at"), "observed_at")
        except ValueError:
            continue
        age = (local_now - trade_at).total_seconds()
        delay = (observed_at - trade_at).total_seconds()
        if age < 0 or age > MAX_AGE_SECONDS or delay < 0 or observed_at > local_now:
            continue
        if trade_at.date() != local_now.date():
            continue
        by_symbol[symbol] = trade_at

    fresh = len(by_symbol)
    passed = fresh >= MIN_FRESH
    return {
        "schema": 1, "source": source,
        "state": "paper_review_eligible" if passed else "observe_only",
        "watch_count": MIN_WATCH, "fresh_count": fresh,
        "minimum_fresh": MIN_FRESH, "max_age_seconds": MAX_AGE_SECONDS,
        "coverage_pass": passed,
        "accepted_symbols": sorted(by_symbol) if passed else [],
        "source_mixing": False, "raw_prices_returned": False,
        "brokerage_orders_allowed": False,
        "reason": "single_source_gate_passed" if passed else "fresh_coverage_below_16",
    }


def _blocked(reason):
    return {"schema": 1, "state": "blocked", "coverage_pass": False,
            "accepted_symbols": [], "source_mixing": False,
            "raw_prices_returned": False, "brokerage_orders_allowed": False,
            "reason": reason}
