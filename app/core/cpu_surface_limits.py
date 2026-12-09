"""Tighter budgets for unauthenticated CPU-heavy preview/validate surfaces (#2388 M5).

These routes are intentionally ``exempt_from_declared_write_scopes`` (pure
function / no durable write). The global 240/min rate limit and 100 MiB body
cap leave a wide DoS window; this module names the surfaces and the tighter
budgets that RateLimitMiddleware / BodySizeLimitMiddleware apply.
"""
from __future__ import annotations

#: Path suffixes after ``/api/v1`` or ``/api/v2`` (and any future version prefix).
CPU_SURFACE_PATH_SUFFIXES: tuple[str, ...] = (
    "/atlas/jobs/preview-grid",
    "/atlas/jobs/preview-corridor",
    "/geocompute/plans/validate",
    "/data-quality/autofix/dry-run",
    "/data-quality/profile",
)

#: Per-IP sliding window (matches RateLimitMiddleware window_seconds=60).
CPU_SURFACE_MAX_REQUESTS = 30

#: Body cap for CPU surfaces (vs global 100 MiB nginx-aligned default).
CPU_SURFACE_MAX_BODY_BYTES = 2 * 1024 * 1024


def is_cpu_surface_path(path: str) -> bool:
    """True when ``path`` is an unauth CPU preview/validate surface."""
    p = (path or "").rstrip("/")
    return any(p.endswith(suf) for suf in CPU_SURFACE_PATH_SUFFIXES)


__all__ = [
    "CPU_SURFACE_PATH_SUFFIXES",
    "CPU_SURFACE_MAX_REQUESTS",
    "CPU_SURFACE_MAX_BODY_BYTES",
    "is_cpu_surface_path",
]
