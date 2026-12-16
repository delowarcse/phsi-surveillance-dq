"""Temporal aberration detection for daily and monthly surveillance counts.

* EARS C1 / C2 / C3 - CDC Early Aberration Reporting System (Hutwagner et al., 2003).
  Short moving baselines; designed for syndromic data with little history.
* CUSUM - one-sided standardized cumulative sum; sensitive to small sustained shifts.
* Historical limits - CDC method for monthly notifiable disease counts (Stroup et al., 1989):
  compares the current period with the same period in previous years.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def ears(counts: pd.Series, baseline: int = 7, lag: int = 2, threshold: float = 3.0,
         poisson_floor: bool = True) -> pd.DataFrame:
    """Return C1, C2 and C3 statistics for a daily series indexed by date.

    C1: baseline is days t-7..t-1.  C2: baseline is t-9..t-3 (2-day guard band).
    C3: sum over t, t-1, t-2 of max(0, C2 - 1); alarm when C3 > 2.

    poisson_floor: a 7-day sample SD often underestimates the noise of small counts,
    which is the main source of EARS false alarms. Flooring sigma at sqrt(mean)
    (the Poisson SD) sharply reduces the historical alarm rate; alerts.calibrate_ears
    measures it on the data for both settings.
    """
    x = counts.astype(float)
    out = pd.DataFrame({"observed": x})
    for name, g in (("c1", 0), ("c2", lag)):
        base = x.shift(1 + g).rolling(baseline, min_periods=baseline)
        mu, sd = base.mean(), base.std(ddof=1)
        floor = np.sqrt(mu.clip(lower=1.0)) if poisson_floor else 0.5
        sd = np.maximum(sd, floor)
        out[f"{name}_expected"] = mu
        out[f"{name}_stat"] = (x - mu) / sd
        out[f"{name}_alarm"] = out[f"{name}_stat"] > threshold
    excess = (out["c2_stat"] - 1).clip(lower=0)
    out["c3_stat"] = excess + excess.shift(1) + excess.shift(2)
    out["c3_alarm"] = out["c3_stat"] > 2.0
    return out


def seasonal_baseline(counts: pd.Series, years: int = 3, half_window: int = 7) -> tuple[pd.Series, pd.Series]:
    """Expected count for each day = mean of the same +/- half_window days in previous years.

    Unlike a trailing baseline, this already 'knows' that respiratory visits climb
    every November, so a normal seasonal rise does not look like an aberration.
    """
    x = counts.astype(float).asfreq("D")
    smooth = x.rolling(2 * half_window + 1, center=True, min_periods=half_window + 1)
    m, v = smooth.mean(), smooth.var(ddof=1)
    lag_means = [m.shift(364 * k) for k in range(1, years + 1)]    # 364 keeps the day of week aligned
    lag_vars = [v.shift(364 * k) for k in range(1, years + 1)]
    mu = pd.concat(lag_means, axis=1).mean(axis=1, skipna=False)
    sd = np.sqrt(pd.concat(lag_vars, axis=1).mean(axis=1, skipna=False))
    return mu.reindex(counts.index), sd.reindex(counts.index)


def cusum(counts: pd.Series, baseline: int = 28, guard: int = 7, k: float = 0.5,
          h: float = 4.0, seasonal: bool = False) -> pd.DataFrame:
    """One-sided standardized CUSUM; the sum resets after an alarm.

    seasonal=False: trailing baseline of `baseline` days ending `guard` days ago.
    seasonal=True : same-season baseline from previous years (see seasonal_baseline).
    Sigma is floored at the Poisson SD, as in `ears`.
    """
    x = counts.astype(float)
    if seasonal:
        mu, sd = seasonal_baseline(x)
    else:
        base = x.shift(guard + 1).rolling(baseline, min_periods=baseline)
        mu, sd = base.mean(), base.std(ddof=1)
    sd = np.maximum(sd, np.sqrt(mu.clip(lower=1.0)))
    z = ((x - mu) / sd).fillna(0.0).values
    s = np.zeros(len(x))
    alarm = np.zeros(len(x), dtype=bool)
    prev = 0.0
    for i, zi in enumerate(z):
        prev = max(0.0, prev + zi - k)
        s[i] = prev
        if prev > h:
            alarm[i] = True
            prev = 0.0
    return pd.DataFrame({"observed": x, "expected": mu, "cusum": s, "alarm": alarm}, index=counts.index)


def historical_limits(monthly: pd.Series, years: int = 4, z: float = 2.0) -> dict:
    """Compare the last month in `monthly` (PeriodIndex, freq M) with historical baselines.

    Baseline = months (m-1, m, m+1) in each of the previous `years` years.
    Flags when current / baseline mean exceeds 1 + z * sd / mean.
    """
    cur = monthly.index[-1]
    vals = []
    for y in range(1, years + 1):
        for d in (-1, 0, 1):
            p = cur - 12 * y + d
            if p in monthly.index:
                vals.append(float(monthly[p]))
    vals = np.array(vals)
    mean, sd = vals.mean(), vals.std(ddof=1)
    observed = float(monthly.iloc[-1])
    ratio = observed / mean if mean > 0 else np.inf
    upper = 1 + z * sd / mean if mean > 0 else np.inf
    return {"period": str(cur), "observed": observed, "baseline_mean": mean, "baseline_sd": sd,
            "n_baseline": len(vals), "ratio": ratio, "upper_limit": upper, "alarm": bool(ratio > upper)}
