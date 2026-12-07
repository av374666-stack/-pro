"""Experimental navigation policy. Inputs must be independently verified.
No orders, network access or modification of holdings.
"""
import math
from datetime import date
import re
from urllib.parse import urlsplit

# URL structure and provider allowlist are necessary, not proof of evidence.
SOURCE_DOMAINS = ('twse.com.tw', 'tpex.org.tw', 'finmindtrade.com', 'fugle.tw', 'finance.yahoo.com', 'yuantaetfs.com', 'cathaysite.com.tw')

def valid_sources(sources):
    if not isinstance(sources, list) or not sources:
        return False
    for source in sources:
        if not isinstance(source, str) or any(c.isspace() or ord(c)<32 for c in source) or '\\' in source:
            return False
        try:
            u=urlsplit(source)
            host=u.hostname or ''
            if u.scheme!='https' or u.username is not None or u.password is not None or u.port not in (None,443):
                return False
            if not any(host==d or host.endswith('.'+d) for d in SOURCE_DOMAINS):
                return False
        except ValueError:
            return False
    return True


def valid_code(code):
    return isinstance(code, str) and re.fullmatch(r"[0-9]{4,6}[A-Z]?", code) is not None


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
            if not valid_code(code) or counts[code]!=1 or r["verified"] is not True or r["status"]!="experimental" or r["horizon"]!=horizon:
                continue
            age=(today-date.fromisoformat(r["as_of"])).days
            if not 0<=age<=4 or not valid_sources(r.get("sources")):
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

def navigate_portfolio(rows, today, previous=()):
    """Joint experimental allocation; compare only within each horizon."""
    groups=[navigate(rows=[r for r in rows if r.get("horizon")==h], today=today, horizon=h) for h in (5,20,126,252)]
    picks=[]
    used=set()
    cash=0.0
    risk=0.0
    for rank in range(5):
        for group in groups:
            if rank>=len(group["picks"]) or len(picks)>=5:
                continue
            p=group["picks"][rank]
            if p["code"] in used:
                continue
            fraction=min(p["max_cash_fraction"], .75-cash, (.05-risk)/p["downside_scenario"])
            if fraction<=1e-9:
                continue
            picks.append(dict(p,horizon=group["horizon"],max_cash_fraction=fraction))
            used.add(p["code"])
            cash+=fraction
            risk+=fraction*p["downside_scenario"]
    return {"status":"review" if picks else "observe","picks":picks,
            "cash_fraction":cash,"scenario_risk_fraction":risk,
            "added":sorted(used-set(previous)),"removed":sorted(set(previous)-used),
            "requires_user_confirmation":True,"automatic_orders":False}

def allocate_selected(plan, selected, cash, holding_values=None, portfolio_value=None):
    """Recompute experimental cash allocations without modifying holdings or orders."""
    if type(cash) not in (int, float) or not math.isfinite(cash) or cash < 0:
        raise ValueError("Invalid available cash")
    picks = plan["picks"]
    if not isinstance(picks, list) or len(picks) > 5 or any(not isinstance(p, dict) or not valid_code(p.get("code")) for p in picks) or len({p["code"] for p in picks}) != len(picks):
        raise ValueError("Invalid or duplicate portfolio picks")
    if not isinstance(selected, (list, tuple, set, frozenset)) or any(not valid_code(code) for code in selected):
        raise ValueError("Selection must be a collection of valid codes")
    codes = set(selected)
    if not codes.issubset({p["code"] for p in picks}):
        raise ValueError("Unknown selection")
    # Optional existing exposure: cap post-buy single-name weight at 15%.
    if holding_values is not None:
        if not isinstance(holding_values, dict) or any(not valid_code(k) or type(v) not in (int, float) or not math.isfinite(v) or v < 0 for k, v in holding_values.items()):
            raise ValueError("Invalid holdings")
        if type(portfolio_value) not in (int, float) or not math.isfinite(portfolio_value) or portfolio_value < sum(holding_values.values()) + cash:
            raise ValueError("Invalid portfolio value")
    elif portfolio_value is not None:
        raise ValueError("Holdings required with portfolio value")
    # Reject an empty or unvalued portfolio rather than infer concentration.
    if holding_values is not None and portfolio_value <= 0 and cash > 0:
        raise ValueError("Missing portfolio valuation")
    remaining = math.floor(cash * .75)
    risk_left = cash * .05
    allocations = []
    for p in picks:
        if p["code"] not in codes:
            continue
        downside = p["downside_scenario"]
        if type(downside) not in (int, float) or not math.isfinite(downside) or not .01 <= downside <= .15:
            raise ValueError("Invalid downside")
        cap = p["max_cash_fraction"]
        if type(cap) not in (int, float) or not math.isfinite(cap) or not 0 <= cap <= .15:
            raise ValueError("Invalid plan cash cap")
        exposure_room = cash if holding_values is None else max(0, portfolio_value * .15 - holding_values.get(p["code"], 0))
        amount = max(0, math.floor(min(cash * cap, cash * .15, cash * .01 / downside, remaining, risk_left / downside, exposure_room)))
        remaining -= amount
        risk_left -= amount * downside
        allocations.append({"code": p["code"], "budget": amount, "scenario_loss": amount * downside})
    spent = sum(p["budget"] for p in allocations)
    return {"allocations": allocations, "budget": spent, "remaining_cash": cash-spent,
            "automatic_orders": False, "requires_user_confirmation": True}

