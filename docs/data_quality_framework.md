# Data Quality Framework

## Principles

1. **Measure where data lands, decide once.** Every record is kept in staging, and each rule adds a flag column. The decision to exclude a record is made in one SQL statement, so every product uses the same logic.
2. **Repair, report or quarantine; never silently drop.**
   * *Repair* when the right value is unambiguous: map `yes`/`1`/`Positive` → `Y`, standardize disease labels, null an onset date that falls after the report date.
   * *Report as Unknown* when the record is still countable: missing sex or age.
   * *Quarantine with a reason code* when the record cannot be placed in time, place or disease, or is a duplicate.
3. **Rules are data.** Each rule is a catalogue entry (ID, dimension, severity, thresholds, owner, action, SQL), so stewards can review it without reading Python, and the same catalogue drives the Snowflake stored procedure.
4. **Thresholds have two levels.** PASS ≤ `warn_at` < WARN ≤ `fail_at` < FAIL. A FAIL on a critical rule becomes a high-severity alert.
5. **Quality is monitored over time and by source**, not just per load (`dq_monthly_cases`), so drift in one feed is visible early.
6. **Surveillance signals carry their DQ context.** A late facility or a known coding change is attached to every alert it could explain.

## Dimensions

| Dimension | Question | Example rules |
|---|---|---|
| Completeness | Is the value / row present? | CASE-C01-C03, SYN-C01, POP-C01 |
| Validity | Does it conform to type, format, code set, range? | CASE-V01-V04, SYN-V01 |
| Accuracy (plausibility) | Is it believable? | CASE-A01 (future dates), POP-A01 (year-over-year change) |
| Consistency | Does it agree with related values and tables? | CASE-K01 (onset ≤ report), CASE-K03 (denominator exists), SYN-K01/K02 |
| Uniqueness | Is each real-world event recorded once? | CASE-U01 (case ID), CASE-U02 (same person + disease within 30 days), SYN-U01 |
| Timeliness | Is it available when needed? | CASE-T01 (onset-to-report lag), SYN-T01 (feed latency on the as-of date) |

## Rule catalogue (22 rules)

The full catalogue, with the SQL, is in `src/phsi/dq.py` and is written to the warehouse table `dq_rule_catalog` on every run. Results for each run are appended to `dq_results`, which gives a time series of quality per rule.

## Results on the synthetic data

* 12 case rules flag **exactly** the number of defects planted by the generator (asserted in `tests/test_pipeline.py`). The onset-to-report rule flags one extra record, a genuinely long natural delay.
* 390 of 15,775 case records (2.5 %) are quarantined: 124 exact re-sends, 62 duplicate episodes, 125 missing areas, 47 invalid area codes, 16 unparseable dates and 16 future dates.
* SYN-T01 fails because South zone facilities have not sent the last 2 days, and SYN-C01 records a 7-day outage at one Central facility.
* The scorecard reports a severity-weighted pass rate for each dataset × dimension.

## Profiling

`dq.profile()` reports, for every landed column: blank %, distinct count, % numeric, min/max and top value (pseudonyms are never displayed). This is the first step for a new feed: profile, then write the rules.

## Root cause workflow

1. Alert or FAIL → open `dq_quarantine_cases` or the stg flags for the rule.
2. Break down by `source_system`, `_load_id` and month (`dq_monthly_cases`) to see whether the issue is new, which source it comes from, and whether it is load-specific.
3. Fix upstream where possible (request resubmission, update the interface mapping). Fix in staging only when the fix is deterministic, and document it in the rule's `action`.
4. Add a regression test or tighten a threshold so the issue cannot recur unnoticed.
