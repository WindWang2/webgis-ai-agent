# Independent review

Status: R1 fixes committed at `c64d6f4b6`; R2 fixes ready for frozen-HEAD review.

## R1 — independent reviewer findings

The reviewer did not implement code. It reported the following concrete issues
before the host runtime exited; each was reproduced or fixed by the main agent.

| Finding | Severity | Fix / evidence |
|---|---|---|
| Blank PNG/PDF could verify `ok=true` and be persisted | P1 | Added PDF content-stream/image detection; strict non-blank PNG for G34; `submit_export` blocks failed verification |
| `overflow_policy=expand` validated while rendering outside frame | P1 | `TEXT_OVERFLOW_EXPANDED` / `PRINT_LEGEND_OVERFLOW_EXPANDED` block validation/export; default legend frame enlarged |
| Browser SVG did not use measured label profile | P1 | Added shared `metrics-v1.json` + TS profile; browser print-layout path now measures/wraps/solves with it |
| PDF accepted `unverified` cmap and cached corrupt TTF-magic data | P1 | Cache only parseable fonts; non-WinAnsi vector text requires `coverage=verified`; tests use real font |
| Python/TS measured tokenization diverged on `/ _ + —` | P1 | Ported Python word-token contract to TS; cross-language fixture added |
| Profile-free Python measured APIs bypassed 16k text budget | P1 | Entry-bound validation added to measure/wrap paths |
| Print font coverage reported combining marks as missing | P2 | Ignore Unicode Mark/Cf/Cc semantic codepoints |
| Legend >256 entries silently sliced but reported complete | P1 | Typed `PRINT_LEGEND_ENTRY_BUDGET` block |
| Design-spec scale/north typography was adopted but not rendered | P2 | Authored SVG now passes font family/size/weight to scale and north text |
| Halo clearance omitted from collision boxes | P1/P2 | Halo, letter spacing and line height now flow into Python/TS collision labels |
| Measured height excluded real ascent/descent | P1 | Line extent/baseline offset now bound font ascent+descent in both twins |

Verification after fixes: backend focused 117 passed; frontend focused 128
passed; direct-authoring integration 3 passed; real Pi + controlled LLM +
SVG/PDF/PNG journey 1 passed in 29.64s.

## R2 / final review

The independent reviewer probed the pending R2 tree and reported the following
additional findings. The main agent reproduced/fixed them; final frozen-HEAD
verdict is still pending.

| Finding | Severity | Fix / evidence |
|---|---|---|
| Python missing-glyph closure raised `UnboundLocalError` | P1 | Added `nonlocal`; 200-label regression passes |
| 16k wrapping was quadratic in Python and TS | P1 | Incremental width accounting, sticky TS unit regex, call-count regressions at 16k |
| Tiny shrink step could loop effectively forever | P1 | 4,096-step cap in both twins |
| Non-finite measured geometry and invalid feature metrics escaped as exceptions | P1/P2 | Finite checks plus typed `invalid_metrics` suppression/diagnostics in engine and collision twins |
| Zero-width measured line labels could divide by zero | P1 | `zero_metrics` suppression before line candidate generation |
| Missing-glyph stats were truncated by the 128-diagnostic cap | P2 | Independent counters in both collision twins |
| Partial `layout.labels` merge bypassed key budget; negative `maxLabels` silently suppressed all | P1/P2 | Revalidate merged 16-key/8KB budget; `maxLabels >= 0`; solver rejects negative budgets |
| Blank/truncated/high-resolution PNG bypassed strict verification | P1 | Strict decode failure and >32MP budget are errors; alpha composited before non-blank check |
| PDF no-op streams, comments and unused image resources counted as content | P1 | Painting operators required; comments stripped; image resources alone do not pass |
| PDF cmap-valid but unregistrable fonts poisoned cache | P1 | Required TTF table/bounds validation; registration failure invalidates cache for retry |
| Letter spacing was measured but not rendered; CJK number/unit and emoji fallback diverged | P2 | Render attributes, shared token rules, RI/keycap fallback and shared wide ranges |
| Footer glyph omissions and stale UI diagnostics were hidden | P2 | Required footer text coverage/disclosure; apply refreshes inspect diagnostics |
| Legend continuation could overflow; scale/north typography could overflow | P1/P2 | Typed blocking diagnostics until real continuation frames exist |
| New solver diagnostics were absent from authoritative vocabulary and did not block delivery | P1 | Registered `invalid_metrics`; mapped missing glyphs; paper preview/export block on error diagnostics |

Verification after fixes: backend focused 311 passed; frontend focused 122
passed; diagnostic parity/vector export 36 passed; changed-file Ruff/ESLint and
`git diff --check` passed. Repository fast gate remains blocked by the same
26 baseline Ruff findings; TypeScript reports only the same 3 baseline j28
errors.

Pending. The final reviewer must re-read the frozen HEAD, rerun counterexamples,
and confirm no P0/P1/P2 remains. Author self-review is not independent review.
