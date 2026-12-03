# Ownership

## Owned by this line

- Prediction-surface domain contracts/adapters.
- Method-experiment adoption → executable prediction plan → raster/diagnostic artifact chain.
- Prediction-specific domain service/tools/API/UI slices and scientific tests.
- Minimal integration into existing method-experiment, raster, MapSpec and model/workflow surfaces.

## Shared files (append/minimal integration only)

- `app/tools/__init__.py`, `app/main.py`: additive registration only if required.
- Existing method-experiment cards/service/state: additive fields/defaults only.
- Existing raster authoring/store/tile services: consume; change only for a demonstrated prediction dependency.
- Existing MapSpec/raster layer descriptor: additive prediction metadata only.
- Frontend existing method-experiment/model-builder/map surfaces: deepen existing entry; no parallel page/store.
- Generated OpenAPI/ownership/catalog snapshots: regenerate with repository scripts.

## Explicitly not owned

- #2314 attribute table, field editing, table panels, upload/GeoJSON guard.
- Pi host/vendor/protocol/readiness/generated-files lifecycle.
- MapSpec fonts/print-layout/template authoring.
- Batch scheduler/model registry/raster-cube internals.
- Unrelated geocompute or interpolation algorithm refactors.

## Conflict rule

Before touching a shared file: fetch, inspect concurrent diffs, keep changes additive, regenerate shared artifacts, rerun relevant contracts. Never overwrite another line's work.
