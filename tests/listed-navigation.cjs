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

// Run the actual inline paper ledger engine without a browser; isolated fixtures only.
const fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const html=fs.readFileSync(path.join(__dirname,"../index.html"),"utf8");
const start=html.indexOf("function dailyScenario(");
const end=html.indexOf("// Live trades: personal",start);
const gateLine=html.match(/^function dailyJointEligible\(.*$/m);
assert.ok(start>=0&&end>start&&gateLine,"inline paper engine missing");
const paper=vm.runInNewContext(html.slice(start,end)+"\n"+gateLine[0]+
  "\n({dailyScenario,dailyPaperCreate,dailyPaperReplay,dailyPaperBook,dailyPaperBookAdd,dailyPaperBookAdvance,dailyPaperBookSummary,dailyHoldingComparison,dailyResearchEvidence,dailyIntradayEvidence,dailyIntradayBrief})");
const makePlan=(day,capital,code="2330")=>paper.dailyPaperCreate(day,capital,[{code,label:"fixture",short:true,
  model:paper.dailyScenario(100,10,15,capital,true)}],.002);
const legacy=makePlan("2026-12-21",100000);
const initial=JSON.stringify(legacy);
let cohorts=paper.dailyPaperBookAdd(paper.dailyPaperBook(legacy),makePlan("2026-12-22",200000));
assert.equal(cohorts.schema,2);
assert.equal(cohorts.plans[0],legacy);
assert.throws(()=>paper.dailyPaperBookAdd(cohorts,makePlan("2026-12-22",10000)));
assert.throws(()=>paper.dailyPaperBook({schema:2,plans:[cohorts.plans[1],legacy]}));
assert.throws(()=>paper.dailyPaperBook({schema:99,plans:[]}));
assert.throws(()=>paper.dailyPaperBook({schema:2,plans:[{...legacy,capital:-1}]}));
function advance(book,day,close,eligible=true,hour="06"){
 const row={code:"2330",date:day,market:"TWSE",close};
 return paper.dailyPaperBookAdvance(book,{TWSE:{ready:true,date:day,rows:[row],up:10,down:1}},
   eligible?[{x:row,v:{ttm_eps:10,industry_pe:15}}]:[],Date.parse(day+"T"+hour+":00:00Z"));
}
assert.equal(advance(cohorts,"2026-12-23",100,true,"05"),cohorts);
cohorts=advance(cohorts,"2026-12-23",100);
let report=paper.dailyPaperBookSummary(cohorts);
assert.equal(report.totals.capital,300000);
assert.equal(report.totals.buys,2);
assert.equal(report.totals.active,2);
assert.equal(report.watch.day,"2026-12-22");
assert.equal(advance(cohorts,"2026-12-23",99),cohorts);
cohorts=advance(cohorts,"2026-12-24",99);
assert.equal(paper.dailyPaperBookSummary(cohorts).totals.buys,4);
cohorts=advance(cohorts,"2026-12-25",109);
report=paper.dailyPaperBookSummary(cohorts);
assert.equal(report.totals.sells,4);
assert.equal(report.totals.active,0);
assert.equal(report.watch,null);
assert.ok(report.totals.net>0&&Math.abs(report.totals.net-report.totals.realized-report.totals.unrealized)<1e-6);
assert.ok(Math.abs(report.totals.cash-report.totals.capital-report.totals.realized)<1e-6);
assert.equal(JSON.stringify(legacy),initial);
const mixedCohorts=paper.dailyPaperBookAdd(paper.dailyPaperBook(legacy),makePlan("2026-12-22",200000,"2317"));
const changed=advance(mixedCohorts,"2026-12-23",100);
assert.equal(changed.plans[0].observations.length,1);
assert.equal(changed.plans[1],mixedCohorts.plans[1]);
console.log("Multi-day paper ledger: migration, date guard, separate capital, closing fills, fees, totals, missing quote isolation PASS (synthetic)");

// Existing holdings compared read-only with the same vetted listed prices and selected models.
const hc1={code:"2330",name:"fixture A",market:"TWSE",close:"100",date:"2026-12-21"};
const hc2={code:"2317",name:"fixture B",market:"TWSE",close:"90",date:"2026-12-21"};
const hcPulse={TWSE:{ready:true,rows:[hc1,hc2],up:20,down:10}};
const hcCandidates=[{x:hc1,v:{ttm_eps:10,industry_pe:15},price:100}];
const hcChoices=[{code:"2330",short:true,model:paper.dailyScenario(100,10,15,100000,true)}];
const hcHoldings=[{s:"2330",q:100,c:120,fee:20},{s:"2330",q:10,c:120,fee:10},{s:"2317",q:10,c:80,fee:10},{s:"0050",q:100,c:50}];
const hcOriginal=JSON.stringify(hcHoldings);
const hc=paper.dailyHoldingComparison(hcHoldings,hcPulse,hcCandidates,hcChoices,100000,.002);
assert.equal(hc.rows[0].code,"2330");
assert.equal(hc.rows[0].pnl,-2230);
assert.equal(hc.rows[0].qty,110);
assert.equal(hc.rows[0].horizons[0].selected,true);
assert.equal(hc.rows[0].horizons[0].rank,hcChoices[0].model.rank);
assert.equal(hc.rows[0].horizons[1].count,0);
assert.equal(hc.rows[1].pnl,90);
assert.equal(hc.rows[1].horizons[0].rank,null);
assert.equal(hc.rows[2].pnl,null);
assert.equal(JSON.stringify(hcHoldings),hcOriginal);
const hcStale=paper.dailyHoldingComparison(hcHoldings,{TWSE:{...hcPulse.TWSE,ready:false}},hcCandidates,hcChoices,100000,.002);
assert.ok(hcStale.rows.every(h=>h.pnl===null&&h.horizons.every(m=>m.rank===null)));
const hcDup=paper.dailyHoldingComparison(hcHoldings,{TWSE:{...hcPulse.TWSE,rows:[hc1,hc1,hc2]}},hcCandidates,hcChoices,100000,.002);
assert.equal(hcDup.rows.find(h=>h.code==="2330").pnl,null);
console.log("Read-only listed holding comparison: loss, duplicate holdings, same candidate rank, missing financials, unverified quotes PASS (synthetic)");

// Release binding and fail-closed independent-horizon evidence.
const rH=(sessions,n=0)=>({sessions,complete_segments:n?1:0,date_folds:n?30:0,oos_folds:n,
oos_rows:n?3000:0,missing_oos_rows:n?5:0,mae:n?.02:null,zero_mae:n?.03:null,momentum_mae:n?.04:null,
status:n>=20?"research_beats_baselines":"insufficient_independent_folds",required_oos_folds:20,production_eligible:false});
const rEvidence={schema_version:1,scope:"twse_raw_close_multisegment_research_only",release_sha:"a".repeat(40),
as_of:"2026-12-26",latest_report:"2026-12-24",verified_reports:100,verified_segments:2,latest_segment_sessions:20,longest_segment_sessions:80,
historical_membership_verified:false,corporate_actions_verified:false,publication_time_verified:false,net_return_verified:false,
production_eligible:false,horizons:[rH(5,20),rH(20),rH(126)]};
const validateResearch=d=>paper.dailyResearchEvidence(d,"a".repeat(40),"2026-12-26");
assert.equal(validateResearch(rEvidence),rEvidence);
for(const bad of [{...rEvidence,production_eligible:true},{...rEvidence,release_sha:"b".repeat(40)},
 {...rEvidence,as_of:"2026-12-27"},{...rEvidence,horizons:[rH(5,20),rH(5),rH(126)]},
 {...rEvidence,horizons:[{...rH(5,2),status:"research_beats_baselines"},rH(20),rH(126)]},
 {...rEvidence,horizons:[{...rH(5),mae:0},rH(20),rH(126)]}])assert.equal(validateResearch(bad),null);
console.log("Independent listed research: release binding, insufficient data, and fail-closed production gate PASS (synthetic)");

// Independently validate the release-bound mobile projection, not a live signal.
const warm={selected:"momentum",reason:"warmup",paired_count:0,mean_proxy_pnl:{momentum:null,gentle:null}};
const stagedEmpty={rule:"prospective_five_frame_split_v1",completed:0,incomplete:0,last_trial:null,pending:null};
const ie={staged:stagedEmpty,schema_version:1,scope:"twse_intraday_trade_proxy_research_only",rule:"previous_close_bounded_watch_v1",
 release_sha:"a".repeat(40),ledger_sha256:"b".repeat(64),generated_at:"2026-12-28T11:00:00+08:00",
 source:"https://mis.twse.com.tw/stock/api/getStockInfo.jsp",observed_sessions:0,observed_frames:0,last_day:null,last_observed_at:null,
 last_frame_count:0,watch_count:0,marks_count:0,watch_selection_rule:null,watch_min_marks:0,watch_market_covered:null,watch_market_universe:null,watch_eligible_count:null,plan_state:"waiting_first_observation",pick_codes:[],previous_picks:null,
 completed_proxy_trials:0,last_proxy_pnl:null,adaptive_rule:"matched_nonoverlap_pair_v1",completed_matched_pairs:0,next_policy:warm,last_decision_policy:null,virtual_cash_per_trial:100000,slot_budget:10000,max_plan_allocation:50000,
 planned_budget_cap:0,unallocated_budget:100000,real_orders:false,execution_verified:false,production_eligible:false,portfolio_performance_verified:false};
const checked=d=>paper.dailyIntradayEvidence(d,"a".repeat(40),Date.parse("2026-12-28T11:01:00+08:00"));
assert.equal(checked(ie),ie);
const openingReady={rule:"prospective_preopen_readiness_v1",checked_at:"2026-12-28T08:40:00+08:00",status:"ready_liquidity",baseline_day:"2026-12-24",watch_count:20,minimum:16,market_covered:800,market_universe:1000,archive_repaired:true};
const openingSummary={...ie,opening_readiness:openingReady,next_capture_policy:{watch_count:20,watch_rule:"prior_close_diverse_watch_v2",policy:{rule:"prospective_opening_batch_v1",mode:"full_first",reason:"warmup",full_windows:0,split_windows:0,full_utility:0,split_utility:0}}};
assert.equal(checked(openingSummary),openingSummary);
assert.match(paper.dailyIntradayBrief(openingSummary),/前日活躍名單已準備.*等待實際盤中觀察/);
for(const bad of [{...openingReady,checked_at:"2026-12-28T09:00:00+08:00"},{...openingReady,minimum:15},{...openingReady,baseline_day:"2026-12-28"},{...openingReady,status:"blocked_baseline"},{...openingReady,market_covered:500}])assert.equal(checked({...openingSummary,opening_readiness:bad}),null);
const openingBlocked={...openingReady,status:"blocked_baseline",baseline_day:null,watch_count:0,minimum:0,market_covered:0,market_universe:0,archive_repaired:false};
const blockedSummary={...ie,opening_readiness:openingBlocked,next_capture_policy:null};
assert.equal(checked(blockedSummary),blockedSummary);
assert.match(paper.dailyIntradayBrief(blockedSummary),/收盤基準未核驗・觀望/);

const iRecord={...ie,observed_sessions:1,observed_frames:3,last_day:"2026-12-28",last_observed_at:"2026-12-28T10:30:00+08:00",
 last_frame_count:3,watch_count:5,marks_count:5,watch_selection_rule:"previous_close_bounded_watch_v1",watch_min_marks:5,plan_state:"research_plan",pick_codes:["2330"],previous_picks:["2317"],
 completed_proxy_trials:1,last_proxy_pnl:-200,last_decision_policy:warm,planned_budget_cap:10000,unallocated_budget:90000};
assert.equal(checked(iRecord),iRecord);
const times=["09:30","09:45","10:00","10:15","10:30"].map(x=>"2026-12-28T"+x+":00+08:00");
const leg=(cap,b,s,debit,credit)=>({code:"2330",capital_cap:cap,buy_time:times[b],sell_time:times[s],buy_proxy:100,sell_proxy:101,shares:cap===10000?90:45,buy_debit:debit,sell_credit:credit,net_pnl:credit-debit});
const trial={signal_at:times[0],closed_at:times[4],observed_at:times,picks:["2330"],single_legs:[leg(10000,1,4,9100,9200)],split_legs:[leg(5000,1,3,4550,4600),leg(5000,2,4,4550,4610)],single_net_pnl:100,split_net_pnl:110};
const stagedRecord={...iRecord,observed_frames:5,last_frame_count:5,staged:{...stagedEmpty,completed:1,last_trial:trial}};
assert.equal(checked(stagedRecord),stagedRecord);
const pendingRecord={...iRecord,staged:{...stagedEmpty,pending:{signal_at:times[0],picks:["2330"],steps_observed:2}}};
assert.equal(checked(pendingRecord),pendingRecord);
for(const bad of [{...stagedRecord,staged:{...stagedRecord.staged,last_trial:{...trial,split_net_pnl:999}}},{...stagedRecord,staged:{...stagedRecord.staged,last_trial:{...trial,split_legs:[leg(5000,0,3,4550,4600),trial.split_legs[1]]}}},{...iRecord,staged:{...stagedEmpty,completed:1,last_trial:trial}},{...pendingRecord,staged:{...pendingRecord.staged,pending:{...pendingRecord.staged.pending,steps_observed:4}}}])assert.equal(checked(bad),null);

const diverse={...iRecord,watch_selection_rule:"prior_close_diverse_watch_v2",watch_count:20,watch_min_marks:16,marks_count:16,
 watch_market_covered:800,watch_market_universe:1000,watch_eligible_count:700};
assert.equal(checked(diverse),diverse);
const liquid={...diverse,watch_liquidity:{rule:"prior_official_transaction_count_v1",report_day:"2026-12-24",matched_count:700}};
assert.equal(checked(liquid),liquid);
for(const bad of [{...liquid.watch_liquidity,matched_count:19},{...liquid.watch_liquidity,matched_count:1e6},{...liquid.watch_liquidity,report_day:"2026-12-28"},{...liquid.watch_liquidity,rule:"unverified"}])assert.equal(checked({...liquid,watch_liquidity:bad}),null);
assert.equal(checked({...iRecord,watch_liquidity:liquid.watch_liquidity}),null);
const diverseIncomplete={...diverse,marks_count:15,plan_state:"observe_incomplete",pick_codes:[],planned_budget_cap:0,unallocated_budget:100000};
assert.equal(checked(diverseIncomplete),diverseIncomplete);
const health={rule:"prospective_capture_health_v1",source:ie.source,checked_at:"2026-12-28T10:59:00+08:00",watch_rule:"prior_close_diverse_watch_v2",watch_count:20,minimum:16,outcome:"no_fresh_window_marks",fresh_count:0,frame_at:null,attempt_count:2,transport_failures:1,stale_rows:18,missing_trade_rows:2};
const withHealth={...diverseIncomplete,latest_capture_check:health};
assert.equal(checked(withHealth),withHealth);
assert.match(paper.dailyIntradayBrief(withHealth),/0／20 檔.*觀望/);
const opening={rule:"prospective_opening_batch_v1",mode:"full_first",reason:"warmup",full_windows:0,split_windows:0,full_utility:0,split_utility:0};
const newCheck={...health,opening_policy:opening,opening_requested:20};
const nextOpening={watch_rule:health.watch_rule,watch_count:20,policy:{...opening,mode:"split_first",full_windows:1}};
const adaptiveHealth={...diverseIncomplete,latest_capture_check:newCheck,next_capture_policy:nextOpening};
assert.equal(checked(adaptiveHealth),adaptiveHealth);
assert.match(paper.dailyIntradayBrief(adaptiveHealth),/全批先取.*觀望/);
for(const bad of [{...newCheck,opening_requested:10},{...newCheck,opening_policy:{...opening,mode:"split_first"}},{...newCheck,opening_policy:{...opening,full_utility:1}},{...newCheck,opening_policy:{...opening,rule:"unverified"}}]) assert.equal(checked({...adaptiveHealth,latest_capture_check:bad}),null);
for(const bad of [{...nextOpening,watch_count:19},{...nextOpening,policy:{...nextOpening.policy,mode:"full_first"}},{...nextOpening,policy:{...nextOpening.policy,full_utility:1001}}]) assert.equal(checked({...adaptiveHealth,next_capture_policy:bad}),null);

assert.equal(checked({...ie,latest_capture_check:health}).observed_frames,0);
for(const bad of [{...health,fresh_count:1},{...health,minimum:15},{...health,checked_at:"2026-12-28T12:00:00+08:00"},{...health,frame_at:diverse.last_observed_at},{...health,unexpected:true},{...health,stale_rows:41},{...health,checked_at:"2026-12-28T08:59:00+08:00"}])assert.equal(checked({...diverseIncomplete,latest_capture_check:bad}),null);
const recorded={...health,outcome:"recorded",checked_at:"2026-12-28T10:30:01+08:00",fresh_count:15,frame_at:diverse.last_observed_at};
assert.equal(checked({...diverseIncomplete,latest_capture_check:recorded}).latest_capture_check,recorded);
assert.equal(checked({...diverseIncomplete,latest_capture_check:{...recorded,frame_at:"2026-12-28T10:29:00+08:00"}}),null);

for(const invalid of [{...diverse,marks_count:15},{...diverse,watch_min_marks:15},{...diverse,watch_market_covered:500},{...diverse,watch_eligible_count:19},{...diverse,watch_selection_rule:"previous_close_bounded_watch_v1"}])assert.equal(checked(invalid),null);
for(const bad of [{...ie,real_orders:true},{...ie,last_proxy_pnl:0},{...ie,release_sha:"b".repeat(40)},
 {...iRecord,last_observed_at:"2026-12-28T12:00:00+08:00"},{...iRecord,marks_count:4},
 {...iRecord,pick_codes:["2330","2330"]},{...iRecord,unallocated_budget:100000},{...iRecord,previous_picks:null},
 {...iRecord,completed_proxy_trials:2},{...iRecord,source:"https://example.invalid"},{...iRecord,production_eligible:true}])assert.equal(checked(bad),null);
assert.equal(paper.dailyIntradayEvidence(iRecord,"",Date.parse("2026-12-28T11:01:00+08:00")),null);
const paused={selected:"observe",reason:"both_nonpositive",paired_count:5,mean_proxy_pnl:{momentum:-10,gentle:0}};
const pausedRecord={...iRecord,observed_frames:16,last_frame_count:16,completed_matched_pairs:5,next_policy:paused,last_decision_policy:paused,
 plan_state:"observe_policy_paused",pick_codes:[],planned_budget_cap:0,unallocated_budget:100000};
assert.equal(checked(pausedRecord),pausedRecord);
for(const bad of [{...pausedRecord,next_policy:{...paused,selected:"gentle"}},
 {...pausedRecord,completed_matched_pairs:6},{...pausedRecord,last_decision_policy:warm},
 {...pausedRecord,plan_state:"research_plan",pick_codes:["2330"],planned_budget_cap:10000,unallocated_budget:90000},
 {...ie,next_policy:{...warm,mean_proxy_pnl:{momentum:0,gentle:0}}},
 {...iRecord,adaptive_rule:"fake"}])assert.equal(checked(bad),null);
console.log("Intraday mobile summary: empty, risk gate, release binding, timestamps, budget, adaptive policy and proxy outcomes PASS (synthetic)");
