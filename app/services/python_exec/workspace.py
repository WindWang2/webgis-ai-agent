"""Session-scoped workspace isolation, path containment, and file CRUD."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import logging
import os
from pathlib import Path
import re
import stat
import threading
from typing import Optional
import weakref

from app.core.config import settings
from app.services.python_exec.models import (
    PythonExecLimits,
    WorkspaceActionResult,
    WorkspaceFileEntry,
)

logger = logging.getLogger(__name__)

_INTERNAL_TOP_DIRS = frozenset({"_inputs", "__pycache__"})
_DRIVE_OR_UNC_RE = re.compile(r"^(?:[A-Za-z]:|\\\\|//)")
_SESSION_LOCKS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[str, asyncio.Lock]
] = weakref.WeakKeyDictionary()
_SESSION_LOCKS_GUARD = threading.Lock()


class WorkspaceError(ValueError):
    """Typed workspace validation or quota error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def workspaces_base_dir() -> Path:
    """Return the canonical base directory for all Python session workspaces."""
    raw_data_dir = str(getattr(settings, "DATA_DIR", "") or "").strip() or "./data"
    return Path(os.path.realpath(raw_data_dir)) / "python_workspaces"


def safe_session_segment(session_id: str) -> str:
    """Normalize a session_id into a deterministic, traversal-free directory name."""
    if not isinstance(session_id, str) or not session_id.strip():
        raise WorkspaceError("MISSING_SESSION", "session_id must be a non-empty string")
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", session_id.strip()).strip("._")
    prefix = (cleaned[:48] or "session")
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def get_workspace_root(session_id: str) -> Path:
    """Resolve the canonical workspace root for ``session_id`` without creating it."""
    base = workspaces_base_dir()
    segment = safe_session_segment(session_id)
    candidate = base / segment
    resolved = Path(os.path.realpath(candidate))
    if resolved == base or not resolved.is_relative_to(base):
        raise WorkspaceError("INVALID_WORKSPACE", "Workspace root escapes base directory")
    return resolved


def session_workspace_lock(session_id: str) -> asyncio.Lock:
    """Return a per-session ``asyncio.Lock`` scoped to the current running event loop."""
    segment = safe_session_segment(session_id)
    loop = asyncio.get_running_loop()
    with _SESSION_LOCKS_GUARD:
        per_loop = _SESSION_LOCKS.get(loop)
        if per_loop is None:
            per_loop = {}
            _SESSION_LOCKS[loop] = per_loop
        lock = per_loop.get(segment)
        if lock is None:
            lock = asyncio.Lock()
            per_loop[segment] = lock
        return lock


def _is_reparse_or_external_link(path: Path, root_real: Path) -> bool:
    """True if ``path`` is a symlink, Windows NTFS junction, or resolves outside ``root_real``."""
    try:
        if path.is_symlink():
            return True
        if hasattr(os.path, "isjunction") and os.path.isjunction(path):
            return True
        resolved = Path(os.path.realpath(path))
        return not resolved.is_relative_to(root_real)
    except OSError:
        return True


def is_multi_link_file(path: Path) -> bool:
    """True if ``path`` is a regular file whose inode has more than one directory entry.

    硬链接的路径仍在工作区内（路径围栏看不见），内容却属于工作区外的另一个
    文件名 —— 宿主凡代会话读取工作区文件的地方都以它判为不可信（F01 止血；
    根因是沙箱不是安全边界，需 OS 级隔离）。目录不按链接数判定；``lstat``
    失败不算硬链接 —— 真正读取内容的地方另有打开后的 ``fstat`` 复核兜底。
    """
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and int(st.st_nlink) > 1


#: F209 纵深：文件 birthtime 与工作区根创建时间的容差（抵御时钟/粗粒度 FS 抖动）。
_BIRTHTIME_TOLERANCE_S = 2.0


