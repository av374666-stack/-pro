"use strict";
const {eligibleLabel}=require("./forward-label-validation.cjs");
// Independent horizon baseline; training labels must be known before prediction.
function predict(rows,horizon,asOf,minSamples=30){
 if(!Array.isArray(rows)||!Number.isInteger(minSamples)||minSamples<2)return null;
 const seen=new Set(), values=[];
 for(const row of rows){
  if(!row||typeof row.symbol!=="string"||!row.symbol.trim()||typeof row.outcomePublishedDate!=="string"||row.outcomePublishedDate>=asOf)continue;
  const y=eligibleLabel(row,horizon,asOf);
  if(y===null)continue;
  const key=JSON.stringify([row.symbol,row.entryDate,row.exitDate]);
  if(seen.has(key))return null; // ambiguous duplicate evidence
  seen.add(key); values.push(y);
 }
 if(values.length<minSamples)return null;
 const mean=values.reduce((a,b)=>a+b,0)/values.length;
 const risk=Math.sqrt(values.reduce((a,b)=>a+(b-mean)**2,0)/(values.length-1));
 if(!Number.isFinite(mean)||!Number.isFinite(risk))return null;
 return {horizon,asOf,samples:values.length,expectedNetReturn:mean,historicalStdDev:risk,method:"historical-mean-baseline",productionEligible:false};
}

/**
 * Walk-forward evidence evaluator for one horizon, not a deployable signal.
 * All predictions precede entry; only outcomes published strictly before the
 * prediction day may train the baseline. A fold can contain multiple symbols,
 * but folds may never overlap in calendar time (including publication delay).
 * Equal-weight fold errors avoid counting correlated securities as independent
 * time observations. No caller-supplied label may authorize production.
 */
