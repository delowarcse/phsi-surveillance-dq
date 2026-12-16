"""Figures and a self-contained HTML surveillance & data quality bulletin."""
from __future__ import annotations

import base64
import html
from datetime import datetime

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from . import config as C  # noqa: E402
from .detection import ears  # noqa: E402
from .detection.changepoint import seasonal_expected  # noqa: E402
from .warehouse import query  # noqa: E402

# Validated reference palette (categorical slots 1-3 + reserved status colours)
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
GOOD, WARNING, CRITICAL = "#0aac23", "#fbb315", "#dc3c3d"
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
STATUS = {"PASS": GOOD, "WARN": WARNING, "FAIL": CRITICAL}

plt.rcParams.update({
    "font.size": 9, "axes.edgecolor": GRID, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.spines.top": False,
    "axes.spines.right": False, "axes.titlesize": 10, "axes.titleweight": "bold", "axes.titlecolor": INK,
    "lines.linewidth": 2, "legend.frameon": False, "figure.dpi": 130,
})
NOTE = "Synthetic data for demonstration"


def _save(fig, name: str) -> str:
    C.FIGURES.mkdir(parents=True, exist_ok=True)
    fig.text(0.995, 0.005, NOTE, ha="right", va="bottom", fontsize=7, color=INK2)
    fig.tight_layout()
    path = C.FIGURES / f"{name}.png"
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return str(path)


def fig_dq_rules(results: pd.DataFrame) -> str:
    r = results.sort_values(["dataset", "rule_id"], ascending=False)
    fig, ax = plt.subplots(figsize=(9, 6.5))
    y = np.arange(len(r))
    ax.barh(y, 100 * r.fail_rate, color=[STATUS[s] for s in r.status], height=0.6)
    ax.scatter(100 * r.fail_at, y, marker="|", s=120, color=INK, zorder=3, label="Fail threshold")
    ax.set_yticks(y, [f"{a}  {d[:48]}" for a, d in zip(r.rule_id, r.description)], fontsize=7.5)
    ax.set_xscale("symlog", linthresh=0.1)
    ax.set_xlabel("Records failing rule (%)  -  symlog scale")
    import matplotlib.transforms as mt
    tr = mt.blended_transform_factory(ax.transAxes, ax.transData)
    ax.text(1.02, len(r) - 0.3, "fail %   status", transform=tr, fontsize=7, color=INK2, va="bottom")
    for yi, (rate, st) in enumerate(zip(r.fail_rate, r.status)):
        ax.text(1.02, yi, f"{100 * rate:.3g}%".ljust(8) + f"  {st}", transform=tr, va="center", fontsize=7,
                color=INK, family="monospace")
    ax.set_title("Data quality rules: failure rate vs. threshold")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.09), fontsize=8)
    ax.grid(axis="y", visible=False)
    return _save(fig, "dq_rules")


def fig_dq_monthly(monthly: pd.DataFrame) -> str:
    m = monthly.groupby("month")[["missing_sex", "bad_area", "nonstandard_lab", "duplicates"]].mean()
    m.index = pd.PeriodIndex(m.index, freq="M").to_timestamp()
    fig, ax = plt.subplots(figsize=(8, 3.2))
    for col, color, label in [("nonstandard_lab", BLUE, "Non-standard lab code"),
                              ("missing_sex", ORANGE, "Missing sex"),
                              ("bad_area", AQUA, "Missing/invalid area")]:
        s = 100 * m[col].rolling(3, min_periods=1).mean()
        ax.plot(s.index, s.values, color=color, label=label)
        ax.text(s.index[-1], s.values[-1], f"  {label}", color=INK, fontsize=7.5, va="center")
    ax.set_ylabel("% of records (3-month avg)")
    ax.set_title("Case feed data quality over time")
    ax.set_xlim(m.index[0], m.index[-1] + pd.Timedelta(days=330))
    return _save(fig, "dq_monthly")


def fig_ears(area: str, syndrome: str) -> str:
    d = query("SELECT visit_date, visit_count FROM mart_syndromic_daily WHERE area_code = ? AND syndrome = ?",
              (area, syndrome))
    s = d.set_index(pd.to_datetime(d.visit_date)).visit_count.asfreq("D")
    r = ears(s).iloc[-90:]
    fig, ax = plt.subplots(figsize=(8, 3.2))
    ax.plot(r.index, r.observed, color=BLUE, label="Observed ED visits")
    ax.plot(r.index, r.c2_expected, color=INK2, linewidth=1.2, linestyle="--", label="EARS C2 baseline")
    al = r[r.c2_stat > C.SETTINGS.detection.ears_threshold]
    ax.scatter(al.index, al.observed, s=60, color=CRITICAL, edgecolor="white", linewidth=2, zorder=3,
               label="C2 alarm (> 3 SD)")
    ax.set_title(f"{syndrome} ED visits, {area}: last 90 days")
    ax.set_ylabel("Visits per day")
    ax.legend(loc="upper left", fontsize=8)
    return _save(fig, f"ears_{area}_{syndrome}")


