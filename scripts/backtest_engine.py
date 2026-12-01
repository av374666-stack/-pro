"""Single-security buy-and-hold kernel; not a historical universe strategy."""
import math
from datetime import date

def simulate(rows, events, capital, fee=0.001425, tax=0.003, reinvest=True):
    if not rows or not math.isfinite(capital) or capital<=0 or not 0<=fee<1 or not 0<=tax<1:
        raise ValueError("Invalid inputs")
    dates=[date.fromisoformat(r["date"]) for r in rows]
    if dates!=sorted(set(dates)): raise ValueError("Invalid trading calendar")
    prices=[float(r["close"]) for r in rows]
    if any(not math.isfinite(p) or p<=0 for p in prices): raise ValueError("Invalid price")
    byday={}
    for e in events:
        d=date.fromisoformat(e["date"])
        if e["type"]=="cash_payment": raise ValueError("Use cash_dividend with ex-date and payment date")
        if dates[0]<d<=dates[-1] and d not in dates: raise ValueError("Event date missing from prices")
        byday.setdefault(d,[]).append(e)
    cash=float(capital)
    shares=math.floor(cash/(prices[0]*(1+fee)))
    cash-=shares*prices[0]*(1+fee)
    trades=[dict(date=str(dates[0]),side="buy",shares=shares,price=prices[0])]
    curve=[]
    peak=capital
    drawdown=0
    dividends=0
    receivables={}
    seen=set()
    for i,(d,p) in enumerate(zip(dates,prices)):
        if i:
            for e in byday.get(d,[]):
                v=float(e["value"])
                if not math.isfinite(v) or v<0: raise ValueError("Invalid corporate action")
                if e["type"]=="split":
                    if v<=0 or not (shares*v).is_integer(): raise ValueError("Unresolved fractional split")
                    shares=int(shares*v)
                elif e["type"]=="cash_dividend":
                    pay=date.fromisoformat(e["payment_date"])
                    if pay<d: raise ValueError("Payment before entitlement")
                    key=(d,pay,v)
                    if key in seen: raise ValueError("Duplicate dividend")
                    seen.add(key)
                    receivables[pay]=receivables.get(pay,0)+shares*v
                else: raise ValueError("Unknown corporate action")
            paid=sum(receivables.pop(k) for k in list(receivables) if k<=d)
            cash+=paid
            dividends+=paid
            if reinvest and paid:
                n=math.floor(cash/(p*(1+fee)))
                if n:
                    cash-=n*p*(1+fee)
                    shares+=n
                    trades.append(dict(date=str(d),side="buy",shares=n,price=p))
        equity=cash+shares*p*(1-fee-tax)+sum(receivables.values())
        peak=max(peak,equity)
        drawdown=min(drawdown,equity/peak-1)
        curve.append(dict(date=str(d),equity=equity))
    end=curve[-1]["equity"]
    years=(dates[-1]-dates[0]).days/365.2425
    return dict(final=end,total_return=end/capital-1,cagr=(end/capital)**(1/years)-1 if years else None,max_drawdown=drawdown,dividends=dividends,curve=curve,trades=trades)
