-- Staging: daily ED syndromic counts by facility.

DROP TABLE IF EXISTS stg_syndromic;
CREATE TABLE stg_syndromic AS
WITH typed AS (
    SELECT
        r._row_num,
        CASE WHEN date(r.visit_date) = r.visit_date THEN r.visit_date END AS visit_date,
        TRIM(r.facility_id)               AS facility_id,
        g.area_code,
        g.zone,
        UPPER(TRIM(r.syndrome))           AS syndrome,
        CAST(r.visit_count AS INTEGER)    AS visit_count,
        CAST(r.total_ed_visits AS INTEGER) AS total_ed_visits,
        ROW_NUMBER() OVER (PARTITION BY r.visit_date, r.facility_id, r.syndrome ORDER BY r._row_num) AS rn
    FROM raw_ed_syndromic r
    LEFT JOIN stg_geography g ON g.area_code = TRIM(r.area_code)
)
SELECT t.*,
       (rn > 1)                              AS dq_duplicate,
       (visit_count < 0)                     AS dq_negative_count,
       (visit_count > total_ed_visits)       AS dq_count_exceeds_total,
       (area_code IS NULL)                   AS dq_invalid_area,
       (syndrome NOT IN (SELECT syndrome FROM ref_syndrome)) AS dq_unknown_syndrome
FROM typed t;

ALTER TABLE stg_syndromic ADD COLUMN dq_exclude INTEGER;
UPDATE stg_syndromic SET dq_exclude = (
    dq_duplicate = 1 OR dq_negative_count = 1 OR dq_count_exceeds_total = 1
    OR dq_invalid_area = 1 OR dq_unknown_syndrome = 1 OR visit_date IS NULL
);

-- Expected facility x day x syndrome grid, used to measure completeness and latency.
DROP TABLE IF EXISTS stg_syndromic_expected;
CREATE TABLE stg_syndromic_expected AS
WITH RECURSIVE days(d) AS (
    SELECT (SELECT start_date FROM etl_params)
    UNION ALL
    SELECT date(d, '+1 day') FROM days WHERE d < (SELECT as_of_date FROM etl_params)
)
SELECT days.d AS visit_date, 'FAC-' || g.area_code AS facility_id, g.area_code, g.zone, s.syndrome
FROM days
CROSS JOIN stg_geography g
CROSS JOIN ref_syndrome s;