def fig_changepoints(changepoints: pd.DataFrame) -> str:
    cases = query("SELECT disease, report_date FROM mart_cases WHERE report_date <= ?", (C.END_DATE,))
    cases["date"] = pd.to_datetime(cases.report_date)
    fig, axes = plt.subplots(3, 1, figsize=(8, 8))
    for ax, disease in zip(axes[:2], ["Pertussis", "Invasive Group A Streptococcal Disease"]):
        wk = cases[cases.disease == disease].set_index("date").resample("W-SUN").size()
        wk = wk[wk.index <= C.END_DATE]
        e = seasonal_expected(wk.values)
        ax.plot(wk.index, wk.values, color=BLUE, linewidth=1.2, label="Weekly cases")
        ax.plot(wk.index, e, color=INK2, linewidth=1, linestyle="--", label="Seasonal expectation")
        for r in changepoints[changepoints.signal == disease].itertuples():
            ax.axvline(pd.Timestamp(r.change_week), color=ORANGE, linewidth=1.5)
            ax.text(pd.Timestamp(r.change_week), ax.get_ylim()[1] * 0.92, f" x{r.ratio_to_previous}",
                    color=INK, fontsize=8)
        ax.set_title(f"{disease}: PELT changepoints (orange)")
        ax.set_ylabel("Cases per week")
        ax.legend(loc="upper left", fontsize=7.5)
    syn = query("SELECT visit_date, zone, SUM(visit_count) v, SUM(total_ed_visits) t FROM mart_syndromic_daily "
                "WHERE syndrome = 'GI' GROUP BY 1, 2")
    syn["date"] = pd.to_datetime(syn.visit_date)
    wk = syn.set_index("date").groupby("zone").resample("W-SUN")[["v", "t"]].sum()
    rate = (wk.v / wk.t).unstack(0).iloc[:-1]
    lr = np.exp(np.log(rate["Edmonton"] / rate.drop(columns="Edmonton").median(axis=1)))
    ax = axes[2]
    ax.plot(lr.index, lr.values, color=AQUA, linewidth=1.2, label="Edmonton GI share / median other zones")
    ax.axhline(1, color=INK2, linewidth=0.8)
    for r in changepoints[(changepoints.signal == "GI") & (changepoints.geography == "Edmonton")].itertuples():
        ax.axvline(pd.Timestamp(r.change_week), color=ORANGE, linewidth=1.5)
        ax.text(pd.Timestamp(r.change_week), ax.get_ylim()[1] * 0.97,
                f" x{r.ratio_to_previous}: sustained, one zone only - check coding change", color=INK, fontsize=8, va="top")
    ax.set_title("GI syndrome, Edmonton relative to other zones")
    ax.set_ylabel("Ratio")
    ax.legend(loc="lower left", fontsize=7.5)
    return _save(fig, "changepoints")


def fig_cluster(scan: pd.DataFrame) -> str:
    geo = query("SELECT * FROM stg_geography")
    row = scan.sort_values("p_value").iloc[0]
    cl_areas = set(row.areas.split(", "))
    cases = query("SELECT area_code, COUNT(*) n FROM mart_cases WHERE disease = ? AND report_date BETWEEN ? AND ? "
                  "GROUP BY 1", (row.disease, row.start, row.end))
    g = geo.merge(cases, on="area_code", how="left").fillna({"n": 0})
    fig, axes = plt.subplots(1, 2, figsize=(9, 4.6), gridspec_kw={"width_ratios": [1, 1.2]})
    for ax, sub, title in [(axes[0], g, "Alberta (local area centroids)"),
                           (axes[1], g[g.zone == "Calgary"], "Calgary zone")]:
        inside = sub.area_code.isin(cl_areas)
        ax.scatter(sub.centroid_lon[~inside], sub.centroid_lat[~inside], s=20 + 40 * sub.n[~inside],
                   color=BLUE, alpha=0.8, edgecolor="white", linewidth=2, label="Local area (size = cases)")
        ax.scatter(sub.centroid_lon[inside], sub.centroid_lat[inside], s=20 + 40 * sub.n[inside],
                   color=CRITICAL, edgecolor="white", linewidth=2, label="Most likely cluster")
        if title.startswith("Calgary"):
            for r in sub.itertuples():
                ax.annotate(f"{r.area_code} ({int(r.n)})", (r.centroid_lon, r.centroid_lat), xytext=(6, 6),
                            textcoords="offset points", fontsize=7.5, color=INK)
        ax.set_title(title)
        ax.set_xlabel("Longitude")
    axes[0].set_ylabel("Latitude")
    axes[1].legend(loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=2, fontsize=7.5)
    fig.suptitle(f"{row.disease}: cases {row.start} to {row.end}  |  O/E {row.obs_exp_ratio}, p = {row.p_value:.3f}",
                 fontsize=10, fontweight="bold", color=INK)
    return _save(fig, "stec_cluster")


