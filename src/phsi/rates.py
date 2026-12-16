"""Population health rates: crude and directly age-standardized, with confidence intervals,
and small-cell suppression for anything leaving the analytic environment.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import chi2

from . import config as C


def crude_ci(cases: float, pop: float, alpha: float = 0.05, per: float = 1e5):
    """Exact (Garwood) Poisson confidence interval for a crude rate."""
    lo = chi2.ppf(alpha / 2, 2 * cases) / 2 if cases > 0 else 0.0
    hi = chi2.ppf(1 - alpha / 2, 2 * (cases + 1)) / 2
    return per * cases / pop, per * lo / pop, per * hi / pop


def dsr_ci(cases: np.ndarray, pop: np.ndarray, std_weights: np.ndarray, alpha: float = 0.05, per: float = 1e5):
    """Directly standardized rate with Fay-Feuer (1997) gamma confidence interval."""
    w = np.asarray(std_weights, float) / np.sum(std_weights)
    d, n = np.asarray(cases, float), np.asarray(pop, float)
    y = np.sum(w * d / n)
    v = np.sum(w ** 2 * d / n ** 2)
    wm = np.max(w / n)
    if y == 0:
        lo = 0.0
    else:
        lo = v / (2 * y) * chi2.ppf(alpha / 2, 2 * y ** 2 / v)
    hi = (v + wm ** 2) / (2 * (y + wm)) * chi2.ppf(1 - alpha / 2, 2 * (y + wm) ** 2 / (v + wm ** 2))
    return per * y, per * lo, per * hi


def annual_rates(age_table: pd.DataFrame, by=("year", "zone", "disease")) -> pd.DataFrame:
    """age_table: mart_case_annual_age (year, zone, disease, age_group, cases, population)."""
    std = pd.Series(C.AGE_SHARE, index=C.AGE_GROUPS)  # Alberta-shaped standard population
    rows = []
    for key, g in age_table.groupby(list(by)):
        g = g.set_index("age_group").reindex(C.AGE_GROUPS)
        cases, pop = g.cases.sum(), g.population.sum()
        cr, crl, cru = crude_ci(cases, pop)
        asr, asl, asu = dsr_ci(g.cases.values, g.population.values, std.values)
        rows.append(dict(zip(by, key)) | {
            "cases": int(cases), "population": int(pop),
            "crude_rate": cr, "crude_lcl": crl, "crude_ucl": cru,
            "asr": asr, "asr_lcl": asl, "asr_ucl": asu,
        })
    return pd.DataFrame(rows)


def suppress(df: pd.DataFrame, count_col: str = "cases", dependent=(), threshold: int = C.SUPPRESS_BELOW) -> pd.DataFrame:
    """Primary suppression of small cells (1..threshold-1) and every value derived from them."""
    out = df.copy()
    small = out[count_col].between(1, threshold - 1)
    out["suppressed"] = small
    out[count_col] = out[count_col].astype("object").where(~small, f"<{threshold}")
    for col in dependent:
        out[col] = out[col].astype("object").where(~small, None)
    return out
