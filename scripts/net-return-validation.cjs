/* Offline validation only; no order execution or production promotion. */
"use strict";
function netReturn(x){
 if(x?.verified !== true || !x.source || !x.entryDate || !x.exitDate || x.exitDate<=x.entryDate) return null;
 const keys=["entryPrice","exitPrice","shares","exitShares","cashDistributions","buyFee","sellFee","tax","slippage"];
 if(!keys.every(k=>Number.isFinite(x[k])&&x[k]>=0)||x.entryPrice<=0||x.exitPrice<=0||x.shares<=0||x.exitShares<=0)return null;
 const cost=x.entryPrice*x.shares+x.buyFee;
 const proceeds=x.exitPrice*x.exitShares+x.cashDistributions-x.sellFee-x.tax-x.slippage;
 return Number.isFinite(proceeds/cost)?proceeds/cost-1:null;
}
module.exports={netReturn};
if(require.main===module){
 const assert=require("node:assert/strict");
 const x={verified:true,source:"synthetic test only",entryDate:"2025-01-01",exitDate:"2025-02-01",entryPrice:100,exitPrice:55,shares:100,exitShares:200,cashDistributions:200,buyFee:20,sellFee:20,tax:33,slippage:10};
 assert.ok(Math.abs(netReturn(x)-(11137/10020-1))<1e-12);
 for(const k of ["tax","cashDistributions","exitShares","slippage"])assert.equal(netReturn({...x,[k]:null}),null);
 assert.equal(netReturn({...x,verified:false}),null);
 assert.equal(netReturn({...x,exitDate:x.entryDate}),null);
 console.log("net return synthetic tests passed");
}
