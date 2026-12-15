"use strict";
const {netReturn}=require("./net-return-validation.cjs");
const horizons=Object.freeze({short:[1,5],medium:[7,28],long:[30,183]});
function eligibleLabel(row,horizon,cutoff){
 const range=horizons[horizon];
 if(!Array.isArray(range)||!row||row.market!=="TWSE"||row.securityType!=="ordinary"||row.verified!==true)return null;
 const date=s=>typeof s==="string"&&/^\d{4}-\d{2}-\d{2}$/.test(s)&&Number.isFinite(Date.parse(s))&&new Date(s).toISOString().slice(0,10)===s;
 if(![row.featureDate,row.featurePublishedDate,row.entryDate,row.exitDate,row.outcomePublishedDate,cutoff].every(date))return null;
 if(row.featureDate>row.featurePublishedDate||row.featurePublishedDate>=row.entryDate||row.exitDate>row.outcomePublishedDate||row.outcomePublishedDate>cutoff)return null;
 const days=(Date.parse(row.exitDate)-Date.parse(row.entryDate))/86400000;
 if(days<range[0]||days>range[1])return null;
 return netReturn(row);
}
module.exports={eligibleLabel,horizons};
if(require.main===module){
 const assert=require("node:assert/strict");
 const x={market:"TWSE",securityType:"ordinary",verified:true,source:"synthetic only",featureDate:"2025-01-01",featurePublishedDate:"2025-01-02",entryDate:"2025-01-03",exitDate:"2025-01-06",outcomePublishedDate:"2025-01-06",entryPrice:100,exitPrice:105,shares:100,exitShares:100,cashDistributions:0,buyFee:20,sellFee:20,tax:30,slippage:10};
 assert.ok(eligibleLabel(x,"short","2025-01-07")>0);
 assert.equal(eligibleLabel(x,"medium","2025-01-07"),null);
 assert.equal(eligibleLabel(x,"short","2025-01-05"),null);
 assert.equal(eligibleLabel({...x,featurePublishedDate:x.entryDate},"short","2025-01-07"),null);
 assert.equal(eligibleLabel({...x,market:"TPEx"},"short","2025-01-07"),null);
 assert.equal(eligibleLabel({...x,securityType:"ETF"},"short","2025-01-07"),null);
 assert.ok(eligibleLabel({...x,exitDate:"2025-01-17",outcomePublishedDate:"2025-01-18"},"medium","2025-01-18")>0);
 assert.ok(eligibleLabel({...x,exitDate:"2025-03-03",outcomePublishedDate:"2025-03-04"},"long","2025-03-04")>0);
 console.log("Forward label synthetic tests passed; calendar-day horizons; no trained model");
}
