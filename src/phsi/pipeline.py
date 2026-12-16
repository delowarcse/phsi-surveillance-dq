"""Command-line entry point.

    phsi all        # generate -> build warehouse -> DQ -> detect -> report -> export
    phsi generate   # synthetic source extracts only
    phsi build      # ingest + SQL transformations only
"""
from __future__ import annotations

import argparse
import json
import time

from . import alerts, config as C, dq, export, generate, rates, report, warehouse


def run_all(skip_generate: bool = False) -> dict:
    t0 = time.perf_counter()
    if not skip_generate or not (C.DATA_RAW / "cases.csv").exists():
        print("[1/6] Generating synthetic source extracts ...")
        generate.generate()
    print("[2/6] Ingesting (PHN pseudonymized) and running SQL transformations ...")
    run_id, counts = warehouse.build()
    print("[3/6] Running data quality rules and profiling ...")
    dq_results = dq.run_rules(run_id)
    score = dq.scorecard(dq_results)
    monthly = dq.monthly_case_quality()
    profile = dq.profile()
    print("[4/6] Detecting aberrations, changepoints and clusters ...")
    det = alerts.run_all(run_id, dq_results)
    annual = rates.annual_rates(warehouse.query("SELECT * FROM mart_case_annual_age"))
    print("[5/6] Building bulletin ...")
    bulletin = report.build_report(run_id, dq_results, score, monthly, det, annual)
    print("[6/6] Writing Tableau extracts ...")
    files = export.export_all(dq_results, score, monthly, profile, det, annual)
    summary = {
        "run_id": run_id,
        "seconds": round(time.perf_counter() - t0, 1),
        "rows": counts,
        "dq": dq_results.status.value_counts().to_dict(),
        "alerts": det["alerts"].severity.value_counts().to_dict(),
        "bulletin": bulletin,
        "extracts": len(files),
    }
    print(json.dumps(summary, indent=2, default=str))
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(prog="phsi", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["all", "generate", "build"])
    ap.add_argument("--skip-generate", action="store_true", help="reuse existing data/raw extracts")
    a = ap.parse_args()
    if a.command == "generate":
        print(json.dumps(generate.generate(), indent=2))
    elif a.command == "build":
        print(warehouse.build())
    else:
        run_all(skip_generate=a.skip_generate)


if __name__ == "__main__":
    main()