def fig_rates(rates: pd.DataFrame, year: int) -> str:
    r = rates[rates.year == year]
    diseases = sorted(r.disease.unique())
    zones = list(C.ZONES)
    fig, axes = plt.subplots(1, len(diseases), figsize=(11, 3.4), sharey=True)
    for ax, dis in zip(axes, diseases):
        d = r[r.disease == dis].set_index("zone").reindex(zones)
        y = np.arange(len(zones))
        ax.hlines(y, d.asr_lcl, d.asr_ucl, color=BLUE, linewidth=2)
        ax.scatter(d.asr, y, s=40, color=BLUE, edgecolor="white", linewidth=2, zorder=3)
        short = {"Invasive Group A Streptococcal Disease": "Invasive GAS (iGAS)",
                 "Shiga toxin-producing E. coli": "STEC"}
        ax.set_title(short.get(dis, dis), fontsize=8.5)
        ax.set_yticks(y, zones)
        ax.set_xlabel("per 100,000")
        ax.set_xlim(left=0)
        ax.grid(axis="y", visible=False)
    fig.suptitle(f"Age-standardized incidence by zone, {year} (95% CI, Fay-Feuer)", fontsize=10,
                 fontweight="bold", color=INK)
    return _save(fig, f"rates_{year}")


# --------------------------------------------------------------------------- HTML
def _img(path: str) -> str:
    data = base64.b64encode(open(path, "rb").read()).decode()
    return f'<img src="data:image/png;base64,{data}" alt="">'


