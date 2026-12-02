# Independent review

## R1 — Role C (read-only)

Verdict: **BLOCK** with 4 P1, 5 P2/P3. No P0.

| ID | Finding | Fix |
|---|---|---|
| P1-1 | Agent prediction tools trusted model-supplied session ids | Require server-owned `current_origin().session_id` match for plan/execute/status/cancel/compare; no-origin test added |
| P1-2 | TIN OOF adapter read `method="tin"` instead of `tin_method` | Use `tin_method`; real TIN E2E now asserts residual ref |
| P1-3 | Comparison ignored companion valid-domain masks | Prediction refs link mask/variance refs; comparison ANDs companion masks; out-of-bbox oracle added |
| P1-4 | Late cancellation after MapSpec commit left layers/refs ready | Outer task failure path rolls back committed layers and cleans product; late-cancel test added |
| P2-5 | Retry advertised with `max_retries=0` | Set durable prediction `max_retries=1`; row contract asserted |
| P2-6 | Malformed grid/plan bodies could escape as HTTP 500 | Parse inside route typed boundary; malformed grid 422 test added |
| P2-7 | Fixed `-9999` difference NoData collided with valid values | Use NaN NoData; sentinel-value oracle added |
| P3-8 | Map sync marker set before fetch, preventing retry | Marker set after success; up to 3 retries; transient-failure test added |
| P3-9 | Comparison missing-file error leaked absolute path | Generic typed error; path retained only server-side |

R1 also verified pixel-center transforms, source SHA/stale checks, IDW/OK/RBF/TIN/trend numerics, OOF residuals, strict comparison identity, durable session matching, task registration, and real job→MapSpec→PNG tile flow.

## R2 — Role C re-review

Verdict: all R1 P1 fixed and independently verified; no P0/P1 remained. Two follow-ups were found and fixed:

- P2 malformed execution plan `{}` now maps Pydantic `ValidationError` to typed `PREDICTION_INVALID_PLAN` HTTP 422; regression added.
- P3 map-sync retry budget now resets for each new plan/job, preventing leakage across jobs.

R2 ran 49 targeted backend tests and 11 frontend tests; typecheck remained at the 3 known baseline j28 errors.

## R3 — final frozen-HEAD review

Pending after commit.
