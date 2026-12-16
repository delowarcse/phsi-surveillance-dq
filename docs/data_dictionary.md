# Data Dictionary

## Warehouse layers (local SQLite `data/warehouse/phsi.db`; Snowflake schema in brackets)

| Table | Layer | Grain | Notes |
|---|---|---|---|
| `raw_cases` [RAW.RAW_CASES] | RAW | one row per received record | all text; `phn_hash` instead of PHN; lineage `_source_file, _row_num, _load_id, _loaded_at` |
| `raw_ed_syndromic` | RAW | facility × day × syndrome (as received) | may contain duplicates and gaps |
| `raw_population`, `raw_geography` | RAW | as received | |
| `ref_disease`, `ref_syndrome`, `ref_age_group` | reference | code sets | used for validation and standardization |
| `stg_cases` [STAGING.STG_CASES] | STG | one row per received record | typed + standardized + `dq_*` flags + `dq_exclude` |
| `dq_quarantine_cases` | STG | one row per excluded record | `reason` lists the failing rules |
| `stg_syndromic`, `stg_syndromic_expected` | STG | facility × day × syndrome | expected grid supports completeness and latency rules |
| `mart_cases` [ANALYTICS.FACT_CASE] | MART | one row per countable case | `dq_exclude = 0` |
| `mart_case_daily` | MART | date × area × disease | |
| `mart_case_annual_age` | MART | year × zone × disease × age group | cases + population; input to rates |
| `mart_syndromic_daily` | MART | date × facility × syndrome | |
| `dq_rule_catalog`, `dq_results`, `dq_profile`, `dq_monthly_cases` | DQ | rule / run / column / month | `dq_results` is appended each run |
| `alerts`, `changepoints`, `scan_results`, `historical_limits`, `ears_recent`, `ears_calibration` | outputs | one row per alert / finding | |
| `etl_run_log`, `etl_params` | meta | step / run | |

## `stg_cases` key columns

| Column | Type | Definition |
|---|---|---|
| case_id | text | source case identifier |
| phn_hash | text(32) | keyed HMAC-SHA256 pseudonym of the PHN |
| disease | text | standardized to `ref_disease`; NULL if unknown |
| report_date | date | date reported to public health; NULL if not a valid ISO date |
| onset_date | date | symptom onset; set to NULL if after report_date |
| age_years / age_group | int / text | NULL / `Unknown` if missing or out of 0-120 |
| sex | F/M/U | U = not recorded |
| area_code, zone | text | local area of residence (validated against geography) |
| lab_confirmed | Y/N | mapped from source variants |
| report_lag_days | int | report_date − onset_date |
| dq_* | 0/1 | one flag per rule (see `docs/data_quality_framework.md`) |
| dq_exclude | 0/1 | 1 = quarantined (duplicate, undatable, unlocatable, unknown disease) |

## `alerts`

| Column | Definition |
|---|---|
| severity | high / medium / low / watch |
| stream | Notifiable disease, ED syndromic, Data quality |
| method | EARS C2, CUSUM, Space-time permutation scan, Historical limits, PELT changepoint, DQ rule … |
| signal, geography | what and where |
| period_start / period_end | alert window |
| observed / expected / statistic / threshold / p_value | evidence |
| caveat | data quality context that could explain the signal |
| interpretation | plain-language summary and suggested next step |

## Tableau extracts (`exports/tableau/`)

`dim_geography`, `fact_case_weekly_area`, `fact_syndromic_daily_zone`, `fact_ears_recent_area`, `fact_rates_annual_zone`, `alerts`, `changepoints`, `scan_results`, `dq_results`, `dq_scorecard`, `dq_monthly_cases`, `dq_profile`. The public tier is `exports/public/rates_annual_zone_public.csv`.
