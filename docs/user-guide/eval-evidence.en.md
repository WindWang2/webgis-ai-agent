# Evaluation evidence board (user guide)

> Status: synchronized with code (2026-12-18). Decision:
> [ADR-0350](../adr/0350-eval-loop-rule-visual-goal-satisfaction-evidence.md);
> machine contract: [Evaluation evidence contract](../evaluation-evidence-contract.md).

中文版本：[eval-evidence.md](eval-evidence.md)

## Open the board

1. Run a map or analysis task so the current session exists.
2. Find the **Evaluation evidence** card in the left conversation panel.
3. Choose **Open board**. The board is collapsed by default and reads evidence only
   after you open it, avoiding extra read-only requests for every session.

The board is read-only. It does not re-evaluate the map or mutate the session,
MapSpec, or goal results.

## Read the evidence ladder

The ladder has five levels:

| Level | Meaning |
|---|---|
| L1 execution validity | plan steps finished and carry execution evidence |
| L2 map-state validity | the current-generation runtime map state is trustworthy |
| L3 cartographic structural validity | deterministic desired-MapSpec checks passed |
| L4 cartographic quality | current-generation CartographicQuality passed |
| L5 goal satisfaction | the persisted goal report says the user goal is satisfied |

Each level has exactly three states:

- **Pass**: required evidence exists and the conclusion is positive;
- **Fail**: required evidence exists and the conclusion is negative;
- **Not evaluated**: evidence is missing, stale, or insufficient.

`Not evaluated` is neither failure nor success. The row lists machine-readable
missing items, for example `analysis:poi.query:row_absent`, so you can see which
evidence family is absent.

## Rule-based visual review

The **Rule-based visual review** is a deterministic rule slice, not a model
aesthetic review. It checks whether:

- a legend accompanies the data product;
- the scale bar and north arrow are present;
- labels stay inside the frame;
- text contrast reaches the threshold;
- data layers draw above reference layers.

The native SVG check list is keyboard focusable. Each check is pass, fail, or
not evaluated. If any check lacks evidence, the visual slice as a whole is not
treated as evaluated. When a check can only use a proxy such as canvas luminance,
the board discloses that proxy explicitly; it is not per-text WCAG sampling.

## What the 80-point cap means

The non-visual dimensions of the eval-suite score total 80 points. While the
visual slice is not evaluated, the total remains on the `/80` scale. Only after
the deterministic visual slice is evaluated for the current generation is the
cap lifted to `/100`. This is an eval-suite scoring convention, not the production
quality gate; CartographicQuality remains the production gate.

## Why L5 can remain not evaluated

Common reasons are:

- the goal-satisfaction report has not been produced;
- the report belongs to an older revision;
- requirement-level evidence is insufficient;
- the L4 cartographic-quality anchor has not passed.

In those cases L5 stays **Not evaluated** and lists missing items. The system
never lets L5 inherit an L4 pass, and neither model nor rule visual review can
by itself prove goal completion.