function evaluate(rows,horizon,cutoff,{minSamples=30,minFolds=20}={}){
 const canonicalDate=s=>typeof s==="string"&&/^\d{4}-\d{2}-\d{2}$/.test(s)&&
  Number.isFinite(Date.parse(s))&&new Date(s).toISOString().slice(0,10)===s;
 const empty=(status)=>({status,horizon,cutoff,folds:0,observations:0,
  requiredFolds:minFolds,mae:null,zeroReturnMae:null,productionEligible:false});
 if(!Array.isArray(rows)||!["short","medium","long"].includes(horizon)||
    !canonicalDate(cutoff)||!Number.isInteger(minSamples)||minSamples<2||
    !Number.isInteger(minFolds)||minFolds<2)return empty("invalid_input");
 const groups=new Map(),seen=new Set(),verifiedRows=[];
 for(const row of rows){
  if(!row||typeof row.symbol!=="string"||!/^\d{4}$/.test(row.symbol))continue;
  const actual=eligibleLabel(row,horizon,cutoff);
  if(actual===null)continue;
  const key=JSON.stringify([row.symbol,row.entryDate,row.exitDate]);
  if(seen.has(key))return empty("ambiguous_duplicate_evidence");
  seen.add(key);
  verifiedRows.push(row);
  const day=row.featurePublishedDate;
  if(!groups.has(day))groups.set(day,[]);
  groups.get(day).push({row,actual});
 }
 let earliestNext="",observations=0;
 const folds=[];
 for(const [day,group] of [...groups].sort(([a],[b])=>a.localeCompare(b))){
  if(day<=earliestNext)continue;
  // A symbol counted twice in a single test fold is ambiguous.
  if(new Set(group.map(x=>x.row.symbol)).size!==group.length)
   return empty("ambiguous_fold_symbols");
  const prediction=predict(verifiedRows,horizon,day,minSamples);
  if(!prediction)continue;
  const outcomeDate=group.map(x=>x.row.outcomePublishedDate).sort().at(-1);
  earliestNext=outcomeDate;
  const mean=a=>a.reduce((sum,v)=>sum+v,0)/a.length;
  const estimate=prediction.expectedNetReturn;
  const mae=mean(group.map(x=>Math.abs(x.actual-estimate)));
  const zeroMae=mean(group.map(x=>Math.abs(x.actual)));
  if(!Number.isFinite(mae)||!Number.isFinite(zeroMae))return empty("nonfinite_metric");
  observations+=group.length;
  folds.push({predictionDate:day,lastOutcomePublishedDate:outcomeDate,
   trainingSamples:prediction.samples,observations:group.length,mae,zeroReturnMae:zeroMae});
 }
 if(folds.length<minFolds)return {...empty("insufficient_independent_folds"),
  folds:folds.length,observations};
 const mae=folds.reduce((s,f)=>s+f.mae,0)/folds.length;
 const zeroReturnMae=folds.reduce((s,f)=>s+f.zeroReturnMae,0)/folds.length;
 if(!Number.isFinite(mae)||!Number.isFinite(zeroReturnMae))return empty("nonfinite_metric");
 return {status:mae<zeroReturnMae?"research_baseline_beats_zero":"research_baseline_not_beaten",
  horizon,cutoff,folds:folds.length,observations,requiredFolds:minFolds,
  mae,zeroReturnMae,foldDetails:folds,productionEligible:false,
  evidenceStatus:"caller_supplied_labels_not_independently_verified"};
}
module.exports={predict,evaluate};
if(require.main===module){
 const assert=require("node:assert/strict");
 const x={symbol:"TEST1",market:"TWSE",securityType:"ordinary",verified:true,source:"synthetic only",featureDate:"2025-01-01",featurePublishedDate:"2025-01-02",entryDate:"2025-01-03",exitDate:"2025-01-06",outcomePublishedDate:"2025-01-06",entryPrice:100,exitPrice:105,shares:100,exitShares:100,cashDistributions:0,buyFee:20,sellFee:20,tax:30,slippage:10};
 const rows=[x,{...x,symbol:"TEST2",exitPrice:95}];
 const p=predict(rows,"short","2025-01-07",2);
 assert.equal(p.samples,2);assert.ok(p.historicalStdDev>0);assert.equal(p.productionEligible,false);
 assert.equal(predict(rows,"short","2025-01-06",2),null);
 assert.equal(predict(rows,"medium","2025-01-07",2),null);
 assert.equal(predict([...rows,x],"short","2025-01-07",2),null);
 assert.equal(predict(rows,"short","2025-01-07"),null);

 // Dated, deterministic synthetic labels: independent short folds, with
 // deliberately overlapping dates, future labels and wrong-venue rows.
 const dated=(symbol,start,exit,outcome,price=105)=>({...x,symbol,
  featureDate:start,featurePublishedDate:start,
  entryDate:new Date(Date.parse(start)+86400000).toISOString().slice(0,10),
  exitDate:exit,outcomePublishedDate:outcome,exitPrice:price});
 const evidence=[
  dated("2330","2025-01-01","2025-01-04","2025-01-04"),
  dated("2317","2025-01-05","2025-01-08","2025-01-08"),
  dated("2330","2025-01-09","2025-01-12","2025-01-13"),
  dated("2317","2025-01-10","2025-01-13","2025-01-13",95),
  dated("2330","2025-01-14","2025-01-17","2025-01-17"),
  dated("2317","2025-01-18","2025-01-21","2025-01-21"),
 ];
 const ev=evaluate(evidence,"short","2025-01-22",{minSamples:2,minFolds:2});
 assert.equal(ev.folds,3);assert.equal(ev.observations,3);
 assert.equal(ev.foldDetails[0].predictionDate,"2025-01-09");
 assert.equal(ev.foldDetails[0].trainingSamples,2);
 assert.equal(ev.foldDetails[1].predictionDate,"2025-01-14");
 assert.equal(ev.productionEligible,false);
 assert.ok(Number.isFinite(ev.mae));
 assert.equal(evaluate(evidence,"medium","2025-01-22",{minSamples:2,minFolds:2}).folds,0);
 assert.equal(evaluate(evidence,"long","2025-01-22",{minSamples:2,minFolds:2}).folds,0);
 assert.equal(evaluate([...evidence,evidence[0]],"short","2025-01-22").status,"ambiguous_duplicate_evidence");
 assert.equal(evaluate(evidence,"short","2025-01-12",{minSamples:2,minFolds:2}).status,"insufficient_independent_folds");
 const future={...evidence.at(-1),symbol:"2454",outcomePublishedDate:"2025-02-01"};
 assert.deepEqual(evaluate([...evidence,future],"short","2025-01-22",{minSamples:2,minFolds:2}),ev);
 assert.deepEqual(evaluate([...evidence,{...evidence[0],symbol:"2454",market:"TPEx"}],"short","2025-01-22",{minSamples:2,minFolds:2}),ev);
 console.log("Historical baseline and independent walk-forward fold synthetic tests passed; not a production model");
}
