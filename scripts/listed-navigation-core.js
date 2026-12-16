/* Read-only daily quote gate for the mobile navigation path. No order or storage writes. */
(function (g) {
  "use strict";
  const hosts = {TWSE: new Set(["openapi.twse.com.tw", "www.twse.com.tw"]), TPEX: new Set(["www.tpex.org.tw"])};
  const marketOf = x => typeof x === "string" ? x.toUpperCase() : "";
  function officialSource(value, market) {
    if (typeof value !== "string" || /[\s\x00-\x1f\\]/.test(value)) return false;
    try {
      const u = new URL(value);
      return u.protocol === "https:" && !u.username && !u.password && !u.port &&
        !!hosts[marketOf(market)]?.has(u.hostname);
    } catch { return false; }
  }
  function validDate(value) {
    return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value) &&
      Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 10) === value;
  }
  const dayDelta = (a,b) => (Date.parse(a)-Date.parse(b))/86400000;
  function statusFor(snapshot, market) {
    const status = snapshot?.status;
    if (!status || typeof status !== "object" || Array.isArray(status)) return null;
    const keys = Object.keys(status).filter(k => marketOf(k) === market);
    if (keys.length !== 1) return null;
    const value = status[keys[0]];
    return value && value.ok === true && value.cached !== true ? value : null;
  }
  function gate(snapshot, market, today, isStock, priceOf) {
    market = marketOf(market);
    const empty = reason => ({rows: [], date: null, up: 0, down: 0, flat: 0, n: 0, coverage: 0, ready: false, reason});
    if (!hosts[market] || !validDate(today) || !Array.isArray(snapshot?.rows)) return empty("invalid_snapshot");
    const status=statusFor(snapshot,market);
    if (!status || !officialSource(status.source,market)) return empty("market_refresh_unverified");
    const marketRows = snapshot.rows.filter(x => x && typeof x === "object" && marketOf(x.market) === market);
    const all=marketRows.filter(isStock);
    const counts = new Map();
    for (const x of marketRows) {
      const code=String(x.code);
      counts.set(code, (counts.get(code)||0)+1);
    }
    const current = all.filter(x => counts.get(String(x.code))===1 && /^[1-9]\d{3}$/.test(String(x.code)) &&
      officialSource(x.source,market) && validDate(x.date) && dayDelta(today,x.date)>=0 &&
      dayDelta(today,x.date)<=4 && priceOf(x)>0);
    const date = current.map(x=>x.date).sort().at(-1);
    if (!date) return empty("no_fresh_official_quotes");
    const rows=current.filter(x=>x.date===date);
    let up=0, down=0, flat=0;
    for (const x of rows) {
      if (!officialSource(x.previous_source,market) || !validDate(x.previous_date) ||
          dayDelta(date,x.previous_date)<1 || dayDelta(date,x.previous_date)>7) continue;
      const previous=priceOf({close:x.previous_close,date:x.previous_date});
      if (!(previous>0)) continue;
      const close=priceOf(x);
      if (close>previous) up++; else if (close<previous) down++; else flat++;
    }
    const n=up+down+flat, coverage=all.length?n/all.length:0;
    return {rows,date,up,down,flat,n,coverage,ready:n>=30&&coverage>=.6,
      reason:n>=30&&coverage>=.6?"ready":"insufficient_market_breadth"};
  }
  function financialSource(row, market) {
    if (!row || marketOf(row.market)!==marketOf(market) || !officialSource(row.source_url,market)) return false;
    if (row.source_urls !== undefined) {
      if (!row.source_urls || typeof row.source_urls!=="object" || Array.isArray(row.source_urls)) return false;
      for (const u of Object.values(row.source_urls)) if (u != null && !officialSource(u,market)) return false;
    }
    return true;
  }
  const api = Object.freeze({gate,officialSource,financialSource,validDate});
  if (typeof module!=="undefined" && module.exports) module.exports=api;
  else g.ZhifuListedNavigation=api;
})(typeof globalThis!=="undefined"?globalThis:this);
