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
regular file owned by the runner user, not a symlink, with no group/other
permissions such as mode 0600), and FUBON_CERT_PASSWORD. The runner rejects
certificate paths that are shared, symlinked, non-regular, or owned by another
user before launching the SDK worker. Never use a shell command containing the
actual values, and never put them into the public project.

Call scripts.fubon_private_runner.probe_private(watch) with the fixed,
prospectively selected 20 listed ordinary shares from the validated official
universe; this runner does not select securities or verify the trading calendar.
The private scheduler must independently require an official normal session.
Before reading credentials, both parent and worker require CPython 3.8–3.13,
Linux on x86-64 or ARM64, glibc 2.17+, and the exact pinned official
fubon-neo 2.5.0 package. Unsupported runtimes (including native Android/Bionic),
missing SDKs and version mismatches fail closed before login. A glibc Linux
userland hosted on an Android device remains unverified until tested on that
device. The worker uses a single API-key login, initializes market data, and
only queries the latest trade through the official stock trades endpoint. The
entire worker (including login) is bounded by 40 seconds, and the parent rejects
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

## Credential-free Linux SDK preflight (separate from private market runner)
The official SDK download page now links to PyPI `fubon-neo`. The 2.5.0 Linux
wheels are pinned by their published SHA-256 checksums in
`requirements-fubon-preflight.txt` (glibc 2.17+, x86-64 and ARM64). PyPI does
not provide build provenance for this release; a checksum checks file identity,
not the native code's trustworthiness. Use only the official source.
The separate public-repository CI performs a **credential-free import only**
on actual standard x86-64 and ARM64 Linux runners in a fresh venv and network
namespace, without any secrets or SDK login. It never runs the private market
probe. No SDK binaries, credentials or quote data are uploaded or published.
The local diagnostic:
`python -I scripts/fubon_runtime_preflight.py` checks the runtime (no import);
`python -I scripts/fubon_runtime_preflight.py --import-sdk` requires the verified
pinned SDK installed in the active venv and a clean, network-isolated host.
It suppresses output, limits import time, and checks the documented SDK method
surface without constructing an SDK. Do not import native libraries on a host
holding secrets for this diagnostic. An import pass is **not** a successful
account login, authorization, session, market quote, Android compatibility,
or production readiness. Android native/Bionic is not a supported target;
an ARM64 glibc Linux userland on Android is only a candidate until tested on the
actual device. Do not install anything on the user's phone just for CI.
Official platform and download documentation:
- https://www.fbs.com.tw/TradeAPI/docs/install-compatibility/
- https://www.fbs.com.tw/TradeAPI/docs/download/download-sdk/
- https://pypi.org/project/fubon-neo/2.5.0/