def _birthtime(st: os.stat_result) -> Optional[float]:
    value = getattr(st, "st_birthtime", None)
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def is_foreign_workspace_file(path: Path, workspace_root: Path) -> bool:
    """True if ``path`` was created before the workspace root (moved in from outside).

    F209 纵深：``os.rename``/``os.replace`` 保留文件的创建（birth）时间。审计
    钩子已拦截跨根 rename；若用户经 ctypes 直调系统调用绕过审计钩子把工作区
    外文件移入工作区，该文件的 birthtime 仍早于会话工作区根，宿主据此拒绝
    读取/导出（不暴露 birthtime 的平台或文件系统降级为 False，由审计钩子与
    硬链接复核兜底）。
    """
    try:
        root_real = Path(os.path.realpath(workspace_root))
        root_stat = os.stat(root_real)
        path_stat = os.lstat(path)
    except OSError:
        return False
    file_birth = _birthtime(path_stat)
    root_birth = _birthtime(root_stat)
    if file_birth is None or root_birth is None:
        return False
    return file_birth < root_birth - _BIRTHTIME_TOLERANCE_S


def read_single_link_bytes(
    path: Path,
    limit: Optional[int] = None,
    *,
    workspace_root: Optional[Path] = None,
) -> Optional[bytes]:
    """Read ``path`` only if single-link regular file and not a foreign moved-in file.

    先打开再对**已打开的描述符** ``fstat`` 复核链接数：只凭路径 ``lstat`` 时，
    检查与打开之间路径可被换成硬链接（TOCTOU）—— 读到的是换链后的 inode，
    只有 ``fstat`` 能发现。
    F315：统一在此兜底 ``is_foreign_workspace_file`` 出生时间检查（未显式传
    ``workspace_root`` 且路径位于 ``workspaces_base_dir()`` 下时自动推断会话根），
    回放草稿、脚本指纹与文本读取共用同一守卫。
    返回 None = 拒绝读取（硬链接 / 外来文件 / 非普通文件）；OSError 原样上抛。
    """
    with path.open("rb") as handle:
        st = os.fstat(handle.fileno())
        if not stat.S_ISREG(st.st_mode) or int(st.st_nlink) > 1:
            return None
        ws_root = workspace_root
        if ws_root is None:
            try:
                base_real = Path(os.path.realpath(workspaces_base_dir()))
                path_abs = Path(os.path.abspath(str(path)))
                rel = path_abs.relative_to(base_real)
                if len(rel.parts) >= 2:
                    ws_root = Path(base_real) / rel.parts[0]
            except Exception:  # noqa: BLE001 — 非工作区路径不强加出生时间门
                ws_root = None
        if ws_root is not None and is_foreign_workspace_file(path, Path(ws_root)):
            return None
        if limit is None:
            return handle.read()
        return handle.read(limit)


def ensure_workspace(session_id: str) -> Path:
    """Create (if absent) and verify the session workspace root and ``_inputs/``."""
    base = workspaces_base_dir()
    base.mkdir(parents=True, exist_ok=True)
    base_real = Path(os.path.realpath(base))
    segment = safe_session_segment(session_id)
    candidate = base_real / segment
    if os.path.lexists(candidate) or (hasattr(os.path, "isjunction") and os.path.isjunction(candidate)):
        if _is_reparse_or_external_link(candidate, base_real):
            raise WorkspaceError("INVALID_WORKSPACE", "Workspace root link escapes base directory")
    candidate.mkdir(parents=True, exist_ok=True)
    root_real = Path(os.path.realpath(candidate))
    if root_real == base_real or not root_real.is_relative_to(base_real):
        raise WorkspaceError("INVALID_WORKSPACE", "Workspace root escapes base directory")
    inputs_dir = root_real / "_inputs"
    if os.path.lexists(inputs_dir) or (hasattr(os.path, "isjunction") and os.path.isjunction(inputs_dir)):
        if _is_reparse_or_external_link(inputs_dir, root_real):
            raise WorkspaceError("INVALID_WORKSPACE", "_inputs link escapes workspace")
    inputs_dir.mkdir(parents=True, exist_ok=True)
    return root_real


