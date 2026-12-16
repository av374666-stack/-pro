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
  const REFERENCE_SOURCE = "https://isin.twse.com.tw/isin/e_C_public.jsp?strMode=2";
  function validIsin(value) {
    if (typeof value !== "string" || !/^[A-Z]{2}[A-Z0-9]{9}[0-9]$/.test(value)) return false;
    const digits = Array.from(value, c => /[A-Z]/.test(c) ? String(c.charCodeAt(0)-55) : c).join("");
    return Array.from(digits).reverse().reduce((sum,c,i)=>{
      const n=Number(c)*(i%2?2:1); return sum+Math.floor(n/10)+n%10;
    },0)%10===0;
  }
  // A current identity snapshot, not a historical universe or a trading signal.
  function listedReference(value,today) {
    if (!validDate(today) || !value || value.schema_version!==1 || value.source!==REFERENCE_SOURCE ||
        value.scope!=="current_listed_ordinary_identity_only" || value.historical_membership_verified!==false ||
        !/^[0-9a-f]{64}$/.test(value.source_sha256||"") ||
        typeof value.retrieved_at!=="string" || !/^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d\+08:00$/.test(value.retrieved_at) ||
        !validDate(value.retrieved_at.slice(0,10)) || dayDelta(today,value.retrieved_at.slice(0,10))<0 ||
        dayDelta(today,value.retrieved_at.slice(0,10))>4 ||
        !Array.isArray(value.securities) || !Number.isSafeInteger(value.count) ||
        value.count<700 || value.count!==value.securities.length) return null;
    const byCode=new Map(), isins=new Set();
    for (const row of value.securities) {
      if (!row || typeof row.code!=="string" || !/^[1-9]\d{3}$/.test(row.code) ||
          row.market!=="TWSE" || row.security_type!=="ordinary" || !/^ES[A-Z]{4}$/.test(row.cfi||"") ||
          !validIsin(row.isin) || !validDate(row.listed_on) || row.listed_on>value.retrieved_at.slice(0,10) ||
          typeof row.name!=="string" || !row.name.trim() || byCode.has(row.code) || isins.has(row.isin)) return null;
      byCode.set(row.code,row.listed_on); isins.add(row.isin);
    }
    return byCode;
  }
  function statusFor(snapshot, market) {
    const status = snapshot?.status;
    if (!status || typeof status !== "object" || Array.isArray(status)) return null;
    const keys = Object.keys(status).filter(k => marketOf(k) === market);
    if (keys.length !== 1) return null;
    const value = status[keys[0]];
    return value && value.ok === true && value.cached !== true ? value : null;
  }
  function gate(snapshot, market, today, isStock, priceOf, reference) {
    market = marketOf(market);
    const empty = reason => ({rows: [], date: null, up: 0, down: 0, flat: 0, n: 0, coverage: 0, ready: false, reason});
    if (!hosts[market] || !validDate(today) || !Array.isArray(snapshot?.rows)) return empty("invalid_snapshot");
    const identities=market==="TWSE"?listedReference(reference,today):null;
    if(market==="TWSE"&&!identities)return empty("ordinary_reference_unverified");
    const status=statusFor(snapshot,market);
    if (!status || !officialSource(status.source,market)) return empty("market_refresh_unverified");
    const marketRows = snapshot.rows.filter(x => x && typeof x === "object" && marketOf(x.market) === market);
    const all=marketRows.filter(x=>isStock(x)&&(market!=="TWSE"||identities.has(String(x.code))));
    const counts = new Map();
    for (const x of marketRows) {
      const code=String(x.code);
      counts.set(code, (counts.get(code)||0)+1);
    }
    const current = all.filter(x => counts.get(String(x.code))===1 && /^[1-9]\d{3}$/.test(String(x.code)) &&
      officialSource(x.source,market) && validDate(x.date) && (market!=="TWSE"||identities.get(String(x.code))<=x.date) && dayDelta(today,x.date)>=0 &&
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
    const universeSize=market==="TWSE"?Array.from(identities.values()).filter(listedOn=>listedOn<=date).length:all.length;
    const n=up+down+flat, coverage=universeSize?n/universeSize:0;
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
  const api = Object.freeze({gate,officialSource,financialSource,validDate,listedReference});
  if (typeof module!=="undefined" && module.exports) module.exports=api;
  else g.ZhifuListedNavigation=api;
})(typeof globalThis!=="undefined"?globalThis:this);
