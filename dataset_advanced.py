"""Bounded statistics on immutable, already-filtered dataset rows.

Numeric forecast is a conditional trend projection, not a verified future
value. No user code, file access, hidden sampling or external service.
"""
import math
import statistics

from data_analysis import DataError


def iqr_outliers(rows, index, number, offset, limit):
    pairs = [(i, n) for i, row in enumerate(rows, 1)
             if (n := number(row[index])) is not None]
    values = [value for _, value in pairs]
    base = {"numeric_count": len(values), "excluded_count": len(rows)-len(values),
            "q1": None, "q3": None, "iqr": None, "lower_fence": None, "upper_fence": None,
            "outlier_count": 0, "outliers": [], "offset": offset, "next_offset": None}
    note = ("Tukey 1.5×IQR fences on all filtered finite values; row numbers are "
            "one-based positions in the filtered snapshot, not source file line numbers. "
            "Flagged values are candidates for investigation, not errors.")
    if len(values) < 4:
        return {**base, "status": "insufficient numeric observations",
                "note": note + " At least four values are needed."}
    q1, _, q3 = statistics.quantiles(values, n=4, method="inclusive")
    iqr = q3-q1
    lower, upper = q1-1.5*iqr, q3+1.5*iqr
    if not all(math.isfinite(n) for n in (q1,q3,iqr,lower,upper)):
        return {**base, "status": "fences unavailable", "note": note}
    flagged = [{"row_number": i, "value": n, "direction": "below" if n < lower else "above"}
               for i,n in pairs if n < lower or n > upper]
    page = flagged[offset:offset+limit]
    return {**base, "status": "calculated", "q1": q1, "q3": q3, "iqr": iqr,
            "lower_fence": lower, "upper_fence": upper, "outlier_count": len(flagged),
            "outliers": page, "next_offset": offset+len(page) if offset+len(page) < len(flagged) else None,
            "note": note}


def trend_forecast(rows, indices, number, horizon):
    if type(horizon) is not int or not 1 <= horizon <= 30:
        raise DataError("Choose a forecast horizon from 1 to 30 steps.")
    pairs = sorted((x,y) for row in rows if (x := number(row[indices[0]])) is not None
                   and (y := number(row[indices[1]])) is not None)
    result = {"paired_rows": len(pairs), "excluded_rows": len(rows)-len(pairs),
              "horizon": horizon, "step": None, "forecast": [], "r_squared": None,
              "fit_status": "insufficient paired observations",
              "note": ("Ordinary least-squares trend projected at the observed regular numeric x cadence. "
                       "All filtered complete pairs are used. No seasonality, confidence intervals or causal "
                       "claims; future values are conditional projections, not facts.")}
    if len(pairs) < 3:
        return result
    xs, ys = zip(*pairs)
    gaps = [b-a for a,b in zip(xs,xs[1:])]
    if min(gaps) <= 0:
        result["fit_status"] = "duplicate or non-increasing x"
        return result
    step = statistics.median(gaps)
    # Do not silently interpolate missing periods or infer irregular cadence.
    if not math.isfinite(step) or any(not math.isclose(gap, step, rel_tol=1e-6, abs_tol=0.0) for gap in gaps):
        result["fit_status"] = "irregular x spacing"
        return result
    result["step"] = step
    try:
        sx,sy = max(map(abs,xs)) or 1.0,max(map(abs,ys)) or 1.0
        nx,ny = [x/sx for x in xs],[y/sy for y in ys]
        fit = statistics.linear_regression(nx,ny)
        forecasts = []
        previous = xs[-1]
        for i in range(1,horizon+1):
            x = xs[-1]+i*step
            predicted = (fit.intercept+fit.slope*(x/sx))*sy
            if not math.isfinite(x) or not math.isfinite(predicted) or x <= previous:
                raise ArithmeticError()
            forecasts.append({"step":i,"x":x,"projected_y":predicted})
            previous = x
        r2 = None
        if min(ys) != max(ys):
            try:
                r2 = min(1.0,max(0.0,statistics.correlation(nx,ny)**2))
            except (statistics.StatisticsError, ArithmeticError):
                pass
        result.update(forecast=forecasts, r_squared=r2, fit_status="conditional linear projection")
    except (statistics.StatisticsError, ArithmeticError, ValueError):
        result["fit_status"] = "fit or horizon not representable"
    return result