def resolve_workspace_path(
    workspace_root: Path,
    rel_path: str,
    *,
    allow_internal: bool = False,
) -> Path:
    """Resolve ``rel_path`` strictly inside ``workspace_root`` (fail-closed)."""
    if not isinstance(rel_path, str):
        raise WorkspaceError("VALIDATION_ERROR", "Path must be a string")
    if "\x00" in rel_path:
        raise WorkspaceError("VALIDATION_ERROR", "Path contains NUL byte")
    stripped = rel_path.strip()
    if not stripped:
        raise WorkspaceError("VALIDATION_ERROR", "Path must not be empty")
    if stripped.startswith(("/", "\\")) or _DRIVE_OR_UNC_RE.match(stripped) or os.path.isabs(stripped):
        raise WorkspaceError("VALIDATION_ERROR", f"Absolute path is not allowed: {rel_path}")

    parts = [p for p in re.split(r"[\\/]+", stripped) if p not in ("", ".")]
    if not parts:
        raise WorkspaceError("VALIDATION_ERROR", f"Invalid workspace relative path: {rel_path}")
    if any(part == ".." for part in parts):
        raise WorkspaceError("VALIDATION_ERROR", f"Path traversal ('..') is not allowed: {rel_path}")
    if not allow_internal and parts[0] in _INTERNAL_TOP_DIRS:
        raise WorkspaceError(
            "VALIDATION_ERROR",
            f"Access to internal directory '{parts[0]}' is not permitted for this operation",
        )

    root_real = Path(os.path.realpath(workspace_root))
    candidate = root_real.joinpath(*parts)

    # Walk each existing prefix component so symlinks/junctions (even dangling ones) cannot escape.
    cursor = root_real
    for part in parts:
        cursor = cursor / part
        if os.path.lexists(cursor) or (hasattr(os.path, "isjunction") and os.path.isjunction(cursor)):
            try:
                cursor_real = Path(os.path.realpath(cursor))
            except OSError as exc:
                raise WorkspaceError(
                    "VALIDATION_ERROR",
                    f"Link target cannot be resolved inside workspace: {rel_path}",
                ) from exc
            if not cursor_real.is_relative_to(root_real):
                raise WorkspaceError(
                    "VALIDATION_ERROR",
                    f"Symlink target escapes workspace boundary: {rel_path}",
                )

    resolved = Path(os.path.realpath(candidate))
    if resolved == root_real or not resolved.is_relative_to(root_real):
        raise WorkspaceError("VALIDATION_ERROR", f"Path escapes workspace root: {rel_path}")
    if not allow_internal:
        resolved_parts = resolved.relative_to(root_real).parts
        if resolved_parts and resolved_parts[0] in _INTERNAL_TOP_DIRS:
            raise WorkspaceError(
                "VALIDATION_ERROR",
                f"Resolved path enters protected directory '{resolved_parts[0]}'",
            )
    return resolved


def _is_ignored_artifact_name(filename: str) -> bool:
    return filename.endswith((".pyc", ".pyo"))


def workspace_snapshot(
    workspace_root: Path,
    *,
    include_inputs: bool = False,
) -> dict[str, tuple[int, int]]:
    """Capture ``{rel_posix_path: (size, mtime_ns)}`` for diffing created/modified outputs."""
    root_real = Path(os.path.realpath(workspace_root))
    if not root_real.is_dir():
        return {}
    snapshot: dict[str, tuple[int, int]] = {}
    for current_dir, dirnames, filenames in os.walk(root_real, followlinks=False):
        dir_path = Path(current_dir)
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            if dname == "__pycache__":
                continue
            if not include_inputs and dir_path == root_real and dname == "_inputs":
                continue
            if _is_reparse_or_external_link(dir_path / dname, root_real):
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            if _is_ignored_artifact_name(fname):
                continue
            fpath = dir_path / fname
            if _is_reparse_or_external_link(fpath, root_real):
                continue
            # F01 止血：硬链接文件不进快照 —— 既不成为产物候选，也不进 created/modified 投影。
            if is_multi_link_file(fpath):
                # 沙箱已拒绝 os.link：工作区里出现硬链接 = 绕过（如 ctypes 直调）或
                # 修复前残留 —— 留告警便于排查，不静默。
                logger.warning(
                    "[python_exec_workspace] hard-linked file excluded from snapshot path=%s",
                    fpath.relative_to(root_real).as_posix(),
                )
                continue
            # F209 纵深：早于工作区根创建时间的文件（跨根 rename 移入）不进快照。
            if is_foreign_workspace_file(fpath, root_real):
                logger.warning(
                    "[python_exec_workspace] foreign-birthtime file excluded from snapshot path=%s",
                    fpath.relative_to(root_real).as_posix(),
                )
                continue
            try:
                st = fpath.stat()
            except OSError:
                continue
            rel_posix = fpath.relative_to(root_real).as_posix()
            snapshot[rel_posix] = (int(st.st_size), int(st.st_mtime_ns))
    return snapshot


