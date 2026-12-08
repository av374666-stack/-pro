"""Experimental statistical forecast, not a validated trading signal.
Input: chronologically ordered, point-in-time adjusted total-return prices.
No external dependencies. Forecasts are withheld on insufficient evidence.
"""
import math
import statistics

def forecast(prices, horizon, lookback=20, min_train=40):
    # Long-horizon labels overlap in training only; evaluation windows never overlap.
    stride = horizon if horizon < 126 else 5
    min_eval = 20 if horizon < 126 else 5
    minimum = lookback + (min_train-1)*stride + (min_eval+1)*horizon + 1
    if horizon not in (5, 20, 126, 252) or lookback < 2 or min_train < 20:
        raise ValueError("Unsupported horizon or training window")
    if any(isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or p <= 0 for p in prices):
        raise ValueError("Invalid price series")
    if len(prices) <= lookback:
        return {"status":"insufficient_out_of_sample_data","horizon":horizon,"validation_count":0}
    logs = [math.log(p) for p in prices]
    def feature(t):
        return logs[t] - logs[t-lookback]
    def fit(rows, x):
        xs, ys = zip(*rows)
        mx, my = statistics.mean(xs), statistics.mean(ys)
        var = sum((v-mx)**2 for v in xs)
        slope = sum((a-mx)*(b-my) for a,b in rows)/(var+0.01)
        return my+slope*(x-mx), my
    # Nonoverlapping target windows; training labels mature before prediction.
    samples = [(t, feature(t), logs[t+horizon]-logs[t])
               for t in range(lookback, len(logs)-horizon, stride)]
    errors, baseline_errors, zero_errors, direction_hits = [], [], [], []
    last_eval = -horizon
    for i in range(min_train, len(samples)):
        t,x,y = samples[i]
        if t < last_eval + horizon:
            continue
        train = [(a,b) for j,a,b in samples[:i] if j+horizon <= t]
        if len(train)<min_train:
            continue
        last_eval = t
        pred, base = fit(train,x)
        errors.append(y-pred)
        baseline_errors.append(y-base)
        zero_errors.append(abs(y))
        direction_hits.append(int((pred>0 and y>0) or (pred<0 and y<0)))
    if len(errors)<min_eval:
        return {"status":"insufficient_out_of_sample_data","horizon":horizon,"validation_count":len(errors),"required_validation_count":min_eval,"available_training_windows":len(samples),"minimum_price_observations":minimum}
    mae = statistics.mean(map(abs,errors))
    baseline_mae = statistics.mean(map(abs,baseline_errors))
    zero_mae = statistics.mean(zero_errors)
    direction_accuracy = statistics.mean(direction_hits)
    if mae >= min(baseline_mae, zero_mae):
        return {"status":"baseline_not_beaten","horizon":horizon,"validation_count":len(errors),"mae":mae,"baseline_mae":baseline_mae,"zero_return_baseline_mae":zero_mae,"direction_accuracy":direction_accuracy}
    if horizon >= 126:
        return {"status":"long_horizon_research_only","horizon":horizon,"validation_count":len(errors),"mae":mae,"baseline_mae":baseline_mae,"zero_return_baseline_mae":zero_mae,"direction_accuracy":direction_accuracy,"training_stride":stride,"reason":"overlapping training labels and limited independent evaluation; not eligible for investment picks"}
    pred,_ = fit([(x,y) for _,x,y in samples],feature(len(logs)-1))
    # Measure interval coverage using only residuals available before each forecast.
    covered = []
    for i in range(20, len(errors)):
        prior = sorted(errors[:i])
        low = prior[int(.1*(len(prior)-1))]
        high = prior[math.ceil(.9*(len(prior)-1))]
        covered.append(low <= errors[i] <= high)
    coverage = statistics.mean(covered) if covered else None
    residuals=sorted(errors)
    lo=residuals[int(.1*(len(residuals)-1))]
    hi=residuals[math.ceil(.9*(len(residuals)-1))]
    return {"status":"experimental","horizon":horizon,"validation_count":len(errors),
            "return_estimate":math.expm1(pred),"lower":math.expm1(pred+lo),
            "upper":math.expm1(pred+hi),"mae":mae,"baseline_mae":baseline_mae,
            "interval_validation_count":len(covered),"interval_empirical_coverage":coverage,
            "method":"regularized momentum regression; empirical residual interval, not guaranteed coverage"}

if __name__ == "__main__":
    assert forecast([],20)["validation_count"]==0
    assert forecast([100.0]*100,20)["status"]=="insufficient_out_of_sample_data"
    assert forecast([100.0]*2000,5)["status"]=="baseline_not_beaten"
    try:
        forecast([100,0],5)
    except ValueError:
        pass
    else:
        raise AssertionError("invalid price accepted")
    diagnostic = forecast([100.0]*100,252)
    assert diagnostic["minimum_price_observations"] == 1728
    assert diagnostic["required_validation_count"] == 5
    flat = forecast([100.0]*2000,5)
    assert flat["zero_return_baseline_mae"] == 0 and flat["status"] == "baseline_not_beaten"
    print("Forward model smoke tests passed")
