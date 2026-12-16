-- =====================================================================
-- Privacy and governance controls (health information is sensitive by default)
--  * tag sensitive columns          * mask the pseudonym for analysts
--  * restrict zone analysts to their zone   * publish only suppressed aggregates
-- =====================================================================
USE ROLE SECURITYADMIN;   -- or a dedicated policy-admin role
USE SCHEMA PHSI.GOVERNANCE;

CREATE TAG IF NOT EXISTS SENSITIVITY ALLOWED_VALUES 'direct_identifier', 'pseudonym', 'quasi_identifier', 'aggregate';

-- Pseudonym: needed by engineers for linkage/deduplication, never shown to analysts
CREATE OR REPLACE MASKING POLICY MASK_PSEUDONYM AS (val STRING) RETURNS STRING ->
  CASE WHEN IS_ROLE_IN_SESSION('PHSI_ENGINEER') THEN val ELSE '***MASKED***' END;

-- Exact age is a quasi-identifier: analysts outside engineering see 5-year bands
CREATE OR REPLACE MASKING POLICY MASK_AGE AS (val NUMBER) RETURNS NUMBER ->
  CASE WHEN IS_ROLE_IN_SESSION('PHSI_ENGINEER') THEN val ELSE FLOOR(val / 5) * 5 END;

ALTER TABLE PHSI.ANALYTICS.FACT_CASE MODIFY COLUMN PHN_HASH
  SET MASKING POLICY PHSI.GOVERNANCE.MASK_PSEUDONYM, TAG PHSI.GOVERNANCE.SENSITIVITY = 'pseudonym';
ALTER TABLE PHSI.ANALYTICS.FACT_CASE MODIFY COLUMN AGE_YEARS
  SET MASKING POLICY PHSI.GOVERNANCE.MASK_AGE, TAG PHSI.GOVERNANCE.SENSITIVITY = 'quasi_identifier';

-- Zone analysts only see rows for zones they are entitled to
CREATE TABLE IF NOT EXISTS ZONE_ENTITLEMENT (ROLE_NAME STRING, ZONE STRING);
CREATE OR REPLACE ROW ACCESS POLICY RAP_ZONE AS (zone STRING) RETURNS BOOLEAN ->
  IS_ROLE_IN_SESSION('PHSI_ANALYST')
  OR EXISTS (SELECT 1 FROM PHSI.GOVERNANCE.ZONE_ENTITLEMENT e
             WHERE IS_ROLE_IN_SESSION(e.ROLE_NAME) AND e.ZONE = zone);
ALTER TABLE PHSI.ANALYTICS.FACT_CASE ADD ROW ACCESS POLICY PHSI.GOVERNANCE.RAP_ZONE ON (ZONE);
ALTER TABLE PHSI.ANALYTICS.FACT_CASE_DAILY ADD ROW ACCESS POLICY PHSI.GOVERNANCE.RAP_ZONE ON (ZONE);

-- Publication view: zone x year counts, small cells (1-4) suppressed with their rates
USE ROLE PHSI_ENGINEER;
CREATE OR REPLACE SECURE VIEW PHSI.PUBLISH.V_ANNUAL_COUNTS_PUBLIC AS
WITH a AS (
  SELECT YEAR, ZONE, DISEASE, SUM(CASES) AS CASES, SUM(POPULATION) AS POPULATION
  FROM PHSI.ANALYTICS.FACT_CASE_ANNUAL_AGE GROUP BY ALL
)
SELECT YEAR, ZONE, DISEASE,
       IFF(CASES BETWEEN 1 AND 4, '<5', TO_VARCHAR(CASES))                          AS CASES,
       POPULATION,
       IFF(CASES BETWEEN 1 AND 4, NULL, ROUND(100000 * CASES / POPULATION, 1))      AS CRUDE_RATE_PER_100K,
       CASES BETWEEN 1 AND 4                                                        AS SUPPRESSED
FROM a;

-- Audit: who read sensitive data (requires ACCOUNT_USAGE access)
-- SELECT query_start_time, user_name, role_name, direct_objects_accessed
-- FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY
-- WHERE ARRAY_CONTAINS('PHSI.ANALYTICS.FACT_CASE'::VARIANT, TRANSFORM(direct_objects_accessed, o -> o:objectName))
-- ORDER BY query_start_time DESC;
