"""Generate synthetic, Alberta-shaped surveillance source extracts.

Produces four "source system" extracts in data/raw/ as they might land from
upstream feeds (everything as text, with realistic defects):

* geography.csv      - local areas, zone, centroid coordinates
* population.csv     - population by year x area x age group x sex
* cases.csv          - line list of notifiable disease cases (contains PHN)
* ed_syndromic.csv   - daily ED visit counts by facility x syndrome

Known epidemiological signals and data quality defects are planted on purpose
and written to _ground_truth.json so the detectors and DQ rules can be tested.
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from . import config as C


def _geography(rng: np.random.Generator) -> pd.DataFrame:
    rows = []
    for zone, (zone_pop, anchors) in C.ZONES.items():
        code = C.ZONE_CODES[zone]
        n = len(anchors)
        shares = rng.dirichlet([8.0] * n)
        metro = len(set(anchors)) == 1
        for i, (lat, lon) in enumerate(anchors):
            if metro:  # spread metro areas around the city centre in a ring
                ang = 2 * math.pi * i / n
                r = 0.06 + 0.06 * (i % 2)
                lat, lon = lat + r * math.sin(ang), lon + 1.5 * r * math.cos(ang)
            else:
                lat, lon = lat + rng.normal(0, 0.03), lon + rng.normal(0, 0.03)
            rows.append({
                "area_code": f"{code}-{i + 1:02d}",
                "area_name": f"{zone} Local Area {i + 1:02d}",
                "zone": zone,
                "centroid_lat": round(lat, 4),
                "centroid_lon": round(lon, 4),
                "pop_2022": int(zone_pop * shares[i]),
            })
    return pd.DataFrame(rows)


def _population(geo: pd.DataFrame) -> pd.DataFrame:
    start, end = int(C.START_DATE[:4]), int(C.END_DATE[:4])
    rows = []
    for year in range(start, end + 1):
        growth = (1 + C.ANNUAL_GROWTH) ** (year - start)
        for _, g in geo.iterrows():
            for ag, share in zip(C.AGE_GROUPS, C.AGE_SHARE):
                for sex in ("F", "M"):
                    rows.append({
                        "year": year, "area_code": g.area_code, "age_group": ag, "sex": sex,
                        "population": int(round(g.pop_2022 * growth * share * 0.5)),
                    })
    return pd.DataFrame(rows)


def _seasonal(dates: pd.DatetimeIndex, amp: float, peak_month: int) -> np.ndarray:
    peak_doy = 30.4 * (peak_month - 1) + 15
    return 1 + amp * np.cos(2 * np.pi * (dates.day_of_year.values - peak_doy) / 365.25)


def _area_pop_matrix(dates, geo, pop) -> np.ndarray:
    """Total population for each (day, area)."""
    tot = pop.groupby(["year", "area_code"]).population.sum().unstack()[geo.area_code]
    return tot.loc[dates.year].values.astype(float)


def _cases(rng, dates, geo, pop, truth) -> pd.DataFrame:
    areas = geo.area_code.values
    pop_da = _area_pop_matrix(dates, geo, pop)
    frames = []
    for d in C.DISEASES:
        mult = np.ones(len(dates))
        if d.name == "Pertussis":  # province-wide surge: a true level shift
            m = (dates >= "2024-04-01") & (dates <= "2025-05-31")
            mult[m] = 6.0
            truth["signals"]["pertussis_surge"] = {"start": "2024-04-01", "end": "2025-05-31", "rate_ratio": 6.0}
        if d.name.startswith("Invasive Group A"):
            m = (dates >= "2022-11-01") & (dates <= "2023-04-30")
            mult[m] = 2.5
            truth["signals"]["igas_surge"] = {"start": "2022-11-01", "end": "2023-04-30", "rate_ratio": 2.5}
        lam = pop_da * d.rate_per_100k / 1e5 / 365.25
        lam *= (_seasonal(dates, d.season_amp, d.peak_month) * mult)[:, None]
        if d.name == "Shiga toxin-producing E. coli":  # ongoing local cluster
            cl_areas, cl_start = ["CAL-03", "CAL-04"], "2026-11-08"
            m = dates >= cl_start
            for a in cl_areas:
                lam[m, list(areas).index(a)] += 0.30
            truth["signals"]["stec_cluster"] = {"areas": cl_areas, "start": cl_start, "end": C.END_DATE}
        counts = rng.poisson(lam)
        di, ai = np.nonzero(counts)
        reps = counts[di, ai]
        di, ai = np.repeat(di, reps), np.repeat(ai, reps)
        n = len(di)
        age_p = np.array(C.AGE_SHARE) * np.array(d.age_rr)
        age_idx = rng.choice(len(C.AGE_GROUPS), size=n, p=age_p / age_p.sum())
        lo = np.array([C.AGE_BOUNDS[a][0] for a in C.AGE_GROUPS])[age_idx]
        hi = np.array([C.AGE_BOUNDS[a][1] for a in C.AGE_GROUPS])[age_idx]
        report = dates[di]
        onset = report - pd.to_timedelta(1 + rng.gamma(2.0, 2.5, n).astype(int), unit="D")
        frames.append(pd.DataFrame({
            "disease": d.name,
            "report_date": report.strftime("%Y-%m-%d"),
            "onset_date": onset.strftime("%Y-%m-%d"),
            "age_years": rng.integers(lo, hi + 1).astype(str),
            "sex": rng.choice(["F", "M"], n),
            "area_code": areas[ai],
            "lab_confirmed": rng.choice(["Y", "N"], n, p=[0.92, 0.08]),
            "source_system": rng.choice(["LAB_FEED", "CLINICIAN_REPORT"], n, p=[0.8, 0.2]),
        }))
    df = pd.concat(frames, ignore_index=True)
    df = df.sample(frac=1.0, random_state=int(rng.integers(1e9))).reset_index(drop=True)
    df.insert(0, "case_id", [f"C{1000000 + i}" for i in range(len(df))])
    phn = rng.choice(np.arange(100_000_000, 999_999_999), size=len(df), replace=False)
    df.insert(1, "phn", phn.astype(str))
    return _inject_case_defects(rng, df, truth)


def _inject_case_defects(rng, df, truth) -> pd.DataFrame:
    """Plant defects in disjoint row blocks so expected counts are exact."""
    n = len(df)
    plan = [  # (defect, share of rows)
        ("missing_sex", 0.015), ("missing_area", 0.008), ("invalid_area", 0.003),
        ("missing_age", 0.010), ("age_out_of_range", 0.002), ("onset_after_report", 0.005),
        ("future_report", 0.001), ("unparseable_date", 0.001), ("lab_nonstandard", 0.020),
        ("disease_format", 0.030), ("late_report", 0.005),
    ]
    idx = rng.permutation(n)
    pos, defects = 0, {}
    end = pd.Timestamp(C.END_DATE)
    for name, share in plan:
        k = int(round(n * share))
        rows = idx[pos:pos + k]
        pos += k
        defects[name] = k
        if name == "missing_sex":
            df.loc[rows, "sex"] = ""
        elif name == "missing_area":
            df.loc[rows, "area_code"] = ""
        elif name == "invalid_area":
            df.loc[rows, "area_code"] = "ZZZ-99"
        elif name == "missing_age":
            df.loc[rows, "age_years"] = ""
        elif name == "age_out_of_range":
            df.loc[rows, "age_years"] = rng.choice(["130", "-3", "999"], k)
        elif name == "onset_after_report":
            rep = pd.to_datetime(df.loc[rows, "report_date"])
            df.loc[rows, "onset_date"] = (rep + pd.to_timedelta(rng.integers(3, 20, k), unit="D")).dt.strftime("%Y-%m-%d").values
        elif name == "future_report":
            fut = end + pd.to_timedelta(rng.integers(30, 200, k), unit="D")
            df.loc[rows, "report_date"] = fut.strftime("%Y-%m-%d")
            df.loc[rows, "onset_date"] = (fut - pd.Timedelta(days=3)).strftime("%Y-%m-%d")
        elif name == "unparseable_date":
            df.loc[rows, "report_date"] = rng.choice(["31/02/2025", "2025-13-45", "N/A"], k)
        elif name == "lab_nonstandard":
            df.loc[rows, "lab_confirmed"] = rng.choice(["yes", "1", "Positive", "n"], k)
        elif name == "disease_format":
            df.loc[rows, "disease"] = [rng.choice([s.upper(), s.lower(), s + " "]) for s in df.loc[rows, "disease"]]
        elif name == "late_report":
            rep = pd.to_datetime(df.loc[rows, "report_date"])
            df.loc[rows, "onset_date"] = (rep - pd.to_timedelta(rng.integers(45, 120, k), unit="D")).dt.strftime("%Y-%m-%d").values
    clean = idx[pos:]
    # exact duplicate rows (re-sent by the source) and duplicate episodes (same person, new case_id)
    k_exact, k_episode = int(n * 0.008), int(n * 0.004)
    exact = df.loc[clean[:k_exact]].copy()
    episode = df.loc[clean[k_exact:k_exact + k_episode]].copy()
    episode["case_id"] = [f"C{9000000 + i}" for i in range(k_episode)]
    episode["report_date"] = (pd.to_datetime(episode.report_date) + pd.to_timedelta(rng.integers(1, 10, k_episode), unit="D")).dt.strftime("%Y-%m-%d")
    defects["exact_duplicate"], defects["episode_duplicate"] = k_exact, k_episode
    truth["case_defects"] = defects
    out = pd.concat([df, exact, episode], ignore_index=True)
    return out.sample(frac=1.0, random_state=int(rng.integers(1e9))).reset_index(drop=True)


def _syndromic(rng, dates, geo, pop, truth) -> pd.DataFrame:
    areas = geo.area_code.values
    pop_da = _area_pop_matrix(dates, geo, pop)
    dow = np.array([1.10, 1.02, 1.00, 0.98, 0.98, 0.95, 0.97])[dates.day_of_week]
    total = rng.poisson(pop_da * C.ED_VISITS_PER_PERSON_DAY * dow[:, None])
    frames = []
    for syn, (share, amp, peak) in C.SYNDROMES.items():
        p = np.clip(share * _seasonal(dates, amp, peak)[:, None] * np.ones((1, len(areas))), 0, 0.9)
        if syn == "ILI":  # local spike in the most recent days
            m = dates > pd.Timestamp(C.END_DATE) - pd.Timedelta(days=5)
            p[np.ix_(m, [list(areas).index("NOR-02")])] *= 2.5
            truth["signals"]["ili_spike"] = {"area": "NOR-02", "start": str((pd.Timestamp(C.END_DATE) - pd.Timedelta(days=4)).date())}
        if syn == "GI":  # artefact: new triage coding at Edmonton facilities
            m = dates >= "2025-09-01"
            edm = [i for i, a in enumerate(areas) if a.startswith("EDM")]
            p[np.ix_(m, edm)] *= 1.6
            truth["signals"]["gi_coding_change"] = {"zone": "Edmonton", "start": "2025-09-01", "rate_ratio": 1.6}
        cnt = rng.binomial(total, p)
        frames.append(pd.DataFrame({
            "visit_date": np.repeat(dates.strftime("%Y-%m-%d"), len(areas)),
            "facility_id": np.tile([f"FAC-{a}" for a in areas], len(dates)),
            "area_code": np.tile(areas, len(dates)),
            "syndrome": syn,
            "visit_count": cnt.ravel(),
            "total_ed_visits": total.ravel(),
        }))
    df = pd.concat(frames, ignore_index=True)
    # completeness: a week-long outage at one facility, and South zone 2 days late
    outage = (df.facility_id == "FAC-CEN-03") & df.visit_date.between("2026-06-10", "2026-06-16")
    late_cut = str((pd.Timestamp(C.END_DATE) - pd.Timedelta(days=1)).date())
    late = df.area_code.str.startswith("SOU") & (df.visit_date >= late_cut)
    truth["syndromic_defects"] = {"outage_rows": int(outage.sum()), "late_rows": int(late.sum())}
    df = df[~(outage | late)].reset_index(drop=True)
    bad = rng.choice(len(df), 13, replace=False)
    df.loc[bad[:5], "visit_count"] = -1
    df.loc[bad[5:], "visit_count"] = df.loc[bad[5:], "total_ed_visits"] + 5
    dups = df.sample(20, random_state=int(rng.integers(1e9)))
    truth["syndromic_defects"].update({"negative_count": 5, "count_exceeds_total": 8, "duplicate_rows": 20})
    return pd.concat([df, dups], ignore_index=True)


def generate(out_dir=C.DATA_RAW, seed: int = C.SEED) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    dates = pd.date_range(C.START_DATE, C.END_DATE, freq="D")
    truth: dict = {"signals": {}, "seed": seed, "start": C.START_DATE, "end": C.END_DATE}
    geo = _geography(rng)
    pop = _population(geo)
    cases = _cases(rng, dates, geo, pop, truth)
    syn = _syndromic(rng, dates, geo, pop, truth)
    geo.drop(columns="pop_2022").to_csv(out_dir / "geography.csv", index=False)
    pop.to_csv(out_dir / "population.csv", index=False)
    cases.to_csv(out_dir / "cases.csv", index=False)
    syn.to_csv(out_dir / "ed_syndromic.csv", index=False)
    truth["rows"] = {"geography": len(geo), "population": len(pop), "cases": len(cases), "ed_syndromic": len(syn)}
    (out_dir / "_ground_truth.json").write_text(json.dumps(truth, indent=2))
    return truth


if __name__ == "__main__":
    print(json.dumps(generate(), indent=2))