def compute_workspace_usage(workspace_root: Path) -> tuple[int, int]:
    """Return ``(file_count, total_bytes)`` across the workspace (excluding ``__pycache__``)."""
    root_real = Path(os.path.realpath(workspace_root))
    if not root_real.is_dir():
        return 0, 0
    file_count = 0
    total_bytes = 0
    for current_dir, dirnames, filenames in os.walk(root_real, followlinks=False):
        dir_path = Path(current_dir)
        dirnames[:] = [
            d for d in dirnames
            if d != "__pycache__" and not _is_reparse_or_external_link(dir_path / d, root_real)
        ]
        for fname in filenames:
            if _is_ignored_artifact_name(fname):
                continue
            fpath = dir_path / fname
            if _is_reparse_or_external_link(fpath, root_real):
                continue
            try:
                st = fpath.stat()
            except OSError:
                continue
            file_count += 1
            total_bytes += int(st.st_size)
    return file_count, total_bytes


def enforce_workspace_quota(
    workspace_root: Path,
    limits: PythonExecLimits,
    *,
    incoming_bytes: int = 0,
    incoming_files: int = 0,
) -> tuple[int, int]:
    """Verify file count and total bytes fit inside ``limits``; raise ``WorkspaceError`` if not."""
    file_count, total_bytes = compute_workspace_usage(workspace_root)
    if file_count + incoming_files > limits.max_workspace_files:
        raise WorkspaceError(
            "WORKSPACE_QUOTA_EXCEEDED",
            f"Workspace file limit exceeded ({file_count + incoming_files} > {limits.max_workspace_files})",
        )
    if total_bytes + incoming_bytes > limits.max_workspace_bytes:
        raise WorkspaceError(
            "WORKSPACE_QUOTA_EXCEEDED",
            f"Workspace byte limit exceeded ({total_bytes + incoming_bytes} > {limits.max_workspace_bytes})",
        )
    return file_count, total_bytes


def list_files(
    workspace_root: Path,
    subdir: Optional[str] = None,
) -> WorkspaceActionResult:
    """List regular files inside the workspace or an optional workspace subdirectory."""
    root_real = Path(os.path.realpath(workspace_root))
    if subdir is not None and subdir.strip() not in ("", "."):
        try:
            # F188：``_inputs/`` 是内部暂存目录 —— 用户 / LLM 可见的列表不枚举它
            # （暂存链路不经 list_files，不受影响）。
            scan_root = resolve_workspace_path(root_real, subdir, allow_internal=False)
        except WorkspaceError as exc:
            return WorkspaceActionResult(
                ok=False,
                action="list",
                path=subdir,
                error_code=exc.code,
                error_message=exc.message,
                summary=exc.message,
            )
        if not scan_root.is_dir():
            return WorkspaceActionResult(
                ok=False,
                action="list",
                path=subdir,
                error_code="NOT_FOUND",
                error_message=f"Directory not found: {subdir}",
                summary=f"Directory not found: {subdir}",
            )
    else:
        scan_root = root_real

    entries: list[WorkspaceFileEntry] = []
    total_bytes = 0
    for current_dir, dirnames, filenames in os.walk(scan_root, followlinks=False):
        dir_path = Path(current_dir)
        # 根列表不下钻 ``_inputs/``（同 workspace_snapshot 口径）。
        dirnames[:] = sorted(
            d for d in dirnames
            if d != "__pycache__"
            and not (dir_path == root_real and d == "_inputs")
            and not _is_reparse_or_external_link(dir_path / d, root_real)
        )
        for fname in sorted(filenames):
            if _is_ignored_artifact_name(fname):
                continue
            fpath = dir_path / fname
            if _is_reparse_or_external_link(fpath, root_real):
                continue
            try:
                st = fpath.stat()
            except OSError:
                continue
            rel_posix = fpath.relative_to(root_real).as_posix()
            mtime_iso = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
            entries.append(
                WorkspaceFileEntry(
                    path=rel_posix,
                    bytes=int(st.st_size),
                    modified_at=mtime_iso,
                )
            )
            total_bytes += int(st.st_size)

    return WorkspaceActionResult(
        ok=True,
        action="list",
        path=subdir.strip() if subdir and subdir.strip() not in ("", ".") else ".",
        files=entries,
        bytes=total_bytes,
        summary=f"Listed {len(entries)} file(s) ({total_bytes} bytes).",
    )