def available_daily_cash(budget, day, executions):
    """Read-only confirmed execution ledger; sale proceeds require settlement.
    Budget is newly entered for day and excludes proceeds recorded here.
    Amounts are integer TWD including fees and taxes.
    """
    day = date.fromisoformat(day)
    if type(budget) is not int or budget < 0:
        raise ValueError("Invalid daily budget")
    seen = {}
    for row in executions:
        key = row["id"]
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Missing execution ID")
        if key in seen and seen[key] != row:
            raise ValueError("Conflicting execution ID")
        seen[key] = row
    cash = budget
    for row in seen.values():
        if row.get("confirmed") is not True:
            continue
        amount = row["amount"]
        traded = date.fromisoformat(row["trade_date"])
        if type(amount) is not int or amount <= 0 or traded > day:
            raise ValueError("Invalid confirmed execution")
        if row["side"] == "buy":
            if traded == day:
                cash -= amount
        elif row["side"] == "sell":
            settled = date.fromisoformat(row["settlement_date"])
            if settled < traded:
                raise ValueError("Invalid settlement date")
            if settled == day and row.get("settled") is True:
                cash += amount
        else:
            raise ValueError("Invalid execution side")
    return {"available_cash": max(0, cash), "shortfall": max(0, -cash),
            "automatic_orders": False}


