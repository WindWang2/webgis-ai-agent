# Independent review

Status: not started. No independent reviewer has examined an implementation diff.

Protocol:

1. R1: reviewer who did not implement the code reads the latest full diff and user journeys; reports P0–P3 with reproductions.
2. Fix all P0/P1/P2 and rerun evidence; document any deferred P3.
3. R2: reviewer rechecks fixes and new diff, prioritizing counterexamples, real chains and performance.
4. Final review at frozen HEAD; any later code change invalidates the frozen review.

Author self-review is not independent review.