def _hardlink_not_allowed(rel_path: str) -> WorkspaceActionResult:
    """Typed refusal for a hard-linked workspace file (never returns content)."""
    msg = f"File is a hard link and cannot be read: {rel_path}"
    return WorkspaceActionResult(
        ok=False,
        action="read",
        path=rel_path,
        error_code="HARDLINK_NOT_ALLOWED",
        error_message=msg,
        summary=msg,
    )


def _foreign_file_not_allowed(rel_path: str) -> WorkspaceActionResult:
    """Typed refusal for a workspace file created before the workspace root (F209)."""
    msg = f"File predates the workspace and cannot be read: {rel_path}"
    return WorkspaceActionResult(
        ok=False,
        action="read",
        path=rel_path,
        error_code="FOREIGN_FILE_NOT_ALLOWED",
        error_message=msg,
        summary=msg,
    )


def read_text_file(
    workspace_root: Path,
    rel_path: str,
    max_bytes: int = 16384,
) -> WorkspaceActionResult:
    """Read a UTF-8 text file from the workspace (bounded by ``max_bytes``)."""
    capped_bytes = max(256, min(int(max_bytes), 65536))
    try:
        target = resolve_workspace_path(workspace_root, rel_path, allow_internal=True)
    except WorkspaceError as exc:
        return WorkspaceActionResult(
            ok=False,
            action="read",
            path=rel_path,
            error_code=exc.code,
            error_message=exc.message,
            summary=exc.message,
        )

    if not target.is_file():
        msg = f"File not found: {rel_path}"
        return WorkspaceActionResult(
            ok=False,
            action="read",
            path=rel_path,
            error_code="NOT_FOUND",
            error_message=msg,
            summary=msg,
        )

    # F01 止血：硬链接的路径在工作区内，内容却属于工作区外的另一个文件名。
    if is_multi_link_file(target):
        return _hardlink_not_allowed(rel_path)
    # F209 纵深：早于工作区根创建时间的文件（跨根 rename 移入）不读取。
    if is_foreign_workspace_file(target, workspace_root):
        return _foreign_file_not_allowed(rel_path)
    raw_size = int(target.stat().st_size)
    chunk = read_single_link_bytes(target, limit=capped_bytes + 1)
    if chunk is None:
        # lstat 与 open 之间被换成硬链接 —— 打开后的 fstat 复核命中。
        return _hardlink_not_allowed(rel_path)
    truncated = len(chunk) > capped_bytes
    if truncated:
        chunk = chunk[:capped_bytes]
    text = chunk.decode("utf-8", errors="replace")
    rel_posix = target.relative_to(Path(os.path.realpath(workspace_root))).as_posix()
    return WorkspaceActionResult(
        ok=True,
        action="read",
        path=rel_posix,
        content=text,
        truncated=truncated,
        bytes=raw_size,
        summary=f"Read {rel_posix} ({len(chunk)} of {raw_size} bytes){' [truncated]' if truncated else ''}.",
    )


