"""Central configuration: paths, study period, reference data and method parameters.

All data in this project is synthetic. Zone names follow Alberta's five public
health zones; the local areas, populations and case counts are simulated.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_RAW = ROOT / "data" / "raw"
WAREHOUSE = ROOT / "data" / "warehouse" / "phsi.db"
SQL_LOCAL = ROOT / "sql" / "local"
FIGURES = ROOT / "outputs" / "figures"
REPORTS = ROOT / "outputs" / "reports"
TABLEAU = ROOT / "exports" / "tableau"

START_DATE = "2022-01-01"
END_DATE = "2026-11-30"  # the "as of" date of the surveillance run
SEED = 20261130

# Key used to pseudonymize Personal Health Numbers at ingestion (HMAC-SHA256).
# In production this comes from a secrets manager, never from source code.
PSEUDO_KEY = os.environ.get("PHSI_PSEUDO_KEY", "dev-only-not-a-secret")

# Counts from 1 to SUPPRESS_BELOW - 1 are suppressed in anything published.
SUPPRESS_BELOW = 5

ZONES = {
    # zone: (approx. 2022 population, list of (lat, lon) anchor points for its local areas)
    "Calgary": (1_750_000, [(51.05, -114.07)] * 8),
    "Edmonton": (1_450_000, [(53.55, -113.49)] * 8),
    "Central": (490_000, [(52.27, -113.81), (53.02, -112.83), (51.46, -112.71), (52.97, -113.37), (52.30, -114.10)]),
    "North": (480_000, [(55.17, -118.80), (56.73, -111.38), (56.23, -117.29), (54.27, -110.74), (54.14, -115.68)]),
    "South": (310_000, [(49.69, -112.84), (50.04, -110.68), (49.73, -112.00), (50.25, -111.50), (49.50, -113.30)]),
}
ZONE_CODES = {"Calgary": "CAL", "Edmonton": "EDM", "Central": "CEN", "North": "NOR", "South": "SOU"}

AGE_GROUPS = ["00-04", "05-14", "15-24", "25-44", "45-64", "65+"]
AGE_SHARE = [0.06, 0.13, 0.12, 0.30, 0.25, 0.14]
AGE_BOUNDS = {"00-04": (0, 4), "05-14": (5, 14), "15-24": (15, 24), "25-44": (25, 44), "45-64": (45, 64), "65+": (65, 100)}
ANNUAL_GROWTH = 0.025


@dataclass(frozen=True)
class Disease:
    name: str
    rate_per_100k: float           # baseline annual incidence
    age_rr: tuple                   # relative risk by AGE_GROUPS
    season_amp: float               # 0 = flat, 0.5 = +/-50 %
    peak_month: int                 # month of seasonal peak


DISEASES = [
    Disease("Campylobacteriosis", 25.0, (1.6, 0.9, 1.2, 1.0, 0.9, 1.0), 0.45, 7),
    Disease("Salmonellosis", 15.0, (2.0, 1.0, 1.0, 0.9, 0.9, 1.0), 0.40, 8),
    Disease("Pertussis", 5.0, (4.0, 2.5, 1.0, 0.5, 0.4, 0.3), 0.15, 9),
    Disease("Invasive Group A Streptococcal Disease", 10.0, (1.2, 0.8, 0.5, 0.9, 1.2, 1.9), 0.35, 2),
    Disease("Shiga toxin-producing E. coli", 4.0, (2.5, 1.4, 0.9, 0.8, 0.8, 1.0), 0.50, 8),
]
DISEASE_NAMES = [d.name for d in DISEASES]

SYNDROMES = {
    # syndrome: (baseline share of ED visits, seasonal amplitude, peak month)
    "ILI": (0.035, 0.70, 1),
    "GI": (0.030, 0.30, 2),
    "RESP": (0.100, 0.35, 1),
}
ED_VISITS_PER_PERSON_DAY = 0.0012


@dataclass
class DetectionParams:
    ears_baseline: int = 7
    ears_lag: int = 2
    ears_threshold: float = 3.0
    ears_min_count: int = 3          # ignore alerts on tiny counts
    alert_lookback_days: int = 7     # only alert on the most recent week
    cusum_k: float = 0.5
    cusum_h: float = 4.0
    scan_study_days: int = 365
    scan_max_days: int = 30
    scan_max_neighbours: int = 8
    scan_max_radius_km: float = 100.0
    scan_replications: int = 999
    scan_alpha: float = 0.05
    pelt_penalty_mult: float = 2.0   # penalty = mult * log(n)
    hlm_years: int = 4               # historical limits: years of baseline


@dataclass
class Settings:
    detection: DetectionParams = field(default_factory=DetectionParams)


SETTINGS = Settings()