def plan_buy_batches(budget, price_limits):
    """Integer-share experimental limit plan; never submits an order.
    Each tranche reserves its own commission (0.1425%, minimum NT$20).
    Price limits must be supplied by a verified signal, not invented here.
    """
    from decimal import Decimal, ROUND_CEILING
    if type(budget) is not int or budget < 0:
        raise ValueError("Invalid tranche budget")
    if not isinstance(price_limits, (list, tuple)) or not 1 <= len(price_limits) <= 3:
        raise ValueError("Expected one to three price limits")
    prices = []
    for p in price_limits:
        if type(p) not in (int, float) or not math.isfinite(p) or p <= 0:
            raise ValueError("Invalid price limit")
        prices.append(Decimal(str(p)))
    def cost(q, p):
        if not q:
            return 0
        gross = q * p
        fee = max(20, int((gross * Decimal("0.001425")).to_integral_value(rounding=ROUND_CEILING)))
        return int(gross.to_integral_value(rounding=ROUND_CEILING)) + fee
    remaining = budget
    batches = []
    for i, p in enumerate(prices):
        cap = remaining // (len(prices) - i)
        lo, hi = 0, int(Decimal(cap) // p)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if cost(mid, p) <= cap:
                lo = mid
            else:
                hi = mid - 1
        reserved = cost(lo, p)
        remaining -= reserved
        if lo:
            batches.append({"shares": lo, "limit_price": float(p), "reserved_twd": reserved,
                            "trigger": "verified_tradable_quote_at_or_below_limit"})
    return {"batches": batches, "reserved_twd": budget - remaining,
            "unallocated_twd": remaining, "automatic_orders": False,
            "requires_user_confirmation": True}


def forecast_navigation(series, today, previous=()):
    """Bridge verified total-return inputs to experimental navigation.
    No synthetic data or generated text is accepted as market evidence.
    """
    from forward_model import forecast
    rows=[]
    diagnostics=[]
    for item in series:
        code=str(item.get("code",""))
        for horizon in (5,20,126,252):
            try:
                if not valid_code(code) or item.get("verified") is not True or item.get("point_in_time") is not True or item.get("total_return") is not True:
                    raise ValueError("unverified total-return history")
                sources=item["sources"]
                if not valid_sources(sources):
                    raise ValueError("missing source URLs")
                if not 0<=(date.fromisoformat(today)-date.fromisoformat(item["as_of"])).days<=4:
                    raise ValueError("stale or future history")
                result=forecast(item["prices"],horizon)
                diagnostics.append(dict(result,code=code,as_of=item["as_of"],sources=list(sources)))
                if result["status"]=="experimental":
                    rows.append(dict(result,code=code,verified=True,as_of=item["as_of"],sources=sources,cost=item["cost"]))
            except (KeyError,TypeError,ValueError,OverflowError) as exc:
                diagnostics.append({"code":code,"horizon":horizon,"status":"rejected","reason":str(exc)})
    return dict(navigate_portfolio(rows,today,previous),diagnostics=diagnostics,as_of=today,model_version="momentum-regression-v1",model_type="experimental_statistical",generative_ai=False)


def plan_daily_selected(plan, selected, budget, day, executions, price_signals,
                        holding_values, portfolio_value):
    """Combine confirmed cash, concentration caps and experimental buy limits.
    Signals must be independently verified, dated today and match the horizon.
    Reservations are suggestions only; they never debit the execution ledger.
    """
    ledger = available_daily_cash(budget, day, executions)
    allocation = allocate_selected(plan, selected, ledger["available_cash"],
                                   holding_values, portfolio_value)
    if not isinstance(price_signals, dict):
        raise ValueError("Invalid price signals")
    picks = {p["code"]: p for p in plan["picks"]}
    orders = []
    for row in allocation["allocations"]:
        code = row["code"]
        signal = price_signals.get(code)
        if (not isinstance(signal, dict) or signal.get("verified") is not True
                or signal.get("as_of") != day
                or signal.get("horizon") != picks[code].get("horizon")
                or not valid_sources(signal.get("sources"))):
            continue
        if not row["budget"]:
            continue
        try:
            batches = plan_buy_batches(row["budget"], signal["price_limits"])
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
        if batches["batches"]:
            orders.append(dict(code=code, **batches))
    reserved = sum(row["reserved_twd"] for row in orders)
    return dict(ledger, suggestions=orders, reserved_twd=reserved,
                unallocated_twd=ledger["available_cash"]-reserved,
                requires_user_confirmation=True,
                status="review" if orders else "observe")


if __name__=="__main__":
    base=dict(code="2330",verified=True,status="experimental",horizon=20,as_of="2026-12-04",sources=["https://www.twse.com.tw/fixture"],return_estimate=.12,lower=-.04,upper=.20,cost=.005)
    assert navigate([base],"2026-12-05",20)["status"]=="review"
    assert navigate([base,base],"2026-12-05",20)["status"]=="observe"
    assert navigate([base],"2026-12-10",20,["2330"])["removed"]==["2330"]
    assert navigate([dict(base,verified=False)],"2026-12-05",20)["picks"]==[]
    assert navigate([dict(base,lower=-.5)],"2026-12-05",20)["picks"]==[]
    assert len(navigate([dict(base,code=str(1000+i)) for i in range(8)],"2026-12-05",20)["picks"])==5
    joint=navigate_portfolio([dict(base,code=str(1000+i),horizon=h) for i in range(8) for h in (5,20,126,252)],"2026-12-05")
    assert len(joint["picks"])==5
    assert len({p["code"] for p in joint["picks"]})==5
    assert joint["cash_fraction"]<=.75+1e-9
    assert joint["scenario_risk_fraction"]<=.05+1e-9
    assert not joint["automatic_orders"]
    assert navigate_portfolio([],"2026-12-05")["status"]=="observe"
    assert forecast_navigation([],"2026-12-05")["status"]=="observe"
    rejected=forecast_navigation([{"code":"2330","verified":False}],"2026-12-05")
    assert len(rejected["diagnostics"])==4 and not rejected["picks"]
    fixture=dict(code="2330",verified=True,point_in_time=True,total_return=True,sources=["https://www.twse.com.tw/fixture"],as_of="2026-12-04",prices=[100.0]*100,cost=.005)
    assert not forecast_navigation([fixture],"2026-12-05")["picks"]
    assert all(d["status"]=="insufficient_out_of_sample_data" for d in forecast_navigation([fixture],"2026-12-05")["diagnostics"])
    report=forecast_navigation([fixture],"2026-12-05")
    assert report["as_of"]=="2026-12-05" and report["generative_ai"] is False
    assert all(d["sources"]==fixture["sources"] and "validation_count" in d for d in report["diagnostics"])
    assert not forecast_navigation([dict(fixture,as_of="2026-12-06")],"2026-12-05")["picks"]
    for bad in ([], "https://www.twse.com.tw", ["https://"], ["https://example.invalid"], ["https://twse.com.tw.evil.test"], ["https://twse.com.tw@evil.test"], ["https://twse.com.tw:444"], ["https://twse.com.tw/ bad"]):
        assert not navigate([dict(base,sources=bad)],"2026-12-05",20)["picks"]
        assert all(d["status"]=="rejected" for d in forecast_navigation([dict(fixture,sources=bad)],"2026-12-05")["diagnostics"])
    for bad_code in ("", "None", "2330 ", "2330/../../", "ABC", "2330\n"):
        assert not navigate([dict(base,code=bad_code)],"2026-12-05",20)["picks"]
        assert not forecast_navigation([dict(fixture,code=bad_code)],"2026-12-05")["picks"]
    assert valid_code("0050") and valid_code("006201") and valid_code("00679B")
    a = allocate_selected(joint, [joint["picks"][0]["code"]], 100000)
    assert len(a["allocations"]) == 1 and a["budget"] <= 15000
    assert a["remaining_cash"] + a["budget"] == 100000
    assert allocate_selected(joint, [], 100000)["remaining_cash"] == 100000
    assert allocate_selected(joint, [joint["picks"][0]["code"]], 0)["budget"] == 0
    for bad_plan in ({"picks": joint["picks"] * 2}, {"picks": [joint["picks"][0]] * 2}):
        try:
            allocate_selected(bad_plan, [], 100000)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid portfolio accepted")
    limited = {"picks": [dict(joint["picks"][0], max_cash_fraction=.02)]}
    code = limited["picks"][0]["code"]
    assert allocate_selected(limited, [code], 100000)["budget"] == 2000
    assert allocate_selected(limited, [code], 30000)["budget"] == 600
    for invalid in (None, {"2330": True}, [True], ["2330 "], [[]]):
        try:
            allocate_selected(limited, invalid, 100000)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid selection accepted")
    assert allocate_selected(limited, [code], 100000, {code: 149000}, 1000000)["budget"] == 1000
    assert allocate_selected(limited, [code], 100000, {code: 160000}, 1000000)["budget"] == 0
    assert allocate_selected(limited, [code], 100000, {}, 1000000)["budget"] == 2000
    buy = dict(id="b1", confirmed=True, side="buy", amount=3000, trade_date="2026-12-07")
    sale = dict(id="s1", confirmed=True, side="sell", amount=5000, trade_date="2026-12-07", settlement_date="2026-12-09", settled=True)
    assert available_daily_cash(10000, "2026-12-07", [buy, buy, sale])["available_cash"] == 7000
    assert available_daily_cash(0, "2026-12-09", [buy, sale])["available_cash"] == 5000
    assert available_daily_cash(0, "2026-12-09", [dict(sale, settled=False)])["available_cash"] == 0
    assert available_daily_cash(1000, "2026-12-07", [buy])["shortfall"] == 2000
    batches = plan_buy_batches(10000, [100, 95, 90])
    assert len(batches["batches"]) == 3
    assert batches["reserved_twd"] + batches["unallocated_twd"] == 10000
    assert all(b["reserved_twd"] >= b["shares"] * b["limit_price"] + 20 for b in batches["batches"])
    assert not plan_buy_batches(20, [100])["batches"]
    assert not plan_buy_batches(0, [100])["batches"]

    daily_plan = {"picks": [dict(limited["picks"][0], horizon=20)]}
    signal = dict(verified=True, as_of="2026-12-07", horizon=20,
                  sources=["https://www.twse.com.tw/fixture"], price_limits=[100])
    daily = plan_daily_selected(daily_plan, [code], 100000, "2026-12-07",
                                [buy, buy, sale], {code: signal}, {}, 1000000)
    assert daily["available_cash"] == 97000
    assert 0 < daily["reserved_twd"] <= 1940
    assert daily["unallocated_twd"] + daily["reserved_twd"] == 97000
    assert not daily["automatic_orders"]
    for bad_signal in (dict(signal, verified=False), dict(signal, as_of="2026-12-06"),
                       dict(signal, horizon=5), dict(signal, price_limits=[0])):
        assert plan_daily_selected(daily_plan, [code], 100000, "2026-12-07",
                                   [], {code: bad_signal}, {}, 1000000)["status"] == "observe"
    assert plan_daily_selected(daily_plan, [code], 1000, "2026-12-07",
                               [buy], {code: signal}, {}, 1000000)["reserved_twd"] == 0
    print("Navigation smoke tests passed")
