# Prompt-to-artifact acceptance matrix

Status vocabulary: `missing`, `in_progress`, `evidenced`, `blocked`. A test or document alone is not completion unless it exercises the named product path.

| Requirement | Concrete artifact / evidence | Status |
|---|---|---|
| A1 live baseline, PR/review dedup, isolated worktree, Pi pin | `BASELINE.md`, `DEDUP_MATRIX.md`, git/gh command receipts | evidenced |
| A2 ≤3 subagents, bounded builds, isolated deps/services | `OWNERSHIP.md`, command logs, process/service inventory | evidenced |
| A3 single MapSpec/ToolRegistry/PublicationIR/acceptance authority | Diff review + architecture tests; no parallel registries/renderers | evidenced |
| A4 red→green, real chains, clean-base failures, perf/adversarial, independent review, PR | `TESTS.md`, `REVIEW.md`, real artifacts, PR #2321 | evidenced |
| WP01 measured baseline across labels/chrome/atlas and all formats | Source chain + baseline SVG/PDF/PNG/fixed-preview artifacts and parser reports | evidenced |
| WP02 font identity/hash/coverage/fallback/license + real metrics + bounds | Font manifest, coverage/metrics API, independent fontTools/browser oracle tests | evidenced |
| WP03 Unicode/grapheme-safe wrap, punctuation, min size/lines/ellipsis/baseline/halo/rotation parity | Shared primitive tests + Python/TS parity corpus + independent rotation oracle | evidenced |
| WP04 measured point/line/polygon labels, priorities/locks/obstacles/hidden layers/stale results | Real label plan/layout tests and browser/export evidence with typed suppression reasons | evidenced |
| WP05 composable typography profiles for existing templates/components | Existing print-template save/apply journey: 3 templates × preview + SVG/PDF/PNG, 3 passed | evidenced |
| WP06 same-source preview/publication semantics and disclosed differences | SVG/PDF/PNG independent parse reports, searchable/raster contract, DPI/dimension checks | evidenced |
| WP07 shared user/Agent inspect/preview/apply/undo/CAS and accessible controls | Existing authoring service/tool/UI wiring, real conflict/undo journey, zh/en/a11y tests | evidenced |
| WP08 measured diagnostics in existing acceptance/remediation | Registered finding codes with component/label id/bounds/source/severity/fix route tests | evidenced |
| WP09.1 Chengdu schools Chinese map with hand-count and three formats | Synthetic/local fixture, independent count and artifact reconciliation | evidenced |
| WP09.2 long CJK/Latin/number/unit/bilingual/combining/punctuation/multiline | Independent measurement/render oracle; honest missing-font journey | evidenced |
| WP09.3 dense point/line/polygon, rotation, narrow polygon, frame edge, locks/hidden/stale | Deterministic layout + real browser/export probes | evidenced |
| WP09.4 long legend/title A4/A3 reflow/two-column/min-size/no semantic loss | Real layout artifacts and actionable no-solution diagnostic | evidenced |
| WP09.5 same layout SVG/PDF/PNG/screen or fixed preview | Cross-format parser/render comparison with tolerances/disclosures | evidenced |
| WP09.6 direct edit→lock→Agent→CAS conflict→undo/redo; Atlas override isolation | Real HTTP/service/browser state and publication result | evidenced |
| WP09.7 real Pi + controlled LLM + browser API + render/export worker | Live vendor/controlled-provider journey receipt and artifact ledger refs | evidenced |
| WP10 scientific/visual regression, 100/1k/10k perf, cache and adversarial cases | Existing corpus + new oracle/perf/security tests and measured report | evidenced |
| WP11 docs/assets/licenses/contracts/compatibility/rollback/generated catalogs | `docs/cartographic-typography.md`, font README/OFL/manifests, registry parity, legacy MapSpec regressions | evidenced |
| WP12 ≥3 templates, three formats + preview, honest failure, big/old regression, frozen review | Three-template journey 3 passed; full cartography/frontend baseline comparison; independent frozen-HEAD SHIP at `fdf96ac99` | evidenced |

| PR title/base/body/evidence/CI-not-waited/no auto-merge | PR #2321 OPEN/MERGEABLE, exact required title, `CI: not_waited`, head `ad79211fc` | evidenced |

## Final audit rule

Every row must point at inspectable evidence and a command/result. `not_evaluated`, skipped, mocked-only or unverified rows remain incomplete. The runtime verifier, not this matrix, decides goal completion.
