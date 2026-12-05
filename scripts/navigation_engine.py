"""Experimental navigation policy. Inputs must be independently verified.
No orders, network access or modification of holdings.
"""
import math
from datetime import date

def navigate(rows, today, horizon, previous=()):
    today=date.fromisoformat(today)
    if horizon not in (5,20,126,252):
        raise ValueError("Unsupported horizon")
    counts={}
    for r in rows:
        k=str(r.get("code",""))
        counts[k]=counts.get(k,0)+1
    eligible=[]
    for r in rows:
        try:
            code=str(r["code"])
            if not code or counts[code]!=1 or r["verified"] is not True or r["status"]!="experimental" or r["horizon"]!=horizon:
                continue
            age=(today-date.fromisoformat(r["as_of"])).days
            if not 0<=age<=4 or not r.get("sources"):
                continue
            estimate,lower,upper,cost=(r[k] for k in ("return_estimate","lower","upper","cost"))
            if not all(type(v) in (int,float) and math.isfinite(v) for v in (estimate,lower,upper,cost)):
                continue
            if not -1<lower<=estimate<=upper or not 0<=cost<1:
                continue
            net=(1+estimate)*(1-cost)-1
            downside=max(0.01,1-(1+lower)*(1-cost))
            if net<=0 or downside>.15 or net/downside<1:
                continue
            eligible.append({"code":code,"net_estimate":net,"downside_scenario":downside,"score":net/downside,"max_cash_fraction":min(.15,.01/downside),"as_of":r["as_of"]})
        except (KeyError,TypeError,ValueError,OverflowError):
            continue
    picks=sorted(eligible,key=lambda r:(-r["score"],r["code"]))[:5]
    current={r["code"] for r in picks}
    old=set(previous)
    return {"status":"review" if picks else "observe","horizon":horizon,"picks":picks,
            "added":sorted(current-old),"removed":sorted(old-current),
            "requires_user_confirmation":True,"automatic_orders":False}

if __name__=="__main__":
    base=dict(code="2330",verified=True,status="experimental",horizon=20,as_of="2026-12-04",sources=["fixture"],return_estimate=.12,lower=-.04,upper=.20,cost=.005)
    assert navigate([base],"2026-12-05",20)["status"]=="review"
    assert navigate([base,base],"2026-12-05",20)["status"]=="observe"
    assert navigate([base],"2026-12-10",20,["2330"])["removed"]==["2330"]
    assert navigate([dict(base,verified=False)],"2026-12-05",20)["picks"]==[]
    assert navigate([dict(base,lower=-.5)],"2026-12-05",20)["picks"]==[]
    assert len(navigate([dict(base,code=str(i)) for i in range(8)],"2026-12-05",20)["picks"])==5
    print("Navigation smoke tests passed")
