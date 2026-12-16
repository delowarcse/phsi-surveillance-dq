-- Staging: notifiable disease line list.
-- Every record is kept; types are cast, labels standardized against reference
-- tables, and one flag column is added per data quality rule. Exclusion
-- decisions are made once, here, so every downstream product uses the same logic.

DROP TABLE IF EXISTS stg_cases;
CREATE TABLE stg_cases AS
WITH typed AS (
    SELECT
        r._row_num,
        r._load_id,
        TRIM(r.case_id)                                         AS case_id,
        r.phn_hash,
        r.disease                                               AS disease_raw,   -- untrimmed, as received
        d.disease_name                                          AS disease,
        CASE WHEN date(r.report_date) = r.report_date THEN r.report_date END AS report_date,
        CASE WHEN date(r.onset_date)  = r.onset_date  THEN r.onset_date  END AS onset_date,
        CASE WHEN r.age_years GLOB '[0-9]*' AND r.age_years NOT GLOB '*[^0-9]*'
             THEN CAST(r.age_years AS INTEGER) END              AS age_num,
        NULLIF(TRIM(r.age_years), '')                           AS age_raw,
        CASE UPPER(TRIM(r.sex)) WHEN 'F' THEN 'F' WHEN 'M' THEN 'M' END AS sex,
        NULLIF(TRIM(r.area_code), '')                           AS area_code_raw,
        g.area_code                                             AS area_code,
        g.zone                                                  AS zone,
        TRIM(r.lab_confirmed)                                   AS lab_raw,
        CASE WHEN UPPER(TRIM(r.lab_confirmed)) IN ('Y', 'YES', '1', 'POSITIVE') THEN 'Y'
             WHEN UPPER(TRIM(r.lab_confirmed)) IN ('N', 'NO', '0', 'NEGATIVE') THEN 'N' END AS lab_confirmed,
        TRIM(r.source_system)                                   AS source_system
    FROM raw_cases r
    LEFT JOIN ref_disease  d ON UPPER(TRIM(r.disease)) = UPPER(d.disease_name)
    LEFT JOIN stg_geography g ON g.area_code = TRIM(r.area_code)
),
ranked AS (
    SELECT t.*,
           ROW_NUMBER() OVER (PARTITION BY case_id ORDER BY _row_num) AS case_id_rank
    FROM typed t
),
episodes AS (   -- probable duplicate episode: same person + disease reported again within 30 days
    SELECT r.*,
           LAG(report_date) OVER (PARTITION BY phn_hash, disease ORDER BY report_date, case_id) AS prev_report_date
    FROM ranked r
    WHERE case_id_rank = 1
)
SELECT
    r._row_num, r._load_id, r.case_id, r.phn_hash, r.disease_raw, r.disease,
    r.report_date,
    CASE WHEN r.onset_date <= r.report_date THEN r.onset_date END       AS onset_date,   -- repaired
    CASE WHEN r.age_num BETWEEN 0 AND 120 THEN r.age_num END            AS age_years,
    CASE
        WHEN r.age_num BETWEEN 0 AND 4    THEN '00-04'
        WHEN r.age_num BETWEEN 5 AND 14   THEN '05-14'
        WHEN r.age_num BETWEEN 15 AND 24  THEN '15-24'
        WHEN r.age_num BETWEEN 25 AND 44  THEN '25-44'
        WHEN r.age_num BETWEEN 45 AND 64  THEN '45-64'
        WHEN r.age_num BETWEEN 65 AND 120 THEN '65+'
        ELSE 'Unknown' END                                               AS age_group,
    COALESCE(r.sex, 'U')                                                 AS sex,
    r.area_code, r.zone, r.lab_confirmed, r.source_system,
    CAST(julianday(r.report_date) - julianday(r.onset_date) AS INTEGER) AS report_lag_days,
    -- ---- data quality flags (1 = rule failed) ----
    (r.sex IS NULL)                                                      AS dq_missing_sex,
    (r.area_code_raw IS NULL)                                            AS dq_missing_area,
    (r.area_code_raw IS NOT NULL AND r.area_code IS NULL)                AS dq_invalid_area,
    (r.age_raw IS NULL)                                                  AS dq_missing_age,
    (r.age_raw IS NOT NULL AND (r.age_num IS NULL OR r.age_num > 120))   AS dq_invalid_age,
    (r.disease IS NULL)                                                  AS dq_unknown_disease,
    (r.disease IS NOT NULL AND r.disease_raw <> r.disease)               AS dq_nonstandard_disease,
    (r.lab_raw NOT IN ('Y', 'N'))                                        AS dq_nonstandard_lab,
    (r.report_date IS NULL)                                              AS dq_bad_report_date,
    (r.report_date > (SELECT as_of_date FROM etl_params))                AS dq_future_report,
    (r.onset_date > r.report_date)                                       AS dq_onset_after_report,
    (julianday(r.report_date) - julianday(r.onset_date) > 30)            AS dq_late_report,
    (r.case_id_rank > 1)                                                 AS dq_exact_duplicate,
    (e.prev_report_date IS NOT NULL
        AND julianday(r.report_date) - julianday(e.prev_report_date) <= 30) AS dq_episode_duplicate
FROM ranked r
LEFT JOIN episodes e ON e._row_num = r._row_num;

-- Records that cannot be counted (cannot be placed in time, place or disease, or are duplicates).
ALTER TABLE stg_cases ADD COLUMN dq_exclude INTEGER;
UPDATE stg_cases SET dq_exclude = (
    dq_exact_duplicate = 1 OR COALESCE(dq_episode_duplicate, 0) = 1
    OR dq_bad_report_date = 1 OR COALESCE(dq_future_report, 0) = 1
    OR dq_missing_area = 1 OR dq_invalid_area = 1 OR dq_unknown_disease = 1
);

DROP TABLE IF EXISTS dq_quarantine_cases;
CREATE TABLE dq_quarantine_cases AS
SELECT case_id, _row_num, _load_id,
       TRIM(
         CASE WHEN dq_exact_duplicate = 1 THEN 'exact_duplicate ' ELSE '' END ||
         CASE WHEN dq_episode_duplicate = 1 THEN 'episode_duplicate ' ELSE '' END ||
         CASE WHEN dq_bad_report_date = 1 THEN 'bad_report_date ' ELSE '' END ||
         CASE WHEN dq_future_report = 1 THEN 'future_report_date ' ELSE '' END ||
         CASE WHEN dq_missing_area = 1 THEN 'missing_area ' ELSE '' END ||
         CASE WHEN dq_invalid_area = 1 THEN 'invalid_area ' ELSE '' END ||
         CASE WHEN dq_unknown_disease = 1 THEN 'unknown_disease' ELSE '' END
       ) AS reason
FROM stg_cases
WHERE dq_exclude = 1;
