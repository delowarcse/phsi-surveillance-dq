"""Prospective space-time permutation scan statistic (Kulldorff et al., 2005).

Looks for an area-and-time "cylinder" (a circle of neighbouring areas over the
most recent 1..max_days days) with more cases than expected. Only case data
are needed - no population denominator - because the expected count comes from
the case distribution itself:

    mu(zone, window) = C(zone, whole study) * C(all areas, window) / C(total)

Significance comes from Monte Carlo: the case dates are randomly permuted
among the cases (keeping each area's total and each day's total fixed), and the
observed maximum log-likelihood ratio is ranked among the permuted maxima.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _haversine_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * np.arcsin(np.sqrt(a))


def build_zones(geo: pd.DataFrame, max_neighbours: int = 8, max_radius_km: float = 100.0):
    """Circular zones: each area plus its k nearest neighbours (k = 0..max), within a radius."""
    lat, lon = geo.centroid_lat.values, geo.centroid_lon.values
    dist = _haversine_km(lat[:, None], lon[:, None], lat[None, :], lon[None, :])
    zones, centres, radii, seen = [], [], [], set()
    for i in range(len(geo)):
        order = np.argsort(dist[i])
        for k in range(1, max_neighbours + 2):
            members = order[:k]
            if dist[i, members[-1]] > max_radius_km:
                break
            key = tuple(sorted(members))
            if key in seen:
                continue
            seen.add(key)
            m = np.zeros(len(geo), dtype=bool)
            m[members] = True
            zones.append(m)
            centres.append(i)
            radii.append(float(dist[i, members[-1]]))
    return np.array(zones), np.array(centres), np.array(radii)


def _llr(c: np.ndarray, mu: np.ndarray, total: float) -> np.ndarray:
    """Poisson generalized log-likelihood ratio, only for excess (c > mu)."""
    with np.errstate(divide="ignore", invalid="ignore"):
        inside = np.where(c > 0, c * np.log(c / mu), 0.0)
        outside = np.where(total - c > 0, (total - c) * np.log((total - c) / (total - mu)), 0.0)
        llr = inside + outside
    return np.where(c > mu, llr, 0.0)


def _window_stats(area_idx, day_idx, n_areas, n_days, zones, max_days):
    """Cases per zone over the study, per window (last L days), and per zone x window."""
    mat = np.zeros((n_areas, n_days))
    np.add.at(mat, (area_idx, day_idx), 1)
    rev_cum = np.cumsum(mat[:, ::-1], axis=1)[:, :max_days]     # area x L (cases in last L days)
    zone_win = zones.astype(float) @ rev_cum                      # zone x L
    zone_tot = zones.astype(float) @ mat.sum(axis=1)              # zone
    win_tot = rev_cum.sum(axis=0)                                 # L
    return zone_win, zone_tot, win_tot


def space_time_permutation_scan(cases: pd.DataFrame, geo: pd.DataFrame, end_date, study_days: int = 365,
                                max_days: int = 30, max_neighbours: int = 8, max_radius_km: float = 100.0,
                                replications: int = 999, seed: int = 1) -> dict:
    """cases: one row per case with columns area_code, date. Returns the most likely cluster."""
    end = pd.Timestamp(end_date)
    start = end - pd.Timedelta(days=study_days - 1)
    df = cases[(cases.date >= start) & (cases.date <= end)]
    geo = geo.reset_index(drop=True)
    pos = {a: i for i, a in enumerate(geo.area_code)}
    df = df[df.area_code.isin(pos)]
    total = len(df)
    if total < 5:
        return {"n_cases": total, "p_value": 1.0, "llr": 0.0}
    area_idx = df.area_code.map(pos).values
    day_idx = (df.date - start).dt.days.values
    zones, centres, radii = build_zones(geo, max_neighbours, max_radius_km)
    n_areas = len(geo)

    zw, zt, wt = _window_stats(area_idx, day_idx, n_areas, study_days, zones, max_days)
    mu = zt[:, None] * wt[None, :] / total
    llr = _llr(zw, mu, total)
    zi, li = np.unravel_index(np.argmax(llr), llr.shape)
    best = float(llr[zi, li])

    rng = np.random.default_rng(seed)
    exceed = 0
    for _ in range(replications):
        perm = rng.permutation(day_idx)
        pzw, pzt, pwt = _window_stats(area_idx, perm, n_areas, study_days, zones, max_days)
        if _llr(pzw, pzt[:, None] * pwt[None, :] / total, total).max() >= best:
            exceed += 1
    p = (exceed + 1) / (replications + 1)
    observed, expected = float(zw[zi, li]), float(mu[zi, li])
    return {
        "n_cases": total,
        "areas": list(geo.area_code[zones[zi]]),
        "centre": geo.area_code[centres[zi]],
        "radius_km": round(radii[zi], 1),
        "start": (end - pd.Timedelta(days=int(li))).date().isoformat(),
        "end": end.date().isoformat(),
        "days": int(li) + 1,
        "observed": observed,
        "expected": round(expected, 2),
        "obs_exp_ratio": round(observed / expected, 2) if expected else None,
        "llr": round(best, 3),
        "p_value": p,
        # recurrence interval for a prospective daily analysis: how often a cluster this strong
        # would arise by chance alone if the analysis is repeated every day
        "recurrence_interval_days": round(1 / p, 0),
        "replications": replications,
    }
