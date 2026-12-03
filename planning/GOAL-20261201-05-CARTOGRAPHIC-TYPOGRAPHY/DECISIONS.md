# Decisions

| ID | Decision | Reason / evidence |
|---|---|---|
| D01 | Work only in the new sibling worktree from latest `origin/master` | Avoid other active cartography/attribute/Pi lines; live baseline verified |
| D02 | Reuse `label_typography.py` and existing TS counterparts; no new solver/registry | ADR-0154/0164/0283/0289 and task ownership |
| D03 | Use bundled/licensed assets only; no runtime network font fetch | Offline determinism, licensing and security requirements |
| D04 | Actual font metrics are authoritative where available; estimates remain explicitly labelled | Current CJK 1em/Latin 0.6em estimate cannot establish publication quality |
| D05 | Fixed-frame cross-format parity is semantic/geometric with typed renderer disclosures | MapLibre interaction and PDF/SVG/PNG renderer contracts differ |
| D06 | Do not modify shared root `.goal-loop-ledger.md` | It is tracked shared state; this task has a dedicated planning ledger |
| D07 | Attribute-table files from #2314 are forbidden | Explicit task sovereignty; open draft may change concurrently |
| D08 | Do not change frozen goldens merely to make implementation pass | Golden changes require independent oracle and before/after rationale |
