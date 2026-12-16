"""Integration tests against the warehouse: DQ rules catch exactly the planted defects,
privacy controls hold, and rates are computed correctly."""
import numpy as np
import pandas as pd
import pytest

from phsi import dq, rates
from phsi.warehouse import pseudonymize, query


@pytest.fixture(scope="module")
def results(built):
    return dq.run_rules("pytest").set_index("rule_id")


@pytest.mark.parametrize("rule, defect", [
    ("CASE-C01", "missing_sex"), ("CASE-C02", "missing_area"), ("CASE-C03", "missing_age"),
    ("CASE-V01", "invalid_area"), ("CASE-V02", "age_out_of_range"), ("CASE-V03", "lab_nonstandard"),
    ("CASE-V04", "unparseable_date"), ("CASE-A01", "future_report"), ("CASE-K01", "onset_after_report"),
    ("CASE-K02", "disease_format"), ("CASE-U01", "exact_duplicate"), ("CASE-U02", "episode_duplicate"),
])
def test_case_rules_match_ground_truth(results, built, rule, defect):
    assert results.loc[rule, "failed"] == built["case_defects"][defect]


def test_late_report_rule_close_to_ground_truth(results, built):
    # a handful of genuinely long natural delays are allowed on top of the planted ones
    assert 0 <= results.loc["CASE-T01", "failed"] - built["case_defects"]["late_report"] <= 5


def test_syndromic_rules_match_ground_truth(results, built):
    t = built["syndromic_defects"]
    assert results.loc["SYN-V01", "failed"] == t["negative_count"]
    assert results.loc["SYN-K01", "failed"] == t["count_exceeds_total"]
    assert results.loc["SYN-U01", "failed"] == t["duplicate_rows"]
    assert results.loc["SYN-C01", "failed"] == t["outage_rows"] + t["late_rows"]
    assert results.loc["SYN-T01", "status"] == "FAIL"


def test_marts_exclude_quarantined_records(built):
    n_raw = query("SELECT COUNT(*) n FROM stg_cases").n[0]
    n_q = query("SELECT COUNT(*) n FROM dq_quarantine_cases").n[0]
    n_mart = query("SELECT COUNT(*) n FROM mart_cases").n[0]
    assert n_mart == n_raw - n_q
    assert query("SELECT COUNT(*) - COUNT(DISTINCT case_id) d FROM mart_cases").d[0] == 0


def test_no_direct_identifier_in_warehouse(built):
    cols = query("SELECT name FROM pragma_table_info('raw_cases')").name.tolist()
    assert "phn" not in cols and "phn_hash" in cols
    assert query("SELECT MIN(LENGTH(phn_hash)) l FROM raw_cases").l[0] == 32


def test_pseudonym_is_keyed_and_stable():
    assert pseudonymize("123456789") == pseudonymize(" 123456789 ")
    assert pseudonymize("123456789", key="a") != pseudonymize("123456789", key="b")
    assert pseudonymize("") is None


def test_suppression():
    df = pd.DataFrame({"cases": [0, 1, 4, 5, 12], "rate": [0.0, 1.1, 4.4, 5.5, 13.2]})
    out = rates.suppress(df, "cases", dependent=("rate",))
    assert out.suppressed.tolist() == [False, True, True, False, False]
    assert out.rate.isna().tolist() == [False, True, True, False, False]


def test_dsr_equals_crude_when_population_is_standard():
    std = np.array([0.2, 0.3, 0.5])
    pop = std * 100_000
    cases = np.array([10, 30, 60])
    asr, lo, hi = rates.dsr_ci(cases, pop, std)
    crude, _, _ = rates.crude_ci(cases.sum(), pop.sum())
    assert asr == pytest.approx(crude)
    assert lo < asr < hi
