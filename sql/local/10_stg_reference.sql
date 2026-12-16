-- Staging: geography and population (typed, validated against reference data).
-- Layering mirrors the Snowflake design: RAW (as landed) -> STG (typed, flagged) -> MART (analysis ready).

DROP TABLE IF EXISTS stg_geography;
CREATE TABLE stg_geography AS
SELECT
    TRIM(area_code)                AS area_code,
    TRIM(area_name)                AS area_name,
    TRIM(zone)                     AS zone,
    CAST(centroid_lat AS REAL)     AS centroid_lat,
    CAST(centroid_lon AS REAL)     AS centroid_lon
FROM raw_geography;

DROP TABLE IF EXISTS stg_population;
CREATE TABLE stg_population AS
SELECT
    CAST(p.year AS INTEGER)        AS year,
    TRIM(p.area_code)              AS area_code,
    g.zone                         AS zone,
    TRIM(p.age_group)              AS age_group,
    TRIM(p.sex)                    AS sex,
    CAST(p.population AS INTEGER)  AS population
FROM raw_population p
JOIN stg_geography g ON g.area_code = TRIM(p.area_code);

CREATE INDEX IF NOT EXISTS ix_stg_population ON stg_population (year, area_code);
