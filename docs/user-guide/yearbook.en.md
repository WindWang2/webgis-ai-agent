# Yearbook & local cartography workbench (user guide)

> Status: in sync with code (2026-12-12). Decision record:
> [ADR-0340](../adr/0340-yearbook-local-cartography-workbench.md); approval
> flow & QA gates: [ADR-0338](../adr/0338-atlas-v5-workflow-v5-sharing-approval-cost.md).

Chinese version: [yearbook.md](yearbook.md)

## What it is

The yearbook workbench turns **local yearbook data** (county panel
2000–2024 × ~thousands of counties; township volumes 2014–2025 publication
years) into a full product chain from "query" to "publish":

```
indicator catalog → batch query → thematic templates (choropleth / share /
ranked) → batch rendering → QA gate report → atlas approval flow →
publication version pointer → rollback
```

All data stays local (`data/yearbook/yearbook.sqlite`); SVG artifacts use
the existing export download surface.

## Prerequisite: ingest the yearbook database

```bash
python manage.py yearbook-ingest
```

Without the database the catalog / query / region endpoints degrade
honestly (`available=false` plus an ingest hint) — never a fake empty
catalog.

## How to use (UI workbench, recommended)

Map workbench → cartography mode → cartography sidebar → **"Yearbook
mapping workbench"** section:

1. **Indicator catalog**: loads on mount; search narrows by substring.
   Township volume ships 15 built-in indicators (with units); the county
   panel vocabulary is dynamic (generated from xlsx columns at ingest).
   Click an indicator chip to select it (shared by catalog / query /
   render).
2. **Batch query**: enter a region (province/city name or 6-digit adcode)
   and a year → Query → result table plus a native-SVG mini bar chart
   (top 12 by value, descending).
3. **Thematic mapping & batch rendering**: pick a template
   (choropleth / share / ranked), enter a comma-separated region list and
   a year → "Render maps". Rendering is an asynchronous durable job; the
   status line polls live. When completed you get:
   - per-map artifacts (one SVG download reference per map);
   - the **quality gate report** (`yearbook_qa_report.v1`): passed/failed
     plus per-map reason codes (failure in red / warning in amber, hover
     for detail).
4. **Approval & publish** (reuses the atlas approval flow): after the job
   completes, walk "submit for review → approve → publish" (draft →
   review → approved → published; buttons enable by state) → "Publish
   version" creates a publication version pointer (v1, v2, …).
5. **Rollback**: the current publication row has a "roll back to previous
   version" button. Rollback = create a **new version row** with the
   previous version's snapshot (history is never deleted; lineage kept in
   `rollback_of`). The first version cannot be rolled back (typed 409).

## Template semantics

| Template | Output | Classification |
|---|---|---|
| Choropleth | indicator joined onto admin polygons + graduated legend | quantile class breaks (existing); batch mode shares breaks per indicator across regions (comparability) |
| Share (donut) | each region's share of the indicator total (%) | none; non-positive total → typed 400 |
| Ranked (bar) | values descending, bounded to 12 categories (explicit disclosure beyond) | none |

**Determinism**: identical inputs produce byte-identical outputs (no
timestamps / randomness in the draft layer).

## QA gate reason codes (never fake success)

| Code | Meaning | Severity |
|---|---|---|
| `choropleth_zero_variance` | all non-null values equal — no valid classification, **no fake legend** | failure (blocks publish) |
| `choropleth_null_dominant` | non-null ratio < 50% (classification still based on real values) | warning |
| `choropleth_outlier_dominant` | max ≥ 10×median | warning |
| `label_collision` | all-mode labels exceed the feature budget | failure |
| `ramp_low_contrast` | adjacent-class / white-canvas contrast below WCAG-based thresholds | failure |
| `share_total_nonpositive` | non-positive indicator total, share undefined | typed 400 at submit |
| `ranked_capped_12` | ranked categories truncated to 12 | warning |

Publish gate = atlas QA gates 1–8 **+** yearbook QA all-pass (double gate,
same evidence re-checked; any missing evidence rejects publish).

## REST surface (same chain as the UI)

| Endpoint | Purpose |
|---|---|
| `GET /api/v1/yearbook/indicators?q=` | indicator catalog (both datasets + year ranges) |
| `GET /api/v1/yearbook/query?dataset=&region=&year=&indicators=` | batch query (empty filter → typed 400) |
| `GET /api/v1/yearbook/regions?q=&dataset=` | region directory search |
| `POST /api/v1/yearbook/batch` | submit batch rendering (durable job, idempotent) |
| `GET /api/v1/yearbook/batch/{id}` | status & result (per-map artifacts + QA + approval + versions) |
| `POST /api/v1/yearbook/batch/{id}/publish` | publication version pointer (double gate) |
| `GET /api/v1/yearbook/publications/{id}` | version detail + audit timeline |
| `POST /api/v1/yearbook/publications/{id}/rollback` | roll back to previous published version |

Approval actions use the existing `/api/v1/atlas/jobs/{id}/approvals/*`
(no duplicate surface). All endpoints require authentication; scopes are
`gis:read` / `gis:write`.

## Relation to agent tools

`query_local_yearbook` / `map_local_yearbook_choropleth` LLM tools share
the same service layer as the REST surface — classification semantics and
disclosure codes are identical on both sides.
