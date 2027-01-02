# E.SUN market-data-only adapter

This is a credential-free adapter layer for the official E.SUN market-data SDK.
It is deliberately separate from the trade/order SDK and has no order API.
It does not log in, load config.ini, retain credentials, publish quotes, or
write the public MIS ledger. A private host must provide the already-authorized
read-only SDK transport and attest source authorization, terms, identity,
timestamps and TWSE ordinary-share classification before enabling the probe.

Official REST endpoint: `intraday/trades/{symbol}`. The documented response
contains `date`, `type`, `exchange`, `market`, `symbol` and a `data` array
with `price`, `size`, `time` (Unix microseconds) and `serial`. The adapter
requests one latest trade per symbol, validates the same-session timestamp and
rejects trial, stale, future, wrong-market, malformed and permission-denied
records. It spaces calls by at least 1.05 seconds, caps the whole window at
40 seconds, stops immediately on authentication/permission/rate-limit/redirect
or provider-directed wait, and returns aggregate counts only.

The official basic individual plan lists 60 intraday HTTP calls/minute and five
WebSocket subscriptions; one HTTP request per each of the fixed 20 symbols per
observation window fits the documented basic HTTP call budget if no other
application calls consume it. The developer tier requires the documented
simulated-trading unlock; this project does not require or place any real order
to obtain it. Verify current account eligibility, provider terms and allowed
usage before enabling. Do not open a new account or purchase a subscription
for this lane.

A synthetic unit-test pass proves only parser and gate behavior. It is not an
account login, permission grant, actual quote, Android compatibility, or
production connectivity. Never put config.ini, keys, raw prices, account data
or SDK exception text in GitHub, Actions, Pages, logs, artifacts or chat.

Official docs:
- https://www.esunsec.com.tw/trading-platforms/api-trading/docs/market-data/http-api/intraday/trades/
- https://www.esunsec.com.tw/trading-platforms/api-trading/docs/faq/price_and_plan/
- https://www.esunsec.com.tw/trading-platforms/api-trading/docs/market-data/intro/
