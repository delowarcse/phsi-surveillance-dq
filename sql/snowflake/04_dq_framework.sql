-- =====================================================================
-- Data quality framework in Snowflake: a rule catalogue (data, not code)
-- and a stored procedure that executes every active rule and logs results.
-- Mirrors src/phsi/dq.py so checks run where the data lives.
-- =====================================================================
USE SCHEMA PHSI.DQ;

CREATE TABLE IF NOT EXISTS DQ_RULE_CATALOG (
  RULE_ID STRING PRIMARY KEY, DATASET STRING, DIMENSION STRING, SEVERITY STRING, DESCRIPTION STRING,
  WARN_AT FLOAT, FAIL_AT FLOAT, ACTION STRING, OWNER STRING, ACTIVE BOOLEAN DEFAULT TRUE,
  CHECK_SQL STRING   -- must return exactly one row: (FAILED, TOTAL)
);

CREATE TABLE IF NOT EXISTS DQ_RESULTS (
  RUN_ID STRING, RAN_AT TIMESTAMP_LTZ, RULE_ID STRING, DATASET STRING, DIMENSION STRING, SEVERITY STRING,
  FAILED NUMBER, TOTAL NUMBER, FAIL_RATE FLOAT, STATUS STRING
);

MERGE INTO DQ_RULE_CATALOG t USING (
  SELECT * FROM VALUES
  ('CASE-C02','cases','Completeness','critical','Area of residence is recorded',0.002,0.01,'Quarantine; request residence','Data Mgmt & QA',
   'SELECT COUNT_IF(DQ_MISSING_AREA), COUNT(*) FROM PHSI.STAGING.STG_CASES WHERE NOT DQ_EXACT_DUPLICATE'),
  ('CASE-V01','cases','Validity','critical','Area code exists in reference geography',0.0,0.005,'Quarantine; check geocoding','Data Mgmt & QA',
   'SELECT COUNT_IF(DQ_INVALID_AREA), COUNT_IF(NOT DQ_MISSING_AREA) FROM PHSI.STAGING.STG_CASES WHERE NOT DQ_EXACT_DUPLICATE'),
  ('CASE-K01','cases','Consistency','major','Onset date on or before report date',0.002,0.01,'Null onset; flag to investigator','Data Mgmt & QA',
   'SELECT COUNT_IF(DQ_ONSET_AFTER_REPORT), COUNT_IF(REPORT_DATE IS NOT NULL) FROM PHSI.STAGING.STG_CASES WHERE NOT DQ_EXACT_DUPLICATE'),
  ('CASE-U01','cases','Uniqueness','major','Case ID is unique',0.0,0.005,'Keep first loaded record','Data Mgmt & QA',
   'SELECT COUNT_IF(DQ_EXACT_DUPLICATE), COUNT(*) FROM PHSI.STAGING.STG_CASES'),
  ('CASE-U02','cases','Uniqueness','major','No repeat episode within 30 days',0.002,0.01,'Exclude later record','Data Mgmt & QA',
   'SELECT COUNT_IF(DQ_EPISODE_DUPLICATE), COUNT(*) FROM PHSI.STAGING.STG_CASES WHERE NOT DQ_EXACT_DUPLICATE'),
  ('SYN-T01','ed_syndromic','Timeliness','critical','Facilities reported for the as-of date',0.0,0.05,'Suppress alerts; escalate latency','Data Mgmt & QA',
   'SELECT COUNT_IF(s.FACILITY_ID IS NULL), COUNT(*) FROM PHSI.STAGING.STG_SYNDROMIC_EXPECTED e
      LEFT JOIN (SELECT DISTINCT VISIT_DATE, FACILITY_ID, SYNDROME FROM PHSI.STAGING.STG_SYNDROMIC) s
        ON s.VISIT_DATE = e.VISIT_DATE AND s.FACILITY_ID = e.FACILITY_ID AND s.SYNDROME = e.SYNDROME
     WHERE e.VISIT_DATE = (SELECT AS_OF_DATE FROM PHSI.STAGING.ETL_PARAMS)'),
  ('SYN-K01','ed_syndromic','Consistency','major','Syndrome count <= total ED visits',0.0,0.001,'Exclude row; notify interface team','Data Mgmt & QA',
   'SELECT COUNT_IF(DQ_COUNT_EXCEEDS_TOTAL), COUNT(*) FROM PHSI.STAGING.STG_SYNDROMIC')
  AS v(RULE_ID, DATASET, DIMENSION, SEVERITY, DESCRIPTION, WARN_AT, FAIL_AT, ACTION, OWNER, CHECK_SQL)
) s ON t.RULE_ID = s.RULE_ID
WHEN MATCHED THEN UPDATE SET CHECK_SQL = s.CHECK_SQL, WARN_AT = s.WARN_AT, FAIL_AT = s.FAIL_AT
WHEN NOT MATCHED THEN INSERT (RULE_ID, DATASET, DIMENSION, SEVERITY, DESCRIPTION, WARN_AT, FAIL_AT, ACTION, OWNER, CHECK_SQL)
  VALUES (s.RULE_ID, s.DATASET, s.DIMENSION, s.SEVERITY, s.DESCRIPTION, s.WARN_AT, s.FAIL_AT, s.ACTION, s.OWNER, s.CHECK_SQL);
-- (the full 22-rule catalogue is generated from src/phsi/dq.py RULES)

CREATE OR REPLACE PROCEDURE SP_RUN_DQ(RUN_ID STRING)
RETURNS STRING
LANGUAGE SQL
AS
$$
DECLARE
  c CURSOR FOR SELECT RULE_ID, DATASET, DIMENSION, SEVERITY, WARN_AT, FAIL_AT, CHECK_SQL
               FROM DQ_RULE_CATALOG WHERE ACTIVE;
  failed NUMBER; total NUMBER; rate FLOAT; status STRING; n_fail NUMBER DEFAULT 0;
  rs RESULTSET;
BEGIN
  FOR r IN c DO
    rs := (EXECUTE IMMEDIATE r.CHECK_SQL);
    LET c2 CURSOR FOR rs;
    OPEN c2;
    FETCH c2 INTO failed, total;
    CLOSE c2;
    rate := IFF(total > 0, failed / total, 0);
    status := CASE WHEN rate <= r.WARN_AT THEN 'PASS' WHEN rate <= r.FAIL_AT THEN 'WARN' ELSE 'FAIL' END;
    IF (status = 'FAIL') THEN n_fail := n_fail + 1; END IF;
    INSERT INTO DQ_RESULTS VALUES (:RUN_ID, CURRENT_TIMESTAMP(), r.RULE_ID, r.DATASET, r.DIMENSION, r.SEVERITY,
                                   :failed, :total, :rate, :status);
  END FOR;
  RETURN n_fail || ' rule(s) failed';
END;
$$;

-- Dimension scorecard (severity-weighted pass rate) for the latest run
CREATE OR REPLACE VIEW V_DQ_SCORECARD AS
SELECT DATASET, DIMENSION, COUNT(*) AS RULES,
       SUM((1 - FAIL_RATE) * DECODE(SEVERITY, 'critical', 3, 'major', 2, 1)) /
       SUM(DECODE(SEVERITY, 'critical', 3, 'major', 2, 1))                   AS WEIGHTED_PASS_RATE,
       COUNT_IF(STATUS = 'FAIL') AS FAILS, COUNT_IF(STATUS = 'WARN') AS WARNS
FROM DQ_RESULTS
WHERE RUN_ID = (SELECT MAX_BY(RUN_ID, RAN_AT) FROM DQ_RESULTS)
GROUP BY ALL;

-- Optional: Snowflake native Data Metric Functions on key columns
-- ALTER TABLE PHSI.STAGING.STG_CASES SET DATA_METRIC_SCHEDULE = 'USING CRON 0 6 * * * America/Edmonton';
-- ALTER TABLE PHSI.STAGING.STG_CASES ADD DATA METRIC FUNCTION SNOWFLAKE.CORE.NULL_COUNT ON (AREA_CODE);
-- ALTER TABLE PHSI.STAGING.STG_CASES ADD DATA METRIC FUNCTION SNOWFLAKE.CORE.DUPLICATE_COUNT ON (CASE_ID);
