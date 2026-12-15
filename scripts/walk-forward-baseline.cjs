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
module.exports={predict};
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
 console.log("Historical baseline synthetic tests passed; not a production model");
}