def write_text_file(
    workspace_root: Path,
    rel_path: str,
    content: str,
    limits: Optional[PythonExecLimits] = None,
) -> WorkspaceActionResult:
    """Write UTF-8 text to a workspace-relative path (disallows ``_inputs/`` & ``__pycache__/``)."""
    active_limits = limits or PythonExecLimits()
    if not isinstance(content, str):
        return WorkspaceActionResult(
            ok=False,
            action="write",
            path=rel_path,
            error_code="VALIDATION_ERROR",
            error_message="content must be a string",
            summary="content must be a string",
        )
    encoded = content.encode("utf-8")
    if len(encoded) > active_limits.max_code_bytes:
        msg = f"File content exceeds max allowed size ({len(encoded)} > {active_limits.max_code_bytes} bytes)"
        return WorkspaceActionResult(
            ok=False,
            action="write",
            path=rel_path,
            error_code="VALIDATION_ERROR",
            error_message=msg,
            summary=msg,
        )

    try:
        target = resolve_workspace_path(workspace_root, rel_path, allow_internal=False)
        root_real = Path(os.path.realpath(workspace_root))
        existing_size = int(target.stat().st_size) if target.exists() and target.is_file() else 0
        delta_bytes = max(0, len(encoded) - existing_size)
        delta_files = 0 if target.exists() else 1
        enforce_workspace_quota(
            root_real,
            active_limits,
            incoming_bytes=delta_bytes,
            incoming_files=delta_files,
        )
    except WorkspaceError as exc:
        return WorkspaceActionResult(
            ok=False,
            action="write",
            path=rel_path,
            error_code=exc.code,
            error_message=exc.message,
            summary=exc.message,
        )

    if target.exists() and target.is_dir():
        msg = f"Target path is a directory: {rel_path}"
        return WorkspaceActionResult(
            ok=False,
            action="write",
            path=rel_path,
            error_code="VALIDATION_ERROR",
            error_message=msg,
            summary=msg,
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    # F01 止血：不能先截断再检查——write_bytes 会把工作区外同一 inode 的文件
    # 一并清空。先以不截断方式打开，复核已打开描述符的链接数后再 ftruncate。
    # O_NOFOLLOW 在支持的平台上拒绝检查后被换成符号链接的最终路径分量。
    fd = os.open(
        target,
        os.O_WRONLY | os.O_CREAT | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or int(opened.st_nlink) > 1:
            os.close(fd)
            fd = -1
            msg = f"File is a hard link and cannot be written: {rel_path}"
            return WorkspaceActionResult(
                ok=False,
                action="write",
                path=rel_path,
                error_code="HARDLINK_NOT_ALLOWED",
                error_message=msg,
                summary=msg,
            )
        os.ftruncate(fd, 0)
        with os.fdopen(fd, "wb") as handle:
            fd = -1  # fdopen 接管描述符；异常出口不重复关闭。
            handle.write(encoded)
    finally:
        if fd >= 0:
            os.close(fd)
    rel_posix = target.relative_to(Path(os.path.realpath(workspace_root))).as_posix()
    return WorkspaceActionResult(
        ok=True,
        action="write",
        path=rel_posix,
        bytes=len(encoded),
        summary=f"Wrote {rel_posix} ({len(encoded)} bytes).",
    )


def delete_file(workspace_root: Path, rel_path: str) -> WorkspaceActionResult:
    """Delete a regular file inside the workspace (disallows ``_inputs/`` & ``__pycache__/``)."""
    try:
        target = resolve_workspace_path(workspace_root, rel_path, allow_internal=False)
    except WorkspaceError as exc:
        return WorkspaceActionResult(
            ok=False,
            action="delete",
            path=rel_path,
            error_code=exc.code,
            error_message=exc.message,
            summary=exc.message,
        )

    if not target.exists() or target.is_dir():
        msg = f"File not found: {rel_path}"
        return WorkspaceActionResult(
            ok=False,
            action="delete",
            path=rel_path,
            error_code="NOT_FOUND",
            error_message=msg,
            summary=msg,
        )

    size = int(target.stat().st_size)
    target.unlink()
    rel_posix = target.relative_to(Path(os.path.realpath(workspace_root))).as_posix()
    return WorkspaceActionResult(
        ok=True,
        action="delete",
        path=rel_posix,
        bytes=size,
        summary=f"Deleted {rel_posix}.",
    )
