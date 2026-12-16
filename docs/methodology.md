# Methodology

## 1. Data sources (synthetic)

| Source | Grain | Use |
|---|---|---|
| Notifiable disease line list | one row per reported case | counts, clusters, trends, rates |
| ED syndromic feed | facility × day × syndrome (ILI, GI, RESP) with total ED visits | early warning |
| Population | year × local area × age group × sex | denominators, age standardization |
| Geography | local area → zone, centroid | spatial scan, aggregation |

The study runs from 2022-01-01 to 2026-11-30 (the "as of" date). Seasonality, age-specific risk and annual population growth (2.5 %) are built in.

## 2. Choosing a method for each question

| Question | Method | Why this method |
|---|---|---|
| Is today's count unusual for this area and syndrome? | **EARS C1/C2/C3** | Needs only 7-9 days of history; the standard for syndromic data |
| Is there a small but sustained rise in a zone? | **CUSUM** with a same-season baseline | Accumulates small deviations a daily test misses |
| Is this month high for the time of year? | **CDC historical limits** | Robust and familiar for monthly notifiable counts |
| When did the level change, and by how much? | **PELT** changepoint detection | Exact optimal segmentation in near-linear time |
| Are cases concentrated in place *and* time? | **Space-time permutation scan** | Needs no denominator; adjusts for purely spatial and purely temporal patterns |

No single method answers every question, which is why they run together and their outputs go into one ranked table.

## 3. Aberration detection

**EARS C2.** For day *t*, the baseline is days *t-9 … t-3* (a 2-day guard band keeps an emerging outbreak out of its own baseline):

C2(t) = (x_t − mean_baseline) / sd_baseline, alarm if C2 > 3.

C3 sums max(0, C2 − 1) over *t, t-1, t-2* to capture persistence.

*Modification:* the sample SD of 7 small counts often underestimates the true noise, so σ is floored at √mean (the Poisson SD). Calibration on 2023-2025 (101,848 area-syndrome-days):

| σ floor | C2 > 2 | C2 > 3 | C2 > 4 |
|---|---|---|---|
| none (0.5) | 6.66 % | 2.33 % | 0.86 % |
| Poisson √μ | 3.84 % | **0.74 %** | 0.14 % |

**Severity tiers.** *High* means C2 ≥ 6, or C2 ≥ 4 on consecutive days, with at least 10 observed visits. *Medium* means C2 ≥ 4 or persistent. *Watch* means a single-day C2 of 3-4. Consecutive alarm days are merged into one episode, and small numbers never reach "high" on statistics alone.

**CUSUM.** Standardized one-sided CUSUM S_t = max(0, S_{t-1} + z_t − k), with k = 0.5 and h = 4, reset after each alarm. The in-control average run length is about 168 days. A trailing 28-day baseline alarms in every zone each November because respiratory visits climb every winter. The production setting therefore uses a **same-season baseline**: the mean of days t ± 7 in each of the previous 3 years, lagged by 364 days to keep weekdays aligned.

**Historical limits (Stroup et al., 1989).** The current month is compared with months *m-1, m, m+1* in each of the previous 4 years (12 baseline values). It alarms if current / mean > 1 + 2·SD/mean.

## 4. Changepoint detection (PELT; Killick et al., 2012)

PELT minimises Σ segment cost + β · (number of changepoints) exactly, pruning start points that can never be optimal again.

* **Notifiable diseases (weekly, province):** Poisson cost **with a seasonal offset**. First fit log μ_t = a + b·t + c·sin(2πt/52.18) + d·cos(2πt/52.18) by Poisson IRLS. Then, within a segment, counts are Poisson(θ · μ_t), so PELT finds changes in the **observed/expected ratio θ**, not the seasonal curve itself. Without the offset, campylobacteriosis gives 10-15 "changepoints" that are simply summers (shown in `tests/test_detection.py`). β = 4·log n and the minimum segment is 4 weeks.
* **Syndromic (weekly, zone):** normal mean-shift cost on log(zone share ÷ **median** of other zones' shares). Dividing by other zones removes shared seasonality. Using the median rather than the rest-of-province total stops a change in one zone from appearing as a mirror-image change in every other zone. σ is estimated robustly (MAD of first differences), the minimum segment is 8 weeks, and changes must be at least ×1.2 to be reported.
* **Interpretation rule:** a step change confined to one zone and sustained for at least 26 weeks is labelled a *possible data artefact* (coding change, facility onboarding, system migration) for verification before epidemiological interpretation. On this data it correctly labels the Edmonton GI coding change.

## 5. Space-time permutation scan (Kulldorff et al., 2005)

* **Cylinders:** circular zones of 1-9 nearest local areas (radius ≤ 100 km), crossed with time windows covering the last 1-30 days (prospective: every window ends on the as-of date).
* **Expected count:** μ = C(zone, whole study) × C(all areas, window) / C. No population is needed; purely spatial and purely temporal variation are adjusted for automatically.
* **Statistic:** Poisson generalized likelihood ratio, maximised over cylinders where observed > expected.
* **Inference:** 999 Monte Carlo replications that permute case dates among cases. p = (rank) / 1000. Recurrence interval = 1/p days for a daily prospective analysis.
* **Study period:** the last 365 days, run separately per disease.

## 6. Rates

* Crude rate with an exact (Garwood) Poisson 95 % CI.
* Directly age-standardized rate (6 age groups) to an Alberta-shaped standard population (`config.AGE_SHARE`), with the Fay-Feuer (1997) gamma CI.
* Small-cell suppression: counts of 1-4, and every rate derived from them, are suppressed in the public tier.

## References

* Hutwagner L, et al. The bioterrorism preparedness and response Early Aberration Reporting System (EARS). *J Urban Health* 2003.
* Stroup DF, et al. Detection of aberrations in the occurrence of notifiable diseases surveillance data. *Stat Med* 1989.
* Page ES. Continuous inspection schemes. *Biometrika* 1954.
* Killick R, Fearnhead P, Eckley IA. Optimal detection of changepoints with a linear computational cost. *JASA* 2012.
* Kulldorff M, et al. A space-time permutation scan statistic for disease outbreak detection. *PLoS Med* 2005.
* Fay MP, Feuer EJ. Confidence intervals for directly standardized rates: a method based on the gamma distribution. *Stat Med* 1997.
