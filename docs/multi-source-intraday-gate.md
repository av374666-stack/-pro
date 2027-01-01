# Multi-source listed-stock intraday safety gate

## Parallel lanes, one admission boundary

| Lane | Status | Constraint |
|---|---|---|
| TWSE MIS | Existing public observation path | Public visibility is not blanket automated-use or redistribution permission; trade proxies are not executable bid/ask. |
| Fubon Neo | Existing private read-only adapter and isolated runner | Requires the user's own approved market-data-only credentials and a private persistent host. |
| Fugle | Existing optional independent adapter | Requires separate user authorization/key and provider terms; never combine coverage with another provider. |
| E.SUN | Research/preflight lane | Do not claim access or free entitlement until account eligibility, terms, SDK/runtime and live timestamps are verified. |
| Yuanta SPARK | Research/preflight lane | Do not claim access or free entitlement until account eligibility, terms, SDK/runtime and live timestamps are verified. |
| Android ARM64 | Runtime lane | Candidate only until actual device, libc/native SDK, secure credential storage and background execution are verified. |

The lanes are independent investigations, not a quote pool. Each provider must pass independently against the same fixed 20-symbol TWSE ordinary-share watch. Never add 8 symbols from one source to 8 from another to manufacture 16/20.

## Admission rules

scripts/intraday_source_gate.py is a fail-closed aggregate admission boundary. An adapter must attest, after its own verification, all of:
- source authorization and applicable terms;
- TWSE/TSE ordinary-share identity;
- source timestamps and trade semantics;
- one provider only, 20 unique symbols;
- at least 16 valid same-session trades no older than 60 seconds at a common Taiwan-time cutoff;
- no trial/simulated records, future timestamps, duplicates or invalid prices.

The gate returns only aggregate status and accepted symbols; it never returns raw prices. A pass means eligible for paper-strategy review only, not an automatic fill, not proof of executable bid/ask liquidity, and never permission to place a brokerage order. The existing paper-execution engine must still require strictly later independent execution evidence and cost/risk checks. If any attestation is absent, the result is blocked.

## Deployment and privacy

- Never put API keys, certificates, raw licensed prices, account data or native SDK exception text in GitHub Actions logs, public Pages, repository data or chat.
- Public GitHub Actions are suitable for public tests and non-secret preflight only, not a persistent private brokerage runtime.
- Keep provider credentials and licensed quote processing on a user-authorized private host/device.
- No new subscription, account opening, signature, real order or change to StickerBridge is implied.
- ETF and OTC work remains paused; this change is listed ordinary shares only.

## Verification

Run python -m unittest test_intraday_source_gate -v

Tests use synthetic fixtures only. They do not prove any provider is connected, authorized, fresh in production, or available on Android.
