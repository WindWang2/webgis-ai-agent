# Independent review

Status: R1 findings received; fixes committed at `c64d6f4b6`; R2 pending.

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

Pending. The final reviewer must re-read the frozen HEAD, rerun counterexamples,
and confirm no P0/P1/P2 remains. Author self-review is not independent review.
