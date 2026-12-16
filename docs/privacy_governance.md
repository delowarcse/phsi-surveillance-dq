# Privacy and Governance

Alberta's *Health Information Act* (HIA) requires custodians and their affiliates to collect, use and disclose health information with the **highest degree of anonymity possible** and only the **least amount of information necessary**. It also requires reasonable administrative, technical and physical safeguards. This project builds those principles into the pipeline instead of relying on analyst discipline.

| Principle | Implementation |
|---|---|
| Minimise identifiability at the earliest point | The PHN is replaced by a keyed HMAC-SHA256 pseudonym **during ingestion**, before anything is written to the warehouse (`warehouse.pseudonymize`). The raw identifier never exists in RAW. |
| Pseudonym still supports linkage | The same PHN + key always gives the same token, so duplicate-episode detection and record linkage work. Without the key the token cannot be reversed. The key comes from an environment variable or secrets manager, never from code. |
| Least privilege | Snowflake roles: `PHSI_ENGINEER` (pipelines), `PHSI_ANALYST` (analytics, pseudonym masked), `PHSI_ZONE_ANALYST` (own zone only, via a row access policy), `PHSI_PUBLISHER` (suppressed views only). Managed-access schemas. |
| Mask quasi-identifiers | Masking policies: pseudonym → `***MASKED***` for non-engineers; exact age → 5-year bands. Columns are tagged `SENSITIVITY = pseudonym / quasi_identifier`. |
| Aggregate before sharing | Tableau extracts contain only aggregates (no line list, no pseudonym). |
| Small-cell suppression | Counts of 1-4, and rates derived from them, are suppressed in the public tier (`exports/public/`, `PUBLISH.V_ANNUAL_COUNTS_PUBLIC`). Complementary suppression (stopping a suppressed cell from being recovered by subtracting from totals) would be added for multi-way public tables. |
| Lineage and audit | Every raw row carries `_source_file`, `_row_num`, `_load_id` and `_loaded_at`; `etl_run_log` records row counts per step. In Snowflake, `ACCESS_HISTORY` gives a read audit. |
| Purpose limitation | Analytic marts hold only the fields needed for surveillance (no names, addresses or dates of birth). |
| Synthetic data for development | All development and demonstration uses synthetic data, so no real health information leaves the production environment. |

## Release checklist (before any table leaves the analytic environment)

- [ ] Aggregated to the coarsest level that still meets the purpose
- [ ] No cell of 1-4 (or a rate derived from one); complementary suppression checked
- [ ] No free-text fields
- [ ] Geography × age × sex × time combination reviewed for re-identification risk
- [ ] DQ caveats stated (completeness, reporting delay for recent weeks)
- [ ] Reviewed by a second analyst
