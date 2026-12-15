"""F04 kill-switches and bounded knobs (repo convention: ``GIS_*`` env flags).

Default ON with a one-way kill to the legacy byte-equivalent path — the same
``default-on + killable`` discipline as ``gis_context/flags.py``.
"""
from __future__ import annotations

import os
from typing import Optional


def _flag(name: str, default: str = "1") -> bool:
    return os.getenv(name, default).strip().lower() not in ("0", "false", "no", "off")


def typed_context_assembly_enabled() -> bool:
    """Master switch. ``GIS_TYPED_CONTEXT_ASSEMBLY=0`` restores the pre-F04
    ``bind_turn_prompt`` path — byte-identical on benign content (hostile
    marker shapes are neutralized on both paths; wrap-fenced domains are the
    typed path's declared hardening). Tested retirement boundary."""
    return _flag("GIS_TYPED_CONTEXT_ASSEMBLY", "1")


def harness_state_block_enabled() -> bool:
    """``GIS_HARNESS_STATE_BLOCK=0`` drops the ``[执行状态]`` projection
    (the only *new* prompt block F04 introduces) — used by the byte-equivalence
    regression and by operators who want the exact legacy prompt shape."""
    return _flag("GIS_HARNESS_STATE_BLOCK", "1")


def governor_link_enabled() -> bool:
    """``GIS_CONTEXT_GOVERNOR_LINK=0`` disables the governor plan/settle calls
    (ledger recording stays on — it is the actual-cost source of truth)."""
    return _flag("GIS_CONTEXT_GOVERNOR_LINK", "1")


def enforce_mode() -> bool:
    """``GIS_CONTEXT_BUDGET_ENFORCE=1``: allocator caps become hard (omit
    instead of warn-only). Default observe-first (ADR-0254 provisional
    discipline): caps are enforced for pools but total-window overrun is
    reported, not asserted."""
    return _flag("GIS_CONTEXT_BUDGET_ENFORCE", "0")


def provider_parallelism() -> int:
    """Upper bound on concurrently-collecting providers (bounded fan-out)."""
    raw = os.getenv("GIS_CONTEXT_PROVIDER_PARALLELISM", "6")
    try:
        value = int(raw)
    except ValueError:
        return 6
    return max(1, min(8, value))


def provider_latency_budget_s() -> float:
    """Per-provider wall-clock budget; exceeded → provider skipped with a
    receipt reason (honest omission, never a blocked turn)."""
    raw = os.getenv("GIS_CONTEXT_PROVIDER_BUDGET_S", "2.5")
    try:
        return max(0.2, min(10.0, float(raw)))
    except ValueError:
        return 2.5


def control_plane_latency_budget_s() -> float:
    """携带控制面条目（ACTIVE_TOOLS 标记）的 provider 的墙钟预算。

    可选资料超预算可以「如实省略」；控制面不行 —— 省掉它模型就只剩默认
    工具面（视觉闭环 QA Case 2 实测：内置 embedding 检索器进程内首次调用
    ~8.5s，超过 2.5s 的可选资料预算，启动后第一个回合整块丢失，模型逐个
    搜工具直到 no-progress 中止）。缺省 15s 覆盖冷启动；上限防挂死。
    """
    raw = os.getenv("GIS_CONTEXT_CONTROL_PLANE_BUDGET_S", "15")
    try:
        return max(0.2, min(120.0, float(raw)))
    except ValueError:
        return 15.0


def max_total_context_chars() -> Optional[int]:
    """Absolute char ceiling on the rendered context blocks (safety net)."""
    raw = os.getenv("GIS_CONTEXT_MAX_CHARS", "")
    try:
        return int(raw) if raw else None
    except ValueError:
        return None
