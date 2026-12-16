"""Tableau-ready extracts (tidy, aggregated, no direct or indirect identifiers).

Two tiers, reflecting how surveillance data are typically governed:
* exports/tableau/  - internal analytic tier: aggregated counts, no line-level data,
                      no PHN or pseudonym. For dashboards behind access control.
* exports/public/   - publication tier: zone x year rates with small cells suppressed.
"""
from __future__ import annotations

import pandas as pd

from . import config as C
from .rates import suppress
from .warehouse import query


def export_all(dq_results, scorecard, monthly, profile, det: dict, rates: pd.DataFrame) -> list[str]:
    t = C.TABLEAU
    pub = C.ROOT / "exports" / "public"
    t.mkdir(parents=True, exist_ok=True)
    pub.mkdir(parents=True, exist_ok=True)
    files = {
        t / "dim_geography.csv": query("SELECT * FROM stg_geography"),
        t / "fact_case_weekly_area.csv": query("""
            SELECT date(report_date, 'weekday 0') AS week_ending, area_code, zone, disease, SUM(case_count) AS cases
            FROM mart_case_daily GROUP BY 1, 2, 3, 4"""),
        t / "fact_syndromic_daily_zone.csv": query("""
            SELECT visit_date, zone, syndrome, SUM(visit_count) AS visits, SUM(total_ed_visits) AS total_ed_visits,
                   ROUND(1.0 * SUM(visit_count) / SUM(total_ed_visits), 5) AS share
            FROM mart_syndromic_daily GROUP BY 1, 2, 3"""),
        t / "fact_ears_recent_area.csv": det["ears_recent"],
        t / "fact_rates_annual_zone.csv": rates,
        t / "alerts.csv": det["alerts"],
        t / "changepoints.csv": det["changepoints"],
        t / "scan_results.csv": det["scan"],
        t / "dq_results.csv": dq_results,
        t / "dq_scorecard.csv": scorecard,
        t / "dq_monthly_cases.csv": monthly,
        t / "dq_profile.csv": profile,
        pub / "rates_annual_zone_public.csv": suppress(
            rates, "cases", dependent=("crude_rate", "crude_lcl", "crude_ucl", "asr", "asr_lcl", "asr_ucl")),
    }
    for path, df in files.items():
        df.to_csv(path, index=False)
    return [str(p) for p in files]
