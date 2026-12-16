"""Run all detectors on the marts and assemble one ranked alert table.

Design choices that matter in practice:
* Every alert carries the data quality context it depends on (e.g. a late facility),
  so an analyst never escalates a signal that is really a data problem.
* Severity is tiered so the strongest signals rise above routine statistical noise.
* Changepoints confined to one zone and sustained for months are labelled as a
  possible data artefact (coding / system change) to verify before interpretation.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import config as C
from .detection import cusum, ears, historical_limits, pelt, segment_summary, space_time_permutation_scan
from .detection.changepoint import seasonal_expected
from .warehouse import connect, query

P = C.SETTINGS.detection
AS_OF = pd.Timestamp(C.END_DATE)
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "watch": 3}


def _alert(**kw) -> dict:
    base = dict(alert_id=uuid.uuid4().hex[:10], stream=None, method=None, signal=None, geography_level=None,
                geography=None, period_start=None, period_end=None, observed=None, expected=None,
                statistic=None, threshold=None, p_value=None, severity=None, caveat=None, interpretation=None)
    base.update(kw)
    return base


def _late_facilities() -> dict:
    """area_code -> last date received, for facilities that have not reported the as-of date."""
    df = query("SELECT area_code, MAX(visit_date) AS last_date FROM mart_syndromic_daily GROUP BY area_code")
    return {r.area_code: r.last_date for r in df.itertuples() if r.last_date < C.END_DATE}


def _syndromic_daily() -> pd.DataFrame:
    df = query("SELECT visit_date, area_code, zone, syndrome, visit_count, total_ed_visits FROM mart_syndromic_daily")
    df["date"] = pd.to_datetime(df.visit_date)
    return df


def _cases() -> pd.DataFrame:
    df = query("SELECT disease, report_date, area_code, zone FROM mart_cases WHERE report_date <= ?", (C.END_DATE,))
    df["date"] = pd.to_datetime(df.report_date)
    return df


# --------------------------------------------------------------------------- syndromic
def _severity(stat: float, persistent: bool, observed: float) -> str:
    if stat >= 6 or (stat >= 4 and persistent):
        sev = "high"
    elif stat >= 4 or persistent:
        sev = "medium"
    else:
        sev = "watch"
    if sev == "high" and observed < 10:  # small numbers: never top priority on statistics alone
        sev = "medium"
    return sev


def syndromic_ears(syn: pd.DataFrame) -> tuple[list[dict], pd.DataFrame]:
    """EARS C2 per local area x syndrome; consecutive alarm days are merged into one episode."""
    late = _late_facilities()
    alerts, recent = [], []
    since = AS_OF - pd.Timedelta(days=P.alert_lookback_days - 1)
    for (area, syndrome), g in syn.groupby(["area_code", "syndrome"]):
        s = g.set_index("date").visit_count.asfreq("D")
        r = ears(s, P.ears_baseline, P.ears_lag, P.ears_threshold)
        tail = r[r.index >= AS_OF - pd.Timedelta(days=89)].assign(area_code=area, syndrome=syndrome)
        recent.append(tail.reset_index(names="date"))
        hits = r[(r.index >= since) & (r.c2_stat > P.ears_threshold) & (r.observed >= P.ears_min_count)]
        if hits.empty:
            continue
        episode = (hits.index.to_series().diff() != pd.Timedelta(days=1)).cumsum()
        for _, ep in hits.groupby(episode.values):
            # persistent = alarm on 2+ consecutive days, or clear excess (C2 > 2) on one of the 2 prior days
            prior = r.c2_stat.loc[ep.index[0] - pd.Timedelta(days=2):ep.index[0] - pd.Timedelta(days=1)]
            persistent = len(ep) > 1 or bool((prior > 2).any())
            stat = float(ep.c2_stat.max())
            alerts.append(_alert(
                stream="ED syndromic", method="EARS C2", signal=syndrome, geography_level="local area",
                geography=area, period_start=ep.index[0].date().isoformat(), period_end=ep.index[-1].date().isoformat(),
                observed=float(ep.observed.sum()), expected=round(float(ep.c2_expected.sum()), 1),
                statistic=round(stat, 2), threshold=P.ears_threshold,
                severity=_severity(stat, persistent, float(ep.observed.sum())),
                caveat=(f"Facility data received only to {late[area]}; latest days missing" if area in late else None),
                interpretation=("Excess persisting over consecutive days" if persistent
                                else "Single-day excess; review next day before escalating")))
    return alerts, pd.concat(recent, ignore_index=True)


def syndromic_cusum(syn: pd.DataFrame) -> list[dict]:
    alerts = []
    zone_daily = syn.groupby(["zone", "syndrome", "date"]).visit_count.sum()
    since = AS_OF - pd.Timedelta(days=P.alert_lookback_days - 1)
    for (zone, syndrome), s in zone_daily.groupby(level=[0, 1]):
        s = s.droplevel([0, 1]).asfreq("D")
        r = cusum(s, k=P.cusum_k, h=P.cusum_h, seasonal=True)
        hits = r[(r.index >= since) & r.alarm]
        if len(hits):
            dt = hits.index[-1]
            alerts.append(_alert(
                stream="ED syndromic", method="CUSUM", signal=syndrome, geography_level="zone", geography=zone,
                period_start=hits.index[0].date().isoformat(), period_end=dt.date().isoformat(),
                observed=float(hits.observed.sum()), expected=round(float(hits.expected.sum()), 1),
                statistic=round(float(r.cusum.max()), 2), threshold=P.cusum_h,
                severity="medium" if len(hits) > 1 else "low",
                interpretation=(f"Above same-season baseline of previous 3 years; {len(hits)} CUSUM alarm(s) "
                                f"in the last {P.alert_lookback_days} days")))
    return alerts


def syndromic_changepoints(syn: pd.DataFrame, min_effect: float = 1.2) -> pd.DataFrame:
    """Weekly syndrome share in each zone relative to the median of the other zones.

    Dividing by the other zones removes shared seasonality, so what remains is
    zone-specific. The median comparator keeps a change in one zone from
    leaking into every other zone's ratio.
    """
    rows = []
    for syndrome, d in syn.groupby("syndrome"):
        wk = d.set_index("date").groupby("zone").resample("W-SUN")[["visit_count", "total_ed_visits"]].sum()
        rate = (wk.visit_count / wk.total_ed_visits).unstack(0)
        rate = rate[rate.index <= AS_OF - pd.Timedelta(days=AS_OF.dayofweek + 1)]  # complete weeks
        for zone in rate.columns:
            lr = np.log(rate[zone] / rate.drop(columns=zone).median(axis=1)).dropna()
            cps = pelt(lr.values, "normal", penalty_mult=P.pelt_penalty_mult, min_size=8)
            seg = segment_summary(lr, cps, log_scale=True)
            for r in seg[seg.segment > 1].itertuples():
                if max(r.ratio_to_previous, 1 / r.ratio_to_previous) < min_effect:
                    continue
                rows.append({"stream": "ED syndromic", "signal": syndrome, "geography": zone,
                             "change_week": r.start.date().isoformat(), "segment_end": r.end.date().isoformat(),
                             "weeks_sustained": r.periods, "ratio_to_previous": round(r.ratio_to_previous, 2),
                             "method": "PELT (normal, log ratio vs. median of other zones)"})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- notifiable diseases
def case_changepoints(cases: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for disease, d in cases.groupby("disease"):
        wk = d.set_index("date").resample("W-SUN").size()
        wk = wk[wk.index <= AS_OF]
        e = seasonal_expected(wk.values)
        cps = pelt(wk.values, "poisson", penalty_mult=2 * P.pelt_penalty_mult, min_size=4, expected=e)
        seg = segment_summary(wk, cps, expected=e)
        for r in seg[seg.segment > 1].itertuples():
            rows.append({"stream": "Notifiable disease", "signal": disease, "geography": "Alberta",
                         "change_week": r.start.date().isoformat(), "segment_end": r.end.date().isoformat(),
                         "weeks_sustained": r.periods, "ratio_to_previous": round(r.ratio_to_previous, 2),
                         "method": "PELT (Poisson, seasonal offset)"})
    return pd.DataFrame(rows)


def case_clusters(cases: pd.DataFrame, geo: pd.DataFrame) -> tuple[list[dict], pd.DataFrame]:
    alerts, results = [], []
    for i, (disease, d) in enumerate(cases.groupby("disease")):
        r = space_time_permutation_scan(
            d, geo, C.END_DATE, study_days=P.scan_study_days, max_days=P.scan_max_days,
            max_neighbours=P.scan_max_neighbours, max_radius_km=P.scan_max_radius_km,
            replications=P.scan_replications, seed=C.SEED + i)
        results.append({"disease": disease} | {k: (", ".join(v) if isinstance(v, list) else v) for k, v in r.items()})
        if r.get("p_value", 1) < P.scan_alpha:
            alerts.append(_alert(
                stream="Notifiable disease", method="Space-time permutation scan", signal=disease,
                geography_level="local area cluster", geography=", ".join(r["areas"]),
                period_start=r["start"], period_end=r["end"], observed=r["observed"], expected=r["expected"],
                statistic=r["llr"], p_value=r["p_value"],
                severity="high" if r["p_value"] <= 0.01 else "medium",
                interpretation=(f"{int(r['observed'])} cases vs {r['expected']} expected over {r['days']} days "
                                f"(radius {r['radius_km']} km); recurrence interval {int(r['recurrence_interval_days'])} days")))
    return alerts, pd.DataFrame(results)


def case_historical_limits(cases: pd.DataFrame) -> tuple[list[dict], pd.DataFrame]:
    alerts, rows = [], []
    for disease, d in cases.groupby("disease"):
        m = d.set_index("date").resample("MS").size()
        m.index = m.index.to_period("M")
        r = historical_limits(m, years=P.hlm_years) | {"disease": disease}
        rows.append(r)
        if r["alarm"]:
            alerts.append(_alert(
                stream="Notifiable disease", method="Historical limits", signal=disease, geography_level="province",
                geography="Alberta", period_start=r["period"], period_end=r["period"], observed=r["observed"],
                expected=round(r["baseline_mean"], 1), statistic=round(r["ratio"], 2),
                threshold=round(r["upper_limit"], 2), severity="medium",
                interpretation="Month count above historical limits for the same season"))
    return alerts, pd.DataFrame(rows)


# --------------------------------------------------------------------------- data quality
def dq_alerts(dq_results: pd.DataFrame) -> list[dict]:
    out = []
    for r in dq_results[dq_results.status == "FAIL"].itertuples():
        out.append(_alert(
            stream="Data quality", method=f"DQ rule {r.rule_id}", signal=r.description, geography_level="feed",
            geography=r.dataset, observed=r.failed, expected=None, statistic=round(r.fail_rate, 4),
            threshold=r.fail_at, severity="high" if r.severity == "critical" else "medium",
            interpretation=r.action))
    return out


def calibrate_ears(syn: pd.DataFrame, start="2023-01-01", end="2025-12-31") -> pd.DataFrame:
    """Historical alarm rate per stream-day for EARS C2 settings (out-of-outbreak period)."""
    rows = []
    for floor in (False, True):
        stats = []
        for _, g in syn.groupby(["area_code", "syndrome"]):
            s = g.set_index("date").visit_count.asfreq("D")
            stats.append(ears(s, poisson_floor=floor).c2_stat.loc[start:end].dropna())
        st = pd.concat(stats)
        for thr in (2.0, 3.0, 4.0):
            rows.append({"poisson_floor": floor, "threshold": thr, "stream_days": len(st),
                         "alarm_rate": round(float((st > thr).mean()), 5)})
    return pd.DataFrame(rows)


def run_all(run_id: str, dq_results: pd.DataFrame) -> dict:
    syn, cases = _syndromic_daily(), _cases()
    geo = query("SELECT * FROM stg_geography")
    ears_alerts, ears_recent = syndromic_ears(syn)
    cluster_alerts, scan_results = case_clusters(cases, geo)
    hlm_alerts, hlm_results = case_historical_limits(cases)
    changepoints = pd.concat([case_changepoints(cases), syndromic_changepoints(syn)], ignore_index=True)

    cp_alerts = []
    for r in changepoints.itertuples():
        zone_specific = r.stream == "ED syndromic"
        recent = pd.Timestamp(r.change_week) >= AS_OF - pd.Timedelta(weeks=26)
        if r.ratio_to_previous >= 1.2 and (recent or zone_specific) and r.segment_end >= (AS_OF - pd.Timedelta(days=14)).date().isoformat():
            cp_alerts.append(_alert(
                stream=r.stream, method="PELT changepoint", signal=r.signal, geography_level="zone",
                geography=r.geography, period_start=r.change_week, period_end=r.segment_end,
                statistic=r.ratio_to_previous, severity="medium",
                caveat=("Step change in one zone only, sustained for "
                        f"{r.weeks_sustained} weeks: verify coding/system changes before interpreting as disease activity"
                        if zone_specific and r.weeks_sustained >= 26 else None),
                interpretation=f"Level shift x{r.ratio_to_previous} from week of {r.change_week}, still in effect"))

    alerts = pd.DataFrame(
        ears_alerts + syndromic_cusum(syn) + cluster_alerts + hlm_alerts + cp_alerts + dq_alerts(dq_results))
    # carry a known zone-level artefact onto every other alert for the same syndrome and zone
    artefacts = {(a["signal"], a["geography"]) for a in cp_alerts if a["caveat"]}
    area_zone = geo.set_index("area_code").zone.to_dict()

    def _inherit(row):
        zone = area_zone.get(row.geography, row.geography)
        if (row.signal, zone) in artefacts and row.method != "PELT changepoint" and pd.isna(row.caveat):
            return (f"{zone} {row.signal} has a sustained step change (see PELT alert); "
                    "historical baselines may understate the new normal")
        return row.caveat
    alerts["caveat"] = alerts.apply(_inherit, axis=1)
    alerts.insert(1, "run_id", run_id)
    alerts.insert(2, "generated_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    alerts["_rank"] = alerts.severity.map(SEVERITY_ORDER)
    alerts = alerts.sort_values(["_rank", "stream", "statistic"], ascending=[True, True, False]).drop(columns="_rank")
    calibration = calibrate_ears(syn)

    conn = connect()
    try:
        alerts.to_sql("alerts", conn, if_exists="replace", index=False)
        changepoints.to_sql("changepoints", conn, if_exists="replace", index=False)
        scan_results.to_sql("scan_results", conn, if_exists="replace", index=False)
        hlm_results.to_sql("historical_limits", conn, if_exists="replace", index=False)
        ears_recent.to_sql("ears_recent", conn, if_exists="replace", index=False)
        calibration.to_sql("ears_calibration", conn, if_exists="replace", index=False)
        conn.commit()
    finally:
        conn.close()
    return {"alerts": alerts, "changepoints": changepoints, "scan": scan_results, "hlm": hlm_results,
            "ears_recent": ears_recent, "calibration": calibration}
