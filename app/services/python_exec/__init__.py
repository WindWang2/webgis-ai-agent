"""Isolated Python sandbox execution service for WebGIS AI Agent."""
from __future__ import annotations

from app.services.python_exec.artifacts import (
    ArtifactCollectionResult,
    collect_and_register_outputs,
)
from app.services.python_exec.models import (
    ExportedArtifact,
    PythonExecLimits,
    PythonExecOutcome,
    ResultImageEntry,
    StagedInput,
    WorkspaceActionResult,
    WorkspaceFileEntry,
)
from app.services.python_exec.runner import run_python_in_session
from app.services.python_exec.staging import (
    StagingError,
    prune_staged_inputs,
    stage_inputs,
)
from app.services.python_exec.workspace import (
    WorkspaceError,
    compute_workspace_usage,
    delete_file,
    enforce_workspace_quota,
    ensure_workspace,
    get_workspace_root,
    list_files,
    read_text_file,
    resolve_workspace_path,
    safe_session_segment,
    session_workspace_lock,
    workspace_snapshot,
    workspaces_base_dir,
    write_text_file,
)

__all__ = [
    "ArtifactCollectionResult",
    "ExportedArtifact",
    "PythonExecLimits",
    "PythonExecOutcome",
    "ResultImageEntry",
    "StagedInput",
    "StagingError",
    "WorkspaceActionResult",
    "WorkspaceError",
    "WorkspaceFileEntry",
    "collect_and_register_outputs",
    "compute_workspace_usage",
    "delete_file",
    "enforce_workspace_quota",
    "ensure_workspace",
    "get_workspace_root",
    "list_files",
    "prune_staged_inputs",
    "read_text_file",
    "resolve_workspace_path",
    "run_python_in_session",
    "safe_session_segment",
    "session_workspace_lock",
    "stage_inputs",
    "workspace_snapshot",
    "workspaces_base_dir",
    "write_text_file",
]
