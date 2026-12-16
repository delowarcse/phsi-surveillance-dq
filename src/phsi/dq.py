"""Data quality framework: rule catalogue, execution, scorecard and profiling.

Rules are declarative: each one is a SQL statement that returns
(failed, total) plus metadata (dimension, severity, thresholds, owner, action).
Adding a check means adding a dictionary, not writing new code, which keeps
the catalogue reviewable by non-programmers and portable to Snowflake.

Dimensions follow common health information quality frameworks:
completeness, validity, accuracy, consistency, uniqueness, timeliness.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from . import config as C
from .warehouse import connect

RULES: list[dict] = [
    # ---------------- notifiable disease cases ----------------
    dict(rule_id="CASE-C01", dataset="cases", dimension="Completeness", severity="minor",
         description="Sex is recorded", warn_at=0.01, fail_at=0.05,
         action="Report as Unknown; follow up with source if > threshold",
         sql="SELECT SUM(dq_missing_sex), COUNT(*) FROM stg_cases WHERE dq_exact_duplicate = 0"),
    dict(rule_id="CASE-C02", dataset="cases", dimension="Completeness", severity="critical",
         description="Area of residence is recorded", warn_at=0.002, fail_at=0.01,
         action="Quarantine; request residence from reporting source",
         sql="SELECT SUM(dq_missing_area), COUNT(*) FROM stg_cases WHERE dq_exact_duplicate = 0"),
    dict(rule_id="CASE-C03", dataset="cases", dimension="Completeness", severity="minor",
         description="Age is recorded", warn_at=0.01, fail_at=0.05,
         action="Report as Unknown age group",
         sql="SELECT SUM(dq_missing_age), COUNT(*) FROM stg_cases WHERE dq_exact_duplicate = 0"),
    dict(rule_id="CASE-V01", dataset="cases", dimension="Validity", severity="critical",
         description="Area code exists in reference geography", warn_at=0.0, fail_at=0.005,
         action="Quarantine; check geocoding / reference table version",
         sql="SELECT SUM(dq_invalid_area), SUM(dq_missing_area = 0) FROM stg_cases WHERE dq_exact_duplicate = 0"),
    dict(rule_id="CASE-V02", dataset="cases", dimension="Validity", severity="major",
         description="Age is an integer between 0 and 120", warn_at=0.0, fail_at=0.005,
         action="Set to Unknown; notify source data steward",
         sql="SELECT SUM(dq_invalid_age), SUM(dq_missing_age = 0) FROM stg_cases WHERE dq_exact_duplicate = 0"),
    dict(rule_id="CASE-V03", dataset="cases", dimension="Validity", severity="minor",
         description="Lab confirmation uses the Y/N code set", warn_at=0.01, fail_at=0.05,
         action="Map to code set in staging; request source fix",
         sql="SELECT SUM(dq_nonstandard_lab), COUNT(*) FROM stg_cases WHERE dq_exact_duplicate = 0"),
    dict(rule_id="CASE-V04", dataset="cases", dimension="Validity", severity="critical",
         description="Report date is a valid ISO date", warn_at=0.0, fail_at=0.002,
         action="Quarantine; cannot place case in time",
         sql="SELECT SUM(dq_bad_report_date), COUNT(*) FROM stg_cases WHERE dq_exact_duplicate = 0"),
    dict(rule_id="CASE-A01", dataset="cases", dimension="Accuracy", severity="critical",
         description="Report date is not after the as-of date", warn_at=0.0, fail_at=0.002,
         action="Quarantine; likely keying error",
         sql="SELECT SUM(COALESCE(dq_future_report, 0)), COUNT(*) FROM stg_cases WHERE dq_exact_duplicate = 0"),
    dict(rule_id="CASE-K01", dataset="cases", dimension="Consistency", severity="major",
         description="Onset date is on or before report date", warn_at=0.002, fail_at=0.01,
         action="Null onset date in staging; flag to investigator",
         sql="SELECT SUM(COALESCE(dq_onset_after_report, 0)), SUM(report_date IS NOT NULL) FROM stg_cases WHERE dq_exact_duplicate = 0"),
    dict(rule_id="CASE-K02", dataset="cases", dimension="Consistency", severity="minor",
         description="Disease label matches the reference list exactly", warn_at=0.01, fail_at=0.05,
         action="Standardized in staging via reference join",
         sql="SELECT SUM(dq_nonstandard_disease), COUNT(*) FROM stg_cases WHERE dq_exact_duplicate = 0"),
    dict(rule_id="CASE-K03", dataset="cases", dimension="Consistency", severity="critical",
         description="Every counted case has a population denominator", warn_at=0.0, fail_at=0.0,
         action="Block publication of rates until resolved",
         sql="""SELECT SUM(p.area_code IS NULL), COUNT(*) FROM mart_cases m
                LEFT JOIN (SELECT DISTINCT year, area_code FROM stg_population) p
                  ON p.area_code = m.area_code AND p.year = CAST(substr(m.report_date, 1, 4) AS INTEGER)"""),
    dict(rule_id="CASE-U01", dataset="cases", dimension="Uniqueness", severity="major",
         description="Case ID is unique (no re-sent records)", warn_at=0.0, fail_at=0.005,
         action="Keep first loaded record",
         sql="SELECT SUM(dq_exact_duplicate), COUNT(*) FROM stg_cases"),
    dict(rule_id="CASE-U02", dataset="cases", dimension="Uniqueness", severity="major",
         description="No repeat episode for same person and disease within 30 days", warn_at=0.002, fail_at=0.01,
         action="Exclude later record; confirm with case investigator",
         sql="SELECT SUM(COALESCE(dq_episode_duplicate, 0)), COUNT(*) FROM stg_cases WHERE dq_exact_duplicate = 0"),
    dict(rule_id="CASE-T01", dataset="cases", dimension="Timeliness", severity="minor",
         description="Case reported within 30 days of onset", warn_at=0.01, fail_at=0.05,
         action="Monitor by source; feed into reporting-delay adjustment",
         sql="SELECT SUM(COALESCE(dq_late_report, 0)), SUM(report_lag_days IS NOT NULL) FROM stg_cases WHERE dq_exact_duplicate = 0"),
    # ---------------- ED syndromic feed ----------------
    dict(rule_id="SYN-C01", dataset="ed_syndromic", dimension="Completeness", severity="major",
         description="All expected facility-day-syndrome rows received (full period)", warn_at=0.0005, fail_at=0.005,
         action="Contact facility / interface team for resubmission",
         sql="""SELECT SUM(s.facility_id IS NULL), COUNT(*) FROM stg_syndromic_expected e
                LEFT JOIN (SELECT DISTINCT visit_date, facility_id, syndrome FROM stg_syndromic) s
                  ON s.visit_date = e.visit_date AND s.facility_id = e.facility_id AND s.syndrome = e.syndrome"""),
    dict(rule_id="SYN-T01", dataset="ed_syndromic", dimension="Timeliness", severity="critical",
         description="Facilities have reported for the as-of date", warn_at=0.0, fail_at=0.05,
         action="Suppress alerts for late facilities; escalate feed latency",
         sql="""SELECT SUM(s.facility_id IS NULL), COUNT(*) FROM stg_syndromic_expected e
                LEFT JOIN (SELECT DISTINCT visit_date, facility_id, syndrome FROM stg_syndromic) s
                  ON s.visit_date = e.visit_date AND s.facility_id = e.facility_id AND s.syndrome = e.syndrome
                WHERE e.visit_date = (SELECT as_of_date FROM etl_params)"""),
    dict(rule_id="SYN-V01", dataset="ed_syndromic", dimension="Validity", severity="major",
         description="Visit counts are non-negative", warn_at=0.0, fail_at=0.001,
         action="Exclude row; notify interface team",
         sql="SELECT SUM(dq_negative_count), COUNT(*) FROM stg_syndromic"),
    dict(rule_id="SYN-K01", dataset="ed_syndromic", dimension="Consistency", severity="major",
         description="Syndrome count does not exceed total ED visits", warn_at=0.0, fail_at=0.001,
         action="Exclude row; notify interface team",
         sql="SELECT SUM(dq_count_exceeds_total), COUNT(*) FROM stg_syndromic"),
    dict(rule_id="SYN-K02", dataset="ed_syndromic", dimension="Consistency", severity="minor",
         description="Total ED visits agree across syndromes for a facility-day", warn_at=0.0, fail_at=0.01,
         action="Investigate extract logic",
         sql="""SELECT SUM(n_tot > 1), COUNT(*) FROM (
                  SELECT visit_date, facility_id, COUNT(DISTINCT total_ed_visits) AS n_tot
                  FROM stg_syndromic WHERE dq_duplicate = 0 GROUP BY 1, 2)"""),
    dict(rule_id="SYN-U01", dataset="ed_syndromic", dimension="Uniqueness", severity="minor",
         description="One row per facility-day-syndrome", warn_at=0.0, fail_at=0.001,
         action="Keep first loaded row",
         sql="SELECT SUM(dq_duplicate), COUNT(*) FROM stg_syndromic"),
    # ---------------- population denominators ----------------
    dict(rule_id="POP-C01", dataset="population", dimension="Completeness", severity="critical",
         description="Denominator present for every area x year x age group x sex", warn_at=0.0, fail_at=0.0,
         action="Block rate calculation",
         sql="""SELECT (SELECT COUNT(*) FROM stg_geography) *
                       (SELECT COUNT(DISTINCT year) FROM stg_population) *
                       (SELECT COUNT(*) FROM ref_age_group) * 2 - COUNT(*),
                       (SELECT COUNT(*) FROM stg_geography) *
                       (SELECT COUNT(DISTINCT year) FROM stg_population) *
                       (SELECT COUNT(*) FROM ref_age_group) * 2
                FROM stg_population"""),
    dict(rule_id="POP-A01", dataset="population", dimension="Accuracy", severity="major",
         description="Year-over-year area population change within +/-10 %", warn_at=0.0, fail_at=0.05,
         action="Check against official estimates before use",
         sql="""WITH a AS (SELECT area_code, year, SUM(population) AS pop FROM stg_population GROUP BY 1, 2),
                     b AS (SELECT a.*, LAG(pop) OVER (PARTITION BY area_code ORDER BY year) AS prev FROM a)
                SELECT SUM(ABS(1.0 * pop / prev - 1) > 0.10), COUNT(*) FROM b WHERE prev IS NOT NULL"""),
]

SEVERITY_WEIGHT = {"critical": 3, "major": 2, "minor": 1}


def run_rules(run_id: str, rules: list[dict] = RULES) -> pd.DataFrame:
    conn = connect()
    ran_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = []
    try:
        for r in rules:
            failed, total = conn.execute(r["sql"]).fetchone()
            failed, total = int(failed or 0), int(total or 0)
            rate = failed / total if total else 0.0
            status = "PASS" if rate <= r["warn_at"] else ("WARN" if rate <= r["fail_at"] else "FAIL")
            rows.append({
                "run_id": run_id, "ran_at": ran_at, "rule_id": r["rule_id"], "dataset": r["dataset"],
                "dimension": r["dimension"], "severity": r["severity"], "description": r["description"],
                "failed": failed, "total": total, "fail_rate": round(rate, 6),
                "pass_rate": round(1 - rate, 6), "warn_at": r["warn_at"], "fail_at": r["fail_at"],
                "status": status, "action": r["action"],
            })
        res = pd.DataFrame(rows)
        catalog = pd.DataFrame([{k: v for k, v in r.items() if k != "sql"} | {"sql": " ".join(r["sql"].split())}
                                for r in rules])
        catalog.to_sql("dq_rule_catalog", conn, if_exists="replace", index=False)
        res.to_sql("dq_results", conn, if_exists="append", index=False)
        conn.commit()
    finally:
        conn.close()
    return res


def scorecard(results: pd.DataFrame) -> pd.DataFrame:
    """Severity-weighted pass rate by dataset and dimension."""
    r = results.assign(w=results.severity.map(SEVERITY_WEIGHT))
    g = r.groupby(["dataset", "dimension"]).apply(
        lambda x: pd.Series({
            "rules": len(x),
            "weighted_pass_rate": (x.pass_rate * x.w).sum() / x.w.sum(),
            "fails": int((x.status == "FAIL").sum()),
            "warns": int((x.status == "WARN").sum()),
        }), include_groups=False).reset_index()
    return g


def monthly_case_quality() -> pd.DataFrame:
    """Rule failure rates by report month, for monitoring drift in a source over time."""
    sql = """
    SELECT substr(report_date, 1, 7) AS month, source_system,
           COUNT(*)                                   AS records,
           AVG(dq_missing_sex)                        AS missing_sex,
           AVG(dq_missing_age)                        AS missing_age,
           AVG(dq_missing_area OR dq_invalid_area)    AS bad_area,
           AVG(dq_nonstandard_lab)                    AS nonstandard_lab,
           AVG(dq_exact_duplicate OR COALESCE(dq_episode_duplicate, 0)) AS duplicates,
           AVG(report_lag_days)                       AS mean_report_lag_days
    FROM stg_cases
    WHERE report_date IS NOT NULL AND report_date <= (SELECT as_of_date FROM etl_params)
    GROUP BY 1, 2 ORDER BY 1, 2"""
    conn = connect()
    try:
        df = pd.read_sql_query(sql, conn)
        df.to_sql("dq_monthly_cases", conn, if_exists="replace", index=False)
    finally:
        conn.close()
    return df


def profile(tables=("raw_cases", "raw_ed_syndromic", "raw_population", "raw_geography")) -> pd.DataFrame:
    """Column profile of landed data: blanks, distinct values, min/max, most common value."""
    conn = connect()
    out = []
    try:
        for t in tables:
            df = pd.read_sql_query(f"SELECT * FROM {t}", conn)
            df = df[[c for c in df.columns if not c.startswith("_")]]
            for col in df.columns:
                s = df[col]
                blank = s.isna() | (s.astype(str).str.strip() == "")
                nonblank = s[~blank].astype(str)
                num = pd.to_numeric(nonblank, errors="coerce")
                top = nonblank.value_counts().head(1)
                out.append({
                    "table": t, "column": col, "rows": len(s),
                    "blank": int(blank.sum()), "blank_pct": round(100 * blank.mean(), 3),
                    "distinct": int(nonblank.nunique()),
                    "numeric_pct": round(100 * num.notna().mean(), 2) if len(nonblank) else 0.0,
                    "min": nonblank.min() if num.isna().any() else num.min(),
                    "max": nonblank.max() if num.isna().any() else num.max(),
                    "top_value": "<pseudonymized>" if col.endswith("_hash") else (top.index[0] if len(top) else None),
                    "top_count": int(top.iloc[0]) if len(top) else 0,
                })
        prof = pd.DataFrame(out)
        prof["min"], prof["max"] = prof["min"].astype(str), prof["max"].astype(str)
        prof.to_sql("dq_profile", conn, if_exists="replace", index=False)
    finally:
        conn.close()
    return prof
