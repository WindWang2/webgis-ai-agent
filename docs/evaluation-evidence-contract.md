# Evaluation evidence contract (ADR-0350)

This document is the operational reading of the cartographic evaluation loop.
It says **which facts count as evidence**, **who produces them**, **who consumes
them**, and **what must remain `not_evaluated`**. It is not a second oracle:
all runtime evaluation remains in the harness/services that produced the facts.

## Evidence flow

```text
runtime validate report (current fingerprint only)
  → PiAgentHarness current-generation evidence collection
  → rule_visual_judge five-check slice
  → cartography.visual_evidence + cartography.runtime_eval_scores
  → visual feedback axis / eval score cap state
  → eval-evidence API → EvalEvidencePanel

completion pipeline
  → evaluate_goal_satisfaction (ADR-0183, the only goal oracle)
  → map_product.goal_satisfaction + checked_revision
  → project_goal_satisfaction_l5
  → harness L5 / goal_verification.l5_goal_satisfaction
  → eval-evidence API → EvalEvidencePanel
```

Facts are generation-scoped. A runtime report whose `mapspec_fingerprint` does
not equal the current cartography fingerprint is absent evidence. A goal report
whose `checked_revision` does not equal the current cartographic mutation
revision is stale evidence. Stale or absent evidence never certifies the current
generation.

## Level ladder

| Level | Key | Evidence authority | Honest absence |
|---|---|---|---|
| L1 | `execution_validity` | SessionPlan step terminal state plus step evidence refs | missing steps/refs stay `not_evaluated` |
| L2 | `map_state_validity` | current-generation runtime review in `_cartographic_review` | missing/untrusted review stays `not_evaluated` |
| L3 | `cartographic_structural_validity` | deterministic desired-state review | missing desired review stays `not_evaluated` |
| L4 | `cartographic_quality` | CartographicQuality/feedback result | missing or failed quality evidence never passes |
| L5 | `goal_satisfaction` | persisted ADR-0183 report projected to three-state L5 | absent/stale/insufficient evidence stays `not_evaluated` |

`pass`, `fail`, and `not_evaluated` are mutually exclusive. `partial` goal
satisfaction is an L5 failure surface because the user goal is not satisfied;
the original verdict remains in details/facets. A `turn_id` query scopes only
L1 to that turn. L2–L5 are product-generation facts today, so a turn query must
report `turn_scoped_cartographic_evidence` / `turn_scoped_goal_evidence` as
missing instead of relabelling current-product facts as old-turn evidence.

## Rule-based visual review

The deterministic visual slice is produced by
`app/lib/harness/visual_evaluator/rules.py` and always carries
`source="rule_visual_judge"`. It is not the model visual judge and never uses
that source name.

| Check | Threshold / pass rule | Missing evidence |
|---|---|---|
| `legend_presence` | at least one enabled legend for a product with data layers | `layers`, `components`, or `data_layers` |
| `scale_north_presence` | enabled scale bar **and** north arrow | `components` |
| `labels_within_frame` | explicit normalized boxes inside frame, or zero control overflow when boxes are absent | label/box and control evidence both absent |
| `text_contrast` | WCAG ratio ≥ 4.5:1 for explicit samples; canvas proxy stddev ≥ 8.0 only as disclosed fallback | text/canvas evidence absent |
| `layer_reference_coverage` | every data layer draws above every reference layer | layer order evidence absent |

The slice is `evaluated` only when **all five** checks are determinate. Its
score is `20 × passed_checks / 5`. Failed checks become deterministic error
critiques. Missing checks keep the whole slice `not_evaluated`; they never
contribute partial visual credit.

## Score normalization cap

The eval-suite score has five deterministic non-visual dimensions totalling 80
points. The 20-point visual slice is added only after the deterministic rule
slice is evaluated for the current generation:

- `visual_slice_evaluated=false` ⇒ `total_score_max=80`,
  `normalization_cap_lifted=false`;
- `visual_slice_evaluated=true` ⇒ `total_score_max=100`,
  `normalization_cap_lifted=true`, visual points are the rule score.

Canvas luminance/layout/collision metrics are `heuristic_visual_proxies` only.
They can diagnose a report but cannot lift the cap and cannot pass L4/L5.
`total_score_100_max` is a legacy alias; consumers must read `total_score`,
`total_score_max`, and the two booleans above.

## L5 goal satisfaction projection

ADR-0183 produces the authoritative five-state report. The harness projection
is deliberately small:

| Report state | L5 state | Additional rule |
|---|---|---|
| `satisfied` | `pass` | fulfilled requirement rows exist and each has evidence ids, revision matches, and the L4 anchor passes |
| `partial` / `blocked` / `failed` | `fail` | facets and missing items travel with the projection |
| `not_evaluated` | `not_evaluated` | missing items are listed; no generic success |
| malformed / stale / unproven revision | `not_evaluated` | machine-readable reason such as `stale_goal_satisfaction_report` |

The projection does not re-run `evaluate_goal_satisfaction`, does not inspect
free text, and does not weaken the rule that visual/assisted evidence cannot by
itself fulfil a requirement. L1–L4 semantics are unchanged.

## Read API and board semantics

- `GET /api/v1/sessions/{session_id}/eval-evidence` returns the ladder,
  bounded turn rows, and current product score/cap facts.
- `GET /api/v1/sessions/{session_id}/eval-evidence/visual/{product_ref}`
  returns per-check metrics, thresholds, details, and missing items for the
  current product (`current` or the exact fingerprint).

Both endpoints are read-only, owner-guarded `session:read` projections with
response models. The read side re-checks the authoritative current MapSpec
fingerprint and mutation revision; cross-generation review/goal evidence is
projected as `not_evaluated` plus missing items rather than as current evidence. L5 uses only the original `map_product.goal_satisfaction` report as authority; the derived `goal_verification.l5_goal_satisfaction` projection is downstream disclosure and can never substitute for that report to prove pass. The frontend board is a faithful rendering of those payloads:
missing evidence is shown as `not_evaluated` plus machine-readable missing
items; the rule slice is labelled deterministic rather than a model review;
the SVG check list is keyboard focusable.

## Non-goals

- no pixel-level aesthetic judgement;
- no external model call in the rule slice;
- no mutation or re-evaluation in the evidence API;
- no use of headless runtime heuristics as the production CartographicQuality
  oracle;
- no weakening of ADR-0064: L5 never inherits L4 success, and `success_levels`
  is not the persisted production review.
