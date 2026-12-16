"""Unit tests: each detector finds what it should and stays quiet otherwise."""
import numpy as np
import pandas as pd

from phsi.detection import cusum, ears, historical_limits, pelt, space_time_permutation_scan
from phsi.detection.changepoint import seasonal_expected

RNG = np.random.default_rng(7)
DAYS = pd.date_range("2025-01-01", periods=200, freq="D")


def test_ears_flags_spike_not_noise():
    x = pd.Series(RNG.poisson(10, len(DAYS)), index=DAYS)
    quiet = ears(x)
    assert quiet.c2_stat.iloc[20:].gt(3).mean() < 0.02
    x.iloc[-1] = 40
    assert ears(x).c2_alarm.iloc[-1]


def test_cusum_detects_sustained_small_shift():
    x = pd.Series(RNG.poisson(20, len(DAYS)), index=DAYS).astype(float)
    x.iloc[150:] += 8          # +40 %: small per day, obvious cumulatively
    r = cusum(x)
    assert r.alarm.iloc[150:170].any()
    # in-control average run length for k=0.5, h=4 is ~168 days, so allow at most 2 alarms in 100 quiet days
    assert r.alarm.iloc[40:140].sum() <= 2


def test_pelt_poisson_recovers_level_shifts():
    x = np.concatenate([RNG.poisson(5, 100), RNG.poisson(25, 60), RNG.poisson(5, 90)])
    cps = pelt(x, "poisson", penalty_mult=4)
    assert len(cps) == 2
    assert abs(cps[0] - 100) <= 3 and abs(cps[1] - 160) <= 3


def test_pelt_seasonal_offset_ignores_pure_seasonality():
    t = np.arange(260)
    mu = 20 * (1 + 0.5 * np.cos(2 * np.pi * t / 52.18))
    x = RNG.poisson(mu)
    assert pelt(x, "poisson", penalty_mult=4, min_size=4, expected=seasonal_expected(x)) == []
    assert len(pelt(x, "poisson", penalty_mult=4, min_size=4)) > 0   # without the offset: seasonal false positives


def test_pelt_normal_mean_shift():
    x = np.concatenate([RNG.normal(0, 0.1, 120), RNG.normal(0.47, 0.1, 80)])
    assert pelt(x, "normal") == [120]


def test_historical_limits():
    idx = pd.period_range("2021-01", "2025-11", freq="M")
    m = pd.Series(RNG.poisson(30, len(idx)), index=idx)
    assert not historical_limits(m)["alarm"]
    m.iloc[-1] = 90
    assert historical_limits(m)["alarm"]


def _geo():
    lat, lon = np.meshgrid(np.linspace(50, 51, 5), np.linspace(-114, -113, 5))
    return pd.DataFrame({"area_code": [f"A{i:02d}" for i in range(25)],
                         "centroid_lat": lat.ravel(), "centroid_lon": lon.ravel()})


def _background(n=600):
    end = pd.Timestamp("2025-12-31")
    return pd.DataFrame({"area_code": RNG.choice([f"A{i:02d}" for i in range(25)], n),
                         "date": end - pd.to_timedelta(RNG.integers(0, 365, n), unit="D")})


def test_scan_finds_planted_cluster():
    cl = pd.DataFrame({"area_code": ["A12"] * 12 + ["A13"] * 6,
                       "date": pd.Timestamp("2025-12-31") - pd.to_timedelta(RNG.integers(0, 10, 18), unit="D")})
    r = space_time_permutation_scan(pd.concat([_background(), cl]), _geo(), "2025-12-31",
                                    max_radius_km=40, replications=199)
    assert r["p_value"] <= 0.01
    assert "A12" in r["areas"]


def test_scan_quiet_without_cluster():
    r = space_time_permutation_scan(_background(), _geo(), "2025-12-31", max_radius_km=40, replications=199)
    assert r["p_value"] > 0.05
