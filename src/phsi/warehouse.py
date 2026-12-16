"""Ingestion and SQL orchestration for the local warehouse.

Locally the warehouse is SQLite so the project runs anywhere; the same layered
design (RAW -> STG -> MART) is implemented for Snowflake in sql/snowflake/.

Privacy by design: the Personal Health Number (PHN) is replaced by a keyed
HMAC-SHA256 pseudonym *before* any row is written to the warehouse, so the
direct identifier never lands in RAW. The pseudonym still supports record
linkage and duplicate detection across loads.
"""
from __future__ import annotations

import hashlib
import hmac
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config as C

RAW_SOURCES = {
    "raw_geography": "geography.csv",
    "raw_population": "population.csv",
    "raw_cases": "cases.csv",
    "raw_ed_syndromic": "ed_syndromic.csv",
}


def connect(path: Path = C.WAREHOUSE) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def pseudonymize(value: str, key: str = C.PSEUDO_KEY) -> str:
    """Keyed one-way pseudonym. Same input + key -> same token; no key -> not reversible."""
    if value is None or str(value).strip() == "":
        return None
    return hmac.new(key.encode(), str(value).strip().encode(), hashlib.sha256).hexdigest()[:32]


def _log(conn, run_id: str, step: str, obj: str, rows: int, seconds: float) -> None:
    conn.execute(
        "INSERT INTO etl_run_log VALUES (?, ?, ?, ?, ?, ?)",
        (run_id, step, obj, rows, round(seconds, 3), datetime.now(timezone.utc).isoformat(timespec="seconds")),
    )


def init_meta(conn, run_id: str) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS etl_run_log (
            run_id TEXT, step TEXT, object TEXT, row_count INTEGER, seconds REAL, logged_at TEXT);
        DROP TABLE IF EXISTS etl_params;
        CREATE TABLE etl_params (run_id TEXT, start_date TEXT, as_of_date TEXT);
        """
    )
    conn.execute("INSERT INTO etl_params VALUES (?, ?, ?)", (run_id, C.START_DATE, C.END_DATE))
    ref_disease = pd.DataFrame([{
        "disease_name": d.name, "baseline_rate_per_100k": d.rate_per_100k,
        "notifiable": 1,
    } for d in C.DISEASES])
    ref_disease.to_sql("ref_disease", conn, if_exists="replace", index=False)
    pd.DataFrame({"syndrome": list(C.SYNDROMES)}).to_sql("ref_syndrome", conn, if_exists="replace", index=False)
    pd.DataFrame({"age_group": C.AGE_GROUPS, "standard_share": C.AGE_SHARE}).to_sql(
        "ref_age_group", conn, if_exists="replace", index=False)


def ingest(conn, run_id: str, raw_dir: Path = C.DATA_RAW) -> dict:
    """Land source extracts as-is (all text) with lineage columns."""
    counts = {}
    loaded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for table, fname in RAW_SOURCES.items():
        t0 = time.perf_counter()
        df = pd.read_csv(raw_dir / fname, dtype=str, keep_default_na=False)
        if "phn" in df.columns:
            df.insert(1, "phn_hash", df.pop("phn").map(pseudonymize))
        df["_row_num"] = range(1, len(df) + 1)
        df["_load_id"] = run_id
        df["_source_file"] = fname
        df["_loaded_at"] = loaded_at
        df.to_sql(table, conn, if_exists="replace", index=False, chunksize=50_000)
        counts[table] = len(df)
        _log(conn, run_id, "ingest", table, len(df), time.perf_counter() - t0)
    conn.commit()
    return counts


def run_sql(conn, run_id: str, sql_dir: Path = C.SQL_LOCAL) -> dict:
    """Execute transformation scripts in name order and log resulting row counts."""
    counts = {}
    for path in sorted(sql_dir.glob("*.sql")):
        t0 = time.perf_counter()
        before = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conn.executescript(path.read_text())
        created = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        sql_text = path.read_text().lower()
        for t in created:
            if f"create table {t}" in sql_text or (t not in before and t in sql_text):
                n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                counts[t] = n
                _log(conn, run_id, path.name, t, n, time.perf_counter() - t0)
    conn.commit()
    return counts


def build(raw_dir: Path = C.DATA_RAW, db_path: Path = C.WAREHOUSE) -> tuple[str, dict]:
    run_id = datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]
    conn = connect(db_path)
    try:
        init_meta(conn, run_id)
        counts = ingest(conn, run_id, raw_dir)
        counts.update(run_sql(conn, run_id))
    finally:
        conn.close()
    return run_id, counts


def query(sql: str, params=(), db_path: Path = C.WAREHOUSE) -> pd.DataFrame:
    conn = connect(db_path)
    try:
        return pd.read_sql_query(sql, conn, params=params)
    finally:
        conn.close()
