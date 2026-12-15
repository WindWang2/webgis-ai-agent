# Python Workbench (ADR-0345)

The Python Workbench upgrades in-session Python execution from
"chat-mediated runs" to a visual workbench: write code, run it, see the
output directly — artifacts are registered automatically and are map-ready.

## Entry point

The **Python** icon on the left rail (visible in every workbench mode).

## Cells

- **New cell** appends a row; each cell is an independent snippet.
- **Run** (or `Ctrl+Enter`) executes the current cell; **Run all** executes
  top to bottom.
- **Move up / Move down** reorder; **Delete** removes a cell (at least one
  is kept).
- Editing is a plain textarea; **Preview** toggles a syntax-highlighted
  read-only view.

## Input refs

The bottom row of a cell accepts **input refs** (comma-separated) that stage
existing session assets into the sandbox `_inputs/` directory:

- `ref:geojson-…` session data refs;
- `upload:1` upload refs.

File names and paths are resolved server-side; the frontend never passes
paths. Out-of-workspace paths (`..`, absolute paths, symlinks) are rejected.
Read files with relative paths, e.g. `_inputs/upload_1_schools.geojson`.

## Running and timeouts

- The sandbox is a session-isolated subprocess (numpy/pandas/scipy/
  geopandas/matplotlib available).
- **Timeout (s)** accepts 1–120, default 30; timed-out runs are marked
  "Timed out".
- **Cancel** is best-effort while a run is in flight; cancelling a finished
  run reports a conflict.

## Output area

- **stdout / stderr**: bounded text summaries.
- **Structured result**: assign a list of records to `RESULT` to get a table.
- **Preview images**: the first PNG/JPEG chart is embedded automatically.
- **Artifacts**: generated files are registered (download links are signed,
  short-lived references).
  - GeoJSON artifacts offer **Add as layer** (mount on the session map) and
    **Use for cartography** (mount a layer draft and open the cartography
    panel);
  - Table artifacts are download-only — convert to GeoJSON before using them
    for cartography.

## Workspace files

The workspace tree is a read-only view (≤200 entries); the chat agent's
Python tools and the workbench share the same per-session workspace.

## Run history

Every run is recorded (status, code fingerprint, duration, sanitized error
summary). History rows expand for details and support **Save as workflow
step** — producing a WorkflowStepSpec-shaped draft (code literal in the args
template, capability `python_code_execution`) you can copy into a workflow
definition.

## Privacy and boundaries

- Code is never persisted verbatim (fingerprint + byte count only); errors
  are sanitized (paths/secrets filtered).
- No collaborative editing, no persistent kernel, no package installation —
  every run is a fresh sandbox process.
