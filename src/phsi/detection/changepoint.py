"""Changepoint detection with PELT (Killick, Fearnhead & Eckley, 2012).

PELT finds the segmentation that minimises  sum(segment cost) + penalty * (#changepoints)
exactly, in roughly linear time thanks to pruning. Two segment costs:

* "poisson": twice the negative maximised Poisson log-likelihood (count data).
* "normal" : mean shift in Gaussian data with known/estimated variance
             (use on transformed series, e.g. log rate ratios).
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _poisson_cost(cs: np.ndarray):
    def cost(s: int, t: int) -> float:  # segment x[s:t]
        total, n = cs[t] - cs[s], t - s
        return 0.0 if total <= 0 else 2.0 * (total - total * np.log(total / n))
    return cost


def _poisson_offset_cost(cs: np.ndarray, ce: np.ndarray):
    """Poisson with known expected counts e_t: segment mean is theta * e_t (theta = rate ratio)."""
    def cost(s: int, t: int) -> float:
        total, exp = cs[t] - cs[s], ce[t] - ce[s]
        return 0.0 if total <= 0 else 2.0 * (total - total * np.log(total / exp))
    return cost


def seasonal_expected(x, period: float = 52.18, harmonics: int = 1, iters: int = 25) -> np.ndarray:
    """Fit log(mu_t) = a + b*t + sum_k [c_k sin + d_k cos] by Poisson IRLS; return fitted mu.

    Used as an offset so that PELT reports departures from the usual seasonal
    pattern instead of the seasonal pattern itself.
    """
    x = np.asarray(x, dtype=float)
    t = np.arange(len(x))
    cols = [np.ones_like(t, dtype=float), t / len(x)]
    for k in range(1, harmonics + 1):
        cols += [np.sin(2 * np.pi * k * t / period), np.cos(2 * np.pi * k * t / period)]
    X = np.column_stack(cols)
    beta = np.zeros(X.shape[1])
    beta[0] = np.log(max(x.mean(), 1e-6))
    for _ in range(iters):
        mu = np.exp(X @ beta)
        z = X @ beta + (x - mu) / mu
        W = mu
        beta_new = np.linalg.solve(X.T @ (W[:, None] * X), X.T @ (W * z))
        if np.max(np.abs(beta_new - beta)) < 1e-8:
            beta = beta_new
            break
        beta = beta_new
    return np.exp(X @ beta)


def _normal_cost(cs: np.ndarray, cs2: np.ndarray, sigma2: float):
    def cost(s: int, t: int) -> float:
        n = t - s
        total, sq = cs[t] - cs[s], cs2[t] - cs2[s]
        return (sq - total * total / n) / sigma2
    return cost


def robust_sigma(x: np.ndarray) -> float:
    """Noise SD from the MAD of first differences (insensitive to the level shifts we look for)."""
    d = np.diff(x)
    return float(1.4826 * np.median(np.abs(d - np.median(d))) / np.sqrt(2)) or float(np.std(x)) or 1.0


def pelt(x, cost: str = "poisson", penalty: float | None = None, penalty_mult: float = 2.0,
         min_size: int = 2, sigma: float | None = None, expected=None) -> list[int]:
    """Return changepoint indices (start index of each new segment).

    cost="poisson" with `expected` given detects changes in the observed/expected ratio.
    """
    x = np.asarray(x, dtype=float)
    n = len(x)
    cs = np.concatenate([[0.0], np.cumsum(x)])
    if cost == "poisson" and expected is not None:
        seg_cost = _poisson_offset_cost(cs, np.concatenate([[0.0], np.cumsum(np.asarray(expected, float))]))
    elif cost == "poisson":
        seg_cost = _poisson_cost(cs)
    elif cost == "normal":
        sigma = sigma or robust_sigma(x)
        cs2 = np.concatenate([[0.0], np.cumsum(x * x)])
        seg_cost = _normal_cost(cs, cs2, sigma ** 2)
    else:
        raise ValueError(cost)
    beta = penalty if penalty is not None else penalty_mult * np.log(n)

    F = np.full(n + 1, np.inf)   # F[t] = optimal penalised cost of x[:t]
    F[0] = -beta
    last = np.zeros(n + 1, dtype=int)
    candidates = [0]
    for t in range(1, n + 1):
        valid = [s for s in candidates if t - s >= min_size]
        if valid:
            vals = [F[s] + seg_cost(s, t) + beta for s in valid]
            j = int(np.argmin(vals))
            F[t], last[t] = vals[j], valid[j]
        # prune: a start point that is already worse than F[t] can never be optimal later
        candidates = [s for s in candidates if t - s < min_size or F[s] + seg_cost(s, t) <= F[t]]
        if np.isfinite(F[t]):
            candidates.append(t)
    cps, t = [], n
    while t > 0:
        s = last[t]
        if s > 0:
            cps.append(s)
        t = s
    return sorted(cps)


def segment_summary(series: pd.Series, cps: list[int], expected=None, log_scale: bool = False) -> pd.DataFrame:
    """Describe each segment: dates, length, level, and ratio to the previous segment.

    level = mean (or observed/expected when `expected` is given, or exp(mean) when the
    series is a log ratio), so ratio_to_previous is always a multiplicative effect size.
    """
    bounds = [0] + list(cps) + [len(series)]
    rows = []
    for i in range(len(bounds) - 1):
        seg = series.iloc[bounds[i]:bounds[i + 1]]
        if expected is not None:
            level = float(seg.sum() / np.sum(expected[bounds[i]:bounds[i + 1]]))
        elif log_scale:
            level = float(np.exp(seg.mean()))
        else:
            level = float(seg.mean())
        rows.append({"segment": i + 1, "start": seg.index[0], "end": seg.index[-1],
                     "periods": len(seg), "level": level, "observed_total": float(seg.sum())})
    df = pd.DataFrame(rows)
    df["ratio_to_previous"] = df["level"] / df["level"].shift(1)
    return df
