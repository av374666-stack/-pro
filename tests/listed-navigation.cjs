"use strict";
const assert=require("node:assert/strict");
const {gate,officialSource,financialSource,listedReference}=require("../scripts/listed-navigation-core.js");
const source="https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL";
const prior="https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX";
const otc="https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes";
const today="2026-12-16";
const isStock=x=>x.type!=="ETF";
const price=x=>typeof x.close==="number"&&Number.isFinite(x.close)&&x.close>0?x.close:null;
const make=(market,src)=>Array.from({length:700},(_,i)=>({market,code:String(1001+i),close:101,previous_close:100,date:today,previous_date:"2026-12-15",source:src,previous_source:market==="TWSE"?prior:otc}));
const listed=make("TWSE",source), other=make("TPEx",otc);
const base={rows:[...listed,...other],status:{TWSE:{ok:true,source},TPEx:{ok:true,source:otc}}};
const isinFor=code=>{
  const prefix="TW"+String(code).padStart(9,"0");
  const digits=Array.from(prefix,c=>/[A-Z]/.test(c)?String(c.charCodeAt(0)-55):c).join("")+"0";
  const sum=Array.from(digits).reverse().reduce((s,c,i)=>{const n=Number(c)*(i%2?2:1);return s+Math.floor(n/10)+n%10;},0);
  return prefix+String((10-sum%10)%10);
};
const reference={schema_version:1,source:"https://isin.twse.com.tw/isin/e_C_public.jsp?strMode=2",
  retrieved_at:today+"T01:00:00+08:00",source_sha256:"a".repeat(64),scope:"current_listed_ordinary_identity_only",
  historical_membership_verified:false,count:listed.length,securities:listed.map(x=>({code:x.code,name:"fixture "+x.code,market:"TWSE",
    security_type:"ordinary",cfi:"ESVUFR",isin:isinFor(x.code),listed_on:"2000-01-01"}))};
const check=(q,ready,n=ready?700:0,market="TWSE",ref=reference)=>{const result=gate(q,market,today,isStock,price,ref);assert.equal(result.ready,ready);assert.equal(result.n,n);return result};
check(base,true);
check({...base,status:{...base.status,TPEx:{ok:false,cached:true}}},true);
check({...base,status:{...base.status,TWSE:{ok:false,cached:true}}},false);
check({...base,status:{...base.status,TWSE:{ok:true,cached:true,source}}},false);
check({...base,status:{TPEx:base.status.TPEx}},false);
check({...base,status:{...base.status,TWSE:{ok:true,source:otc}}},false);
check({...base,status:{...base.status,TWSE:{ok:false},twse:{ok:true,source}}},false);
check({...base,status:{...base.status,TWSE:{ok:false}}},true,700,"TPEX");
check({...base,rows:[...other,...listed.map(x=>({...x,source:otc}))]},false);
check({...base,rows:[...other,...listed.map(x=>({...x,previous_source:otc}))]},false);
check({...base,rows:[...other,...listed.map(x=>({...x,date:"2026-12-11"}))]},false);
check({...base,rows:[...other,...listed.map(x=>({...x,date:"2026-12-17"}))]},false);
check({...base,rows:[...other,...listed.map(x=>({...x,date:"2026-02-30"}))]},false);
check({...base,rows:[...other,...listed.map(x=>({...x,previous_date:today}))]},false);
let dup=check({...base,rows:[...base.rows,{...listed[0],type:"ETF"},null]},true,699);
assert.ok(!dup.rows.some(x=>x.code===listed[0].code));
let mixed=check({...base,rows:[...base.rows,{...listed[0],code:"9999",date:"2026-12-15"}]},true);
assert.ok(!mixed.rows.some(x=>x.code==="9999"));
assert.equal(listedReference(reference,today).size,700);
for (const bad of [null,{}, {...reference,count:699},{...reference,retrieved_at:"2026-12-10T01:00:00+08:00"},
    {...reference,retrieved_at:"2026-12-17T01:00:00+08:00"},{...reference,source:"https://example.org"},
    {...reference,historical_membership_verified:true},{...reference,source_sha256:"fake"},
    {...reference,securities:[reference.securities[1],...reference.securities.slice(1)]},
    {...reference,securities:[{...reference.securities[0],isin:"TW0000010010x"},...reference.securities.slice(1)]},
    {...reference,securities:[{...reference.securities[0],cfi:"CEOGES"},...reference.securities.slice(1)]}]) {
  assert.equal(listedReference(bad,today),null);
  check(base,false,0,"TWSE",bad);
  check(base,true,700,"TPEX",bad);
}
const unknown={...listed[0],code:"9999"};
assert.ok(!check({...base,rows:[...base.rows,unknown]},true).rows.some(x=>x.code==="9999"));
const incomplete=check({...base,rows:[...listed.slice(0,100),...other]},false,100);
assert.equal(incomplete.coverage,100/700);
const newlyListed={...reference,securities:[{...reference.securities[0],listed_on:today},...reference.securities.slice(1)]};
assert.ok(!check({...base,rows:[...listed.map(x=>({...x,date:"2026-12-15",previous_date:"2026-12-14"})),...other]},true,699,"TWSE",newlyListed).rows.some(x=>x.code===listed[0].code));
for(const value of ["https://www.tpex.org.tw/foo","http://www.twse.com.tw/foo","https://www.twse.com.tw.evil.invalid/a","https://user@www.twse.com.tw/a","https://www.twse.com.tw:444/a","https://www.twse.com.tw\\evil.invalid/a",null])assert.equal(officialSource(value,"TWSE"),false);
assert.equal(officialSource(prior,"TWSE"),true);
assert.equal(financialSource({market:"TWSE",source_url:source,source_urls:{income:source,balance:prior}},"TWSE"),true);
assert.equal(financialSource({market:"TWSE",source_url:otc},"TWSE"),false);
assert.equal(financialSource({market:"TWSE",source_url:source,source_urls:{income:otc}},"TWSE"),false);
assert.equal(financialSource({market:"TPEx",source_url:source},"TWSE"),false);
assert.equal(gate({rows:null},"TWSE",today,isStock,price).ready,false);
console.log("Listed navigation isolation: all synthetic regression groups passed (no market-performance claim)");
