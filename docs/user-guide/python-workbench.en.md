# Python Workbench (ADR-0345 / ADR-0348)

The Python Workbench upgrades in-session Python execution from "chat-mediated
runs" to a visual workbench: write code, run it, see the output directly —
artifacts are registered automatically and are map-ready. v2 (ADR-0348) adds
**async runs, real interruptible cancellation, Notebook portability, variable
and dependency inspection, and whole-flow workflow promotion**.

## Entry point

The **Python** icon on the left rail (visible in every workbench mode).

## Cells and note blocks

- **New cell** appends a row; each cell is an independent snippet.
- **Run** (or `Ctrl+Enter`) executes the current cell; **Run all** executes
  top to bottom.
- **Move up / Move down** reorder; **Delete** removes a cell (at least one is
  kept).
- Editing is a plain textarea; **Preview** toggles a syntax-highlighted
  read-only view.
- **Note blocks** (added directly, or mapped from imported markdown/raw
  notebook cells) hold commentary. They reorder and export with the flow but
  never execute: no Run button, and Run all skips them.

## Input refs

The bottom row of a cell accepts **input refs** (comma-separated) that stage
existing session assets into the sandbox `_inputs/` directory:

- `ref:geojson-…` session data refs;
- `upload:1` upload refs.

File names and paths are resolved server-side; the frontend never passes
paths. Out-of-workspace paths (`..`, absolute paths, symlinks) are rejected.
Read files with relative paths, e.g. `_inputs/upload_1_schools.geojson`.

## Running, timeouts, and cancellation

- The sandbox is a session-isolated subprocess (numpy/pandas/scipy/
  geopandas/matplotlib available).
- **Timeout (s)** accepts 1–120, default 30; timed-out runs are marked
  "Timed out".
- **Sync mode** is the default: the request waits for a terminal state.
  Enable **Async run** in the toolbar to:
  - receive a `run_id` immediately; the status shows "Queued", then "Running";
  - poll run detail automatically and render outputs on the originating cell;
  - queue same-session runs in submission order (at most 8 pending; further
    submissions report a full queue).
- **Cancel** now really interrupts a running sandbox process tree and waits
  for reaping. The run becomes "Cancelled" and stdout/stderr produced before
  cancellation remain in the run record.
  - Cancelling a queued run removes it before any process starts;
  - if the host cannot reap the process (e.g. uninterruptible IO), the typed
    code `PYTHON_RUN_CANCEL_UNREAPED` discloses the boundary instead of
    pretending the process terminated;
  - in multi-instance deployments, if the executing instance differs from
    the one receiving the request, cancellation is best-effort and discloses
    that the sandbox may continue to natural completion;
  - cancelling a finished run reports a conflict.

## Notebook import/export (v2)

- **Import .ipynb**: choose a valid nbformat JSON file. Code cells become
  workbench cells; markdown/raw cells become note blocks. Historical outputs
  are ignored and counted in the hint.
- **Export .ipynb**: download the current flow as `pyexec-workbench.ipynb`
  (valid nbformat 4.5; code cells carry execution-count/output placeholders,
  note blocks map back to markdown cells).
- Limits: 2 MiB and 200 cells; typed rejections (`NOTEBOOK_TOO_LARGE` /
  `NOTEBOOK_TOO_MANY_CELLS`).
- Import → export → re-import preserves the code-cell sequence.

## Variables and dependencies after a run (v2)

After a successful or failed run, two read-only panels appear below the cell:

- **Variables**: name, type, and size summary after execution — **never the
  object body**.
- **Dependencies**: third-party packages imported during the run, with version
  when distribution metadata is available. Packages missing at runtime are
  marked "Not supported by the runtime"; this wave offers **no package
  installation endpoint**.

Introspection runs inside the existing isolated subprocess (it does not call
user-defined `repr`/`str` or similar methods). Panels are honestly absent for
cancelled/timed-out runs or when introspection was not collected.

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

The workspace tree is a read-only view (≤200 entries); the chat agent's Python
tools and the workbench share the same per-session workspace.

## Run history (enhanced in v2)

Every run is recorded (status, code fingerprint, duration, sanitized error
summary). History supports:

- **status filters** (queued/running/succeeded/failed/cancelled/timeout) and
  **from/to dates**;
- **Reopen read-only**: inspect duration, exit code, output summary, and
  artifacts without re-running;
- **Save as workflow step**: produce a WorkflowStepSpec-shaped draft (code
  literal in the args template, capability `python_code_execution`) you can
  copy into a workflow definition.

## Save the whole flow as a workflow (v2)

Select an active project in the project panel, then choose **Save flow as
workflow**:

- cells become `execute_python` steps in order (note blocks do not execute);
- variable references across cells become workflow input bindings and
  dependency edges (e.g. cell 2 reads `df` from cell 1 →
  `dependencies = ["step_1"]`, with variable-binding metadata in
  `input_roles.df = "step_1.output"` (never expanded into unknown tool args));
- the workflow editor opens automatically so you can inspect steps and edges.
  Note: edges express variable-reference semantics; variable bindings are editor
  metadata only. The existing Python tool does not inject variables across
  steps. Share data through workspace files or session refs when needed.

## Privacy and boundaries

- Code is never persisted verbatim (fingerprint + byte count only); errors are
  sanitized (paths/secrets filtered).
- Every run is a fresh sandbox process; no collaborative editing, no persistent
  interactive kernel, and no package installation.
- Multi-process/multi-instance serialization and cancellation boundaries are
  recorded in ADR-0348; this wave keeps the single-instance in-process executor
  and the existing sandbox session lock.
