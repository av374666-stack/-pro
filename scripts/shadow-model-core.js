/* Experimental, read-only shadow model. No real orders. */
(function(g){
"use strict";
const mean=a=>a.reduce((s,x)=>s+x,0)/a.length;
function eligibleObservation(x){
 const recorded=Date.parse(x.recorded_at); if(!Number.isFinite(recorded)||!/(Z|[+-]\d{2}:\d{2})$/.test(x.recorded_at))return false;
 const localDay=new Date(recorded+8*3600000).toISOString().slice(0,10);
 return x.observation?.eligible_for_evaluation!==false&&x.observation?.status!=="quarantined_not_point_in_time"&&x.observation?.date>localDay&&x.observation?.date>x.signal_date;
}
function evaluate(rows){
 const clean=rows.filter(x=>eligibleObservation(x)&&Number.isFinite(x.feature)&&Number.isFinite(x.observation?.raw_price_return)&&typeof x.signal_date==="string"&&x.observation.date>x.signal_date);
 const dates=[...new Set(clean.map(x=>x.signal_date))].sort(), results=[];
 for(const date of dates){
  const train=clean.filter(x=>x.observation.date<date);
  if(train.length<30)continue;
  const mx=mean(train.map(x=>x.feature)),my=mean(train.map(x=>x.observation.raw_price_return));
  const v=train.reduce((s,x)=>s+(x.feature-mx)**2,0);
  if(v<1e-10)continue;
  const b=train.reduce((s,x)=>s+(x.feature-mx)*(x.observation.raw_price_return-my),0)/v;
  for(const x of clean.filter(x=>x.signal_date===date)){
   const prediction=my+b*(x.feature-mx);
   if(Number.isFinite(prediction))results.push({code:x.code,date,prediction,actual:x.observation.raw_price_return,baseline:my});
  }
 }
 const mae=results.length?mean(results.map(x=>Math.abs(x.prediction-x.actual))):null;
 const baselineMAE=results.length?mean(results.map(x=>Math.abs(x.baseline-x.actual))):null;
 return {trainingSamples:clean.length,validationSamples:results.length,mae,baselineMAE,eligible:results.length>=100&&mae<baselineMAE,results,scope:"experimental unadjusted price return; no execution or investment recommendation"};
}
function horizons(rows){
 const specs=[["short",1,5],["medium",6,28],["long",29,183]];
 return Object.fromEntries(specs.map(([name,min,max])=>{
 const subset=rows.filter(x=>{const days=(Date.parse(x.observation?.date)-Date.parse(x.signal_date))/86400000;return days>=min&&days<=max;});
 return [name,{...evaluate(subset),minCalendarDays:min,maxCalendarDays:max}];
 }));
}
function selfTest(){
 const empty=evaluate([]);if(empty.eligible||empty.mae!==null)throw Error("empty guard");
 const rows=Array.from({length:40},(_,i)=>({code:String(i),feature:i/100,signal_date:"2026-01-01",recorded_at:"2026-01-01T08:00:00+08:00",observation:{date:"2026-01-02",raw_price_return:i/200}}));
 rows.push({code:"test",feature:.2,signal_date:"2026-01-03",recorded_at:"2026-01-03T08:00:00+08:00",observation:{date:"2026-01-04",raw_price_return:.1}});
 const r=evaluate(rows);if(r.validationSamples!==1||r.mae>1e-10||r.eligible)throw Error("walk-forward guard");
 if(evaluate([{...rows[0],recorded_at:'2026-01-02T10:00:00+08:00'}]).trainingSamples!==0)throw Error('late signal guard');
 return true;
}
g.ZhifuShadowCore={evaluate,horizons,selfTest};
})(typeof globalThis!=="undefined"?globalThis:this);
