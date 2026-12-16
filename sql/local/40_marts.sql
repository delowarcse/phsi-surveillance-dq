-- Marts: analysis-ready tables used by the detectors, reports and Tableau extracts.

DROP TABLE IF EXISTS mart_cases;
CREATE TABLE mart_cases AS
SELECT case_id, phn_hash, disease, report_date, onset_date, age_years, age_group, sex,
       area_code, zone, lab_confirmed, source_system, report_lag_days
FROM stg_cases
WHERE dq_exclude = 0;

DROP TABLE IF EXISTS mart_case_daily;
CREATE TABLE mart_case_daily AS
SELECT report_date, area_code, zone, disease, COUNT(*) AS case_count
FROM mart_cases
GROUP BY report_date, area_code, zone, disease;
CREATE INDEX IF NOT EXISTS ix_mart_case_daily ON mart_case_daily (disease, report_date);

DROP TABLE IF EXISTS mart_case_annual_age;
CREATE TABLE mart_case_annual_age AS
WITH cases AS (
    SELECT CAST(substr(report_date, 1, 4) AS INTEGER) AS year, zone, disease, age_group, COUNT(*) AS cases
    FROM mart_cases
    WHERE age_group <> 'Unknown'
    GROUP BY 1, 2, 3, 4
),
pop AS (
    SELECT year, zone, age_group, SUM(population) AS population
    FROM stg_population
    GROUP BY 1, 2, 3
)
SELECT p.year, p.zone, d.disease_name AS disease, p.age_group,
       COALESCE(c.cases, 0) AS cases, p.population
FROM pop p
CROSS JOIN ref_disease d
LEFT JOIN cases c
       ON c.year = p.year AND c.zone = p.zone AND c.age_group = p.age_group AND c.disease = d.disease_name;

DROP TABLE IF EXISTS mart_syndromic_daily;
CREATE TABLE mart_syndromic_daily AS
SELECT visit_date, facility_id, area_code, zone, syndrome, visit_count, total_ed_visits
FROM stg_syndromic
WHERE dq_exclude = 0;
CREATE INDEX IF NOT EXISTS ix_mart_syn ON mart_syndromic_daily (syndrome, area_code, visit_date);

DROP TABLE IF EXISTS mart_population_year;
CREATE TABLE mart_population_year AS
SELECT year, area_code, zone, age_group, sex, population FROM stg_population;
