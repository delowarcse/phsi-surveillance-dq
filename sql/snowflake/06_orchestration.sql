-- =====================================================================
-- Daily orchestration with a Snowflake task graph:
--   new raw rows (stream) -> staging -> analytics -> DQ rules
-- The Python detection job (cluster/changepoint/EARS) runs after T_DQ,
-- e.g. as a Snowpark container / scheduled job, and writes ANALYTICS.ALERTS.
-- =====================================================================
USE ROLE PHSI_ENGINEER;
USE SCHEMA PHSI.RAW;

CREATE OR REPLACE TASK T_STAGING
  WAREHOUSE = PHSI_WH
  SCHEDULE = 'USING CRON 0 5 * * * America/Edmonton'
  WHEN SYSTEM$STREAM_HAS_DATA('PHSI.RAW.RAW_CASES_STREAM') OR SYSTEM$STREAM_HAS_DATA('PHSI.RAW.RAW_ED_SYNDROMIC_STREAM')
AS
  EXECUTE IMMEDIATE FROM @PHSI.RAW.STG_LANDING/sql/02_staging.sql;   -- versioned SQL kept in the repo / stage

CREATE OR REPLACE TASK T_ANALYTICS
  WAREHOUSE = PHSI_WH
  AFTER T_STAGING
AS
  EXECUTE IMMEDIATE FROM @PHSI.RAW.STG_LANDING/sql/03_analytics.sql;

CREATE OR REPLACE TASK T_DQ
  WAREHOUSE = PHSI_WH
  AFTER T_ANALYTICS
AS
  CALL PHSI.DQ.SP_RUN_DQ(TO_VARCHAR(CURRENT_TIMESTAMP(), 'YYYYMMDDHH24MISS'));

-- Consume the streams (a DML read advances the offset) and keep a load audit trail
CREATE TABLE IF NOT EXISTS PHSI.RAW.LOAD_AUDIT (LOGGED_AT TIMESTAMP_LTZ, SOURCE STRING, NEW_ROWS NUMBER);

CREATE OR REPLACE TASK T_ADVANCE_STREAMS
  WAREHOUSE = PHSI_WH
  AFTER T_DQ
AS
  INSERT INTO PHSI.RAW.LOAD_AUDIT
  SELECT CURRENT_TIMESTAMP(), 'cases', COUNT(*) FROM PHSI.RAW.RAW_CASES_STREAM
  UNION ALL
  SELECT CURRENT_TIMESTAMP(), 'ed_syndromic', COUNT(*) FROM PHSI.RAW.RAW_ED_SYNDROMIC_STREAM;

-- Child tasks first, root last
ALTER TASK T_ADVANCE_STREAMS RESUME;
ALTER TASK T_DQ RESUME;
ALTER TASK T_ANALYTICS RESUME;
ALTER TASK T_STAGING RESUME;

-- Monitoring
-- SELECT name, state, scheduled_time, completed_time, error_message
-- FROM TABLE(INFORMATION_SCHEMA.TASK_HISTORY()) ORDER BY scheduled_time DESC LIMIT 20;