def _table(df: pd.DataFrame, cols=None, fmt=None) -> str:
    df = df[cols] if cols else df
    fmt = fmt or {}
    head = "".join(f"<th>{html.escape(str(c))}</th>" for c in df.columns)
    body = []
    for _, row in df.iterrows():
        cells = []
        for c in df.columns:
            v = row[c]
            if pd.isna(v):
                txt = ""
            elif c in fmt:
                txt = fmt[c](v)
            else:
                txt = str(v)
            cls = f' class="s-{str(v).lower()}"' if c in ("status", "severity") else ""
            cells.append(f"<td{cls}>{html.escape(txt)}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>"


CSS = """
body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;color:#191919;max-width:1100px;margin:32px auto;padding:0 20px;line-height:1.45}
h1{font-size:24px;margin-bottom:2px} h2{font-size:18px;margin-top:36px;border-bottom:1px solid #e6e6e6;padding-bottom:4px}
.sub{color:#666;margin-top:0} .banner{background:#fff6e0;border:1px solid #fbb315;padding:8px 12px;border-radius:6px;font-size:13px}
.kpis{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0} .kpi{border:1px solid #e6e6e6;border-radius:8px;padding:10px 14px;min-width:150px}
.kpi b{display:block;font-size:22px} .kpi span{color:#666;font-size:12px}
table{border-collapse:collapse;font-size:12px;margin:8px 0;width:100%} th,td{border-bottom:1px solid #eee;padding:4px 6px;text-align:left;vertical-align:top}
th{background:#f7f7f7} img{max-width:100%;margin:8px 0}
td.s-fail,td.s-high{color:#dc3c3d;font-weight:600} td.s-fail:before,td.s-high:before{content:"\\25B2 "}
td.s-warn,td.s-medium{color:#9a6a00;font-weight:600} td.s-warn:before,td.s-medium:before{content:"\\25CF "}
td.s-pass{color:#0a7a1e} td.s-pass:before{content:"\\2713 "} td.s-low,td.s-watch{color:#666}
.note{color:#666;font-size:12px}
"""


def build_report(run_id: str, dq_results, scorecard, monthly, det: dict, rates: pd.DataFrame) -> str:
    alerts, cps, scan, hlm = det["alerts"], det["changepoints"], det["scan"], det["hlm"]
    top_ears = alerts[(alerts.method == "EARS C2")].sort_values("statistic", ascending=False).iloc[0]
    figs = {
        "dq_rules": fig_dq_rules(dq_results),
        "dq_monthly": fig_dq_monthly(monthly),
        "ears": fig_ears(top_ears.geography, top_ears.signal),
        "cps": fig_changepoints(cps),
        "cluster": fig_cluster(scan),
        "rates": fig_rates(rates, int(C.END_DATE[:4]) - 1),
    }
    n_high = int((alerts.severity == "high").sum())
    case_rows = query("SELECT COUNT(*) n FROM raw_cases").n[0]
    kept = query("SELECT COUNT(*) n FROM mart_cases").n[0]
    pr = rates[rates.year == int(C.END_DATE[:4]) - 1].copy()
    from .rates import suppress
    pr_pub = suppress(pr, "cases", dependent=("crude_rate", "asr", "asr_lcl", "asr_ucl"))
    f1 = lambda v: f"{v:,.1f}"  # noqa: E731
    calib = det["calibration"]

    body = f"""
<h1>Public Health Surveillance &amp; Data Quality Bulletin</h1>
<p class="sub">As of {C.END_DATE} &middot; run {html.escape(run_id)} &middot; generated {datetime.now():%Y-%m-%d %H:%M}</p>
<p class="banner"><b>Demonstration only.</b> All records are synthetic and generated by this project; no real
person, case or facility is represented. Zone names follow Alberta's public health zones; local areas are fictional.</p>
<div class="kpis">
 <div class="kpi"><b>{n_high}</b><span>high-priority alerts</span></div>
 <div class="kpi"><b>{len(alerts)}</b><span>alerts in total</span></div>
 <div class="kpi"><b>{(dq_results.status == 'FAIL').sum()} / {len(dq_results)}</b><span>DQ rules failing</span></div>
 <div class="kpi"><b>{kept:,} / {case_rows:,}</b><span>case records analysis-ready</span></div>
</div>

<h2>1. Alerts requiring review</h2>
<p>Ranked by severity. A <i>caveat</i> means the signal depends on a known data issue and should be verified before escalation.</p>
{_table(alerts, ["severity", "stream", "method", "signal", "geography", "period_start", "period_end", "observed",
                 "expected", "statistic", "p_value", "caveat", "interpretation"])}

<h2>2. Cluster detection (space-time permutation scan)</h2>
{_img(figs["cluster"])}
{_table(scan, ["disease", "areas", "start", "end", "days", "observed", "expected", "obs_exp_ratio", "p_value"])}
<p class="note">Most likely cluster per disease over the last {C.SETTINGS.detection.scan_study_days} days; cylinders up to
{C.SETTINGS.detection.scan_max_days} days and {C.SETTINGS.detection.scan_max_neighbours + 1} areas; {C.SETTINGS.detection.scan_replications}
Monte Carlo replications.</p>

<h2>3. Syndromic surveillance (EARS)</h2>
{_img(figs["ears"])}
<p>EARS false-alarm calibration on 2023-2025 data (alarms per area-syndrome-day). The Poisson sigma floor is used in production.</p>
{_table(calib)}

<h2>4. Changepoints and trend shifts</h2>
{_img(figs["cps"])}
{_table(cps)}

<h2>5. Historical limits (current month vs. same season in previous years)</h2>
{_table(hlm, ["disease", "period", "observed", "baseline_mean", "ratio", "upper_limit", "alarm"],
        {"baseline_mean": f1, "ratio": lambda v: f"{v:.2f}", "upper_limit": lambda v: f"{v:.2f}"})}

<h2>6. Data quality</h2>
{_img(figs["dq_rules"])}
{_table(dq_results, ["rule_id", "dataset", "dimension", "severity", "description", "failed", "total", "fail_rate",
                     "status", "action"], {"fail_rate": lambda v: f"{100 * v:.3f}%"})}
<h3>Scorecard (severity-weighted pass rate)</h3>
{_table(scorecard, None, {"weighted_pass_rate": lambda v: f"{100 * v:.2f}%"})}
{_img(figs["dq_monthly"])}

<h2>7. Incidence rates, {int(C.END_DATE[:4]) - 1} (publication view with small-cell suppression)</h2>
{_img(figs["rates"])}
{_table(pr_pub, ["zone", "disease", "cases", "population", "crude_rate", "asr", "asr_lcl", "asr_ucl"],
        {"crude_rate": f1, "asr": f1, "asr_lcl": f1, "asr_ucl": f1, "population": lambda v: f"{int(v):,}"})}
<p class="note">Counts of 1-{C.SUPPRESS_BELOW - 1} and rates derived from them are suppressed. Age-standardized to the
Alberta-shaped standard population in config.AGE_SHARE.</p>
"""
    C.REPORTS.mkdir(parents=True, exist_ok=True)
    out = C.REPORTS / "surveillance_bulletin.html"
    out.write_text(f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>Surveillance & DQ Bulletin"
                   f"</title><style>{CSS}</style></head><body>{body}</body></html>")
    return str(out)
