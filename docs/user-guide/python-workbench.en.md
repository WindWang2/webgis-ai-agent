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
- **in-memory variables are NOT shared across saved workflow steps**: each step
  runs in a fresh Python subprocess, so a variable from step 1 (e.g. `df`) is not
  injected into step 2. Flows with cross-cell variable references are therefore
  **refused** (HTTP 422 `WORKFLOW_CROSS_CELL_VARIABLES`, listing the affected
  steps/variables). The **Dependency graph** preview still shows static
  variable-reference edges, labelled as references with a blocking notice;
- flows without cross-cell variable references save normally and open the workflow
  editor. Saving into a project of a different organization from the session
  owner's organization is refused (HTTP 409 `FLOW_TENANT_MISMATCH`). Share data
  by writing intermediate results to workspace files / session refs and reading
  them explicitly downstream, or make each cell self-contained.

## Privacy and boundaries

- Code is never persisted verbatim (fingerprint + byte count only); errors are
  sanitized (paths/secrets filtered).
- Every run is a fresh sandbox process; no collaborative editing, no persistent
  interactive kernel, and no package installation.
- Multi-process/multi-instance serialization and cancellation boundaries are
  recorded in ADR-0348; this wave keeps the single-instance in-process executor
  and the existing sandbox session lock.

## Environment declaration cells (v3)

The **Environment** toolbar button adds a non-executing declaration cell
(one pip-style requirement per line, e.g. `pandas>=2.0`). Before running a
code cell below it, the server performs a **read-only availability check**:

- Missing or mismatched versions refuse the run (`PYTHON_ENV_UNSATISFIED`)
  with a structured missing list (declaration, missing/mismatch, installed);
- **Check-only, never installs**: the declaration text never enters the
  sandbox and is never executed as code;
- **Strict parsing, declarations are never rewritten**: invalid lines, lines
  over 256 characters, direct URL references (`pkg @ https://…`) and more
  than 16 lines are rejected (`PYTHON_ENV_DECLARATION_INVALID`) instead of
  being truncated or silently downgraded; a line with an environment marker
  (e.g. `pkg>=1.0; python_version >= "3.10"`) that does not apply to the
  current interpreter is treated as unconstrained; trailing comments
  (`pandas>=2.0  # production`) are stripped the way pip does;
- Fix the declaration (or provision the dependency) and rerun; "Run all"
  stops at the first refused cell.

## Input and file projections (v3)

Async runs now match the sync contract: run detail, outputs and history show
the run's **staged inputs**, **created files** and **modified files**
(empty for failed/cancelled/timed-out runs — honest absence).

## Script modification protection (v3)

Async workspace-script runs (`script_path`) re-verify the script fingerprint
before execution; a script changed between submission and execution is
refused (`PYTHON_RUN_FINGERPRINT_MISMATCH`) — confirm the content and
resubmit.

## Direct artifact publishing (v3)

GeoJSON artifact rows gain a **Publish** action. Clicking it opens a
confirmation form (title + a **required data license**, e.g. `CC-BY-4.0`;
"Confirm & publish" stays disabled while the license is blank). Confirming
reuses the existing publication chain (draft + durable materialization +
lineage); the result (publication id / version / status) is disclosed in the
workbench hint area, and a failure reason (e.g. a rejected license) shows in
the error area with the form kept open for a retry. Boundaries: table/chart
artifacts cannot be published directly (the chain materializes map layers —
no publish button); if the session already has a cartography spec without
the layer, a typed 422 asks you to add the layer via the cartography panel
first (existing specs are never rewritten in place); if the session's
cartography spec contains **other** projectable layers, the workbench entry
refuses and points you to the map publication panel, where the layer scope
is selectable — "Publish" here only publishes **this one** artifact and never
drags the whole map along; a vanished data
reference is rejected up front (rerun first) instead of creating an empty
publication job; the license must be declared by the author — the map
publication chain never publishes data of unknown copyright.

## Cancel and restore (v3)

- **Sync runs are cancellable**: the cancel button activates during a sync
  run (run id discovered via the run history; true-interrupt semantics;
  discovery takes about a second, during which the button stays disabled);
- **After tab switch or page reload**, polling for in-flight async runs
  resumes to completion without re-submitting; a run that finishes while you
  are on another tab is still written back (you see the terminal state when
  you return); the cell stream itself resets on reload (existing boundary)
  — completed runs are visible in history.

## Multi-instance deployments (v3)

Per-session Python runs serialize through a shared-storage lease lock:
while another instance holds the lock, sync requests get 409 and async
requests queue; a lost holder releases the lock by lease expiry without
leaving zombie runs. If the lock's shared store is temporarily unreachable,
sync requests get 503 (retryable) instead of a misleading "lock is held".


## Queued-row keep-alive (v4)

When several async runs are submitted for the same session, rows still
waiting in the queue get their leases renewed per session (at one third of
the grace period). Sweepers on other instances will **not** mistake them
for "executor lost"; when the owning process genuinely dies, rows still
converge to `PYTHON_RUN_EXECUTOR_LOST` within the existing grace period.

## Environment lock files (v4)

After a run finishes, use **Env lock** in the run history to freeze the
third-party packages **actually imported** by that run, together with their
versions, into a reproducible environment lock (data source: the sandbox's
module diff plus `importlib.metadata` versions). The lock is stored on the
run record and can be viewed and copied in the panel. A later run can
reference a locked run for **lock verification**:

- Verification is read-only (`importlib.metadata`, same interpreter prefix
  as the service process) — **nothing is ever installed**;
- Matching → accepted as usual; mismatching → the run is rejected
  (`PYTHON_ENV_LOCK_MISMATCH`) with an itemized diff (missing /
  version_mismatch, including locked vs installed versions);
- Runs without sandbox introspection (cancelled / timeout) cannot produce
  an honest lock and return typed 422 (`PYTHON_ENV_LOCK_UNAVAILABLE`).

## Run comparison (v4)

Pick **Compare** on two runs in the run history to get a side-by-side diff:
script fingerprint equality, input ref additions/removals, artifact list
diff, variable summary (name/type level only), imported packages (name and
version level), and duration delta. The panel can be cleared with one click.

## Replay as draft (v4)

**Replay** in the run history turns a historical run into a read-only draft:
original script, input refs, and environment declaration are carried over,
and **nothing auto-runs** — you review and run it yourself. Runs created
this way are marked with their source run (`replay_of_run_id`). Code provenance
is disclosed in three tiers: workspace-script runs read the file from the
workspace; workbench inline runs take the code from **this machine's local
memory** (disclosed in the banner — the server never stores inline code);
otherwise an empty code cell with an honest hint. Nothing is fabricated.

## Cell dependency graph (v4)

The **Dependency graph** toolbar action previews the current cell flow:
nodes are the steps "save as workflow" would generate and edges are static
variable references (same AST derivation; dynamic globals/eval remain out
of static reach). Cross-cell references show a blocking notice because those
variables are not passed between saved steps (saving such a flow is refused
with 422 `WORKFLOW_CROSS_CELL_VARIABLES`). Read-only; nodes are keyboard-focusable
(↑↓/Home/End) with aria labels.

## Full-page-refresh recovery (v4)

Unsaved cell drafts are stored in browser local storage (**per session**;
capacity cap 30 cells / 256 KiB, oldest dropped first). After a full page
refresh they are restored with a "restored unsaved drafts" banner; when no
session is selected yet, restore happens only if **exactly one** session has
drafts (the banner names the source session). Server-side run history
remains the authoritative view; both the banner and the toolbar offer
"clear local drafts".
