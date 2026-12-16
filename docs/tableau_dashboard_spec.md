# Tableau Dashboard Specification

Three dashboards on the extracts in `exports/tableau/` (or a live Snowflake connection to `PHSI.ANALYTICS` / `PHSI.DQ` using the `PHSI_ANALYST` role). Design rules: one question per view, filters in one row at the top, colour by meaning (status colours only for status), tooltips on every mark, and a table view behind every chart.

## Data model (relationships)

```
dim_geography (area_code) ─┬─ fact_case_weekly_area (area_code)
                           ├─ fact_ears_recent_area (area_code)
                           └─ alerts (geography = area_code, for area-level alerts)
fact_syndromic_daily_zone, fact_rates_annual_zone, dq_* : standalone sources
```

## Dashboard 1: Surveillance Alerts (landing page)

| Element | Build |
|---|---|
| KPI tiles | High-priority alerts, total alerts, DQ rules failing, % of records analysis-ready |
| Alert table | `alerts`; columns severity (icon + label), method, signal, geography, period, observed vs expected, caveat. Sorted by severity rank |
| Map | `dim_geography` lat/lon; circle size = cases in alert window; red outline when the area is in a cluster alert |
| Drill-down | Clicking an alert filters a 90-day EARS line (`fact_ears_recent_area`: observed, c2_expected, alarm markers) |

Calculated fields:

```
Severity Rank   = CASE [severity] WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 ELSE 4 END
Has Caveat      = NOT ISNULL([caveat])
Obs/Exp         = [observed] / [expected]
```

## Dashboard 2: Disease Trends & Rates

| Element | Build |
|---|---|
| Weekly cases | `fact_case_weekly_area` → line by week, small multiples by disease; a reference line at each changepoint (`changepoints.change_week`) |
| Rate comparison | `fact_rates_annual_zone`; ASR dot with CI bars (`asr_lcl`, `asr_ucl`) by zone, year selector |
| Syndromic share | `fact_syndromic_daily_zone.share`; 7-day moving average by zone |

Calculated fields:

```
Share 7d MA     = WINDOW_AVG(SUM([share]), -6, 0)
Significant vs AB = IF [asr_lcl] > {FIXED [year],[disease]: SUM([cases])/SUM([population])*100000} THEN 'Higher' 
                    ELSEIF [asr_ucl] < {FIXED [year],[disease]: SUM([cases])/SUM([population])*100000} THEN 'Lower' ELSE 'Similar' END
Suppress        = IF SUM([cases]) >= 1 AND SUM([cases]) <= 4 THEN '<5' ELSE STR(SUM([cases])) END
```

## Dashboard 3: Data Quality Monitor

| Element | Build |
|---|---|
| Scorecard heatmap | `dq_scorecard`: dataset × dimension, colour = weighted pass rate (sequential single hue) |
| Rule table | `dq_results`: status icon + label, failed / total, fail rate vs `warn_at` / `fail_at` (bullet chart) |
| Trend | `dq_monthly_cases`: monthly % by issue, filter by `source_system` |
| Profile | `dq_profile`: blank %, distinct, min/max per column (for onboarding a new feed) |

## Refresh and governance

* Extract refresh after the daily pipeline (Tableau Server / Cloud schedule, or a live Snowflake connection).
* Row-level security: the Snowflake row access policy applies when connecting live. For extracts, use a user filter on `zone`.
* Public versions use only `exports/public/`.
