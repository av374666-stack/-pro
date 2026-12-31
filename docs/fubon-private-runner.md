# Fubon Neo private capability runner
The public site and scheduled public capture do not use this runner. Do not put
market credentials, certificate files, login results, quote payloads or prices
in the public repository, Actions, artifacts or Pages.

Prerequisites: an approved private Linux host, applicable Fubon data-use
permission, official supported Neo Python SDK, and a Fubon API key explicitly
restricted in the official portal to market-data access (no order permission).
The account holder must personally authorize the use and securely configure the
private host. No password or one-time code is needed in this repository.

The two opt-in flags are FUBON_INTRADAY_PROBE_ALLOWED and
FUBON_MARKET_ONLY_KEY_CONFIRMED, both exactly true. The private credential store
provides FUBON_PERSONAL_ID, FUBON_MARKET_API_KEY, FUBON_CERT_PATH (absolute
existing path), FUBON_CERT_PASSWORD. Never use a shell command containing the
actual values, and never put them into the public project.

Call scripts.fubon_private_runner.probe_private(watch) with the fixed,
prospectively selected 20 listed ordinary shares from the validated official
universe; this runner does not select securities or verify the trading calendar.
The private scheduler must independently require an official normal session.
The worker uses a single API-key login, initializes market data, and only
queries the latest trade through the official stock trades endpoint. The entire
worker (including login) is bounded by 40 seconds, and the parent rejects
unrecognized result fields. The market-only-key flag is an explicit operator
attestation, not an SDK permission inspection.

The result is aggregate capability evidence only: no prices, account details,
symbols, timestamps, fills or investment decisions. It does not yet enable
the private shadow engine or prove a successful actual connection. Validate the
actual SDK behavior and provider terms (including any native logs) on an
authorized private host before activating. SDK output is suppressed and the
temporary working directory is private; no guarantees are made about an
unverified native library's external filesystem/network behavior. No public
CI credential configuration is supported. The runner rejects the real host
GitHub Actions marker even when a caller supplies a conflicting configuration.

Official references:
- https://www.fbs.com.tw/TradeAPI/docs/trading/api-key-apply/
- https://www.fbs.com.tw/TradeAPI/docs/trading/library/python/login/loginAPIKey/
- https://www.fbs.com.tw/TradeAPI/docs/market-data/http-api/intraday/trades/
