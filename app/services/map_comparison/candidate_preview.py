"""候选只读审阅投影（GOAL-20261201-06 WP06）。

在**父会话授权内**读取 scenario 候选分支的当前 MapSpec，供对比窗格渲染。
ADR-0303 的隔离不变：派生会话 id 过不了 ``require_owned_session``，API 面天然
隔离 —— 本模块不开放派生会话访问，只提供一条**受约束**的只读通道：

- 归属校验：只按 ``candidate_id`` 在本会话注册表查条目；分支会话 id 由注册表
  的 ``branch_id`` 重新派生并与条目逐字核对（注册表被篡改/跨会话条目 → 拒绝）；
  **绝不接受**客户端传入的分支会话 id；
- 零突变：只读 ``get_mapspec``，不触 ``apply_gis_mutation``、不写父会话、不触发
  adopt；基准漂移/影响分级用纯函数判定（不走会写回 stale 状态的
  ``classify_candidate_impacts``）；
- 有界：spec 序列化超过 ``MAX_PREVIEW_BYTES`` → typed ``candidate_preview_too_large``
  （只下发层清单与来源表，不下发 payload）；
- 受约束 ref：只有被该候选**当前**分支 spec 的源所引用的 ref 才可读取；父会话
  持有的 ref 从父会话 store 读，分支自产 ref 从分支 store 读。

审阅用途 ≠ 发布授权：预览恒 ``publishable=False / export_allowed=False``。
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.services.map_comparison.contracts import (
    MAX_EVIDENCE_LAYERS,
    MAX_PREVIEW_BYTES,
    PREVIEW_SCHEMA,
)
from app.services.mapspec.store import mapspec_store_instance
from app.services.mapspec_source import ref as source_ref
from app.services.scenario_harness.baseline import observe_baseline_move
from app.services.scenario_harness.candidates import candidate_summary, get_candidate
from app.services.scenario_harness.contracts import ScenarioCandidate
from app.services.scenario_harness.staleness import decide_impact_level
from app.services.simulation.whatif.branch_manager import (
    BranchError,
    branch_session_id,
    fingerprint_mapspec,
)

logger = logging.getLogger(__name__)

#: 预览机器码（封闭）。
PREVIEW_CODES = frozenset({
    "candidate_not_found",
    "candidate_ownership_invalid",
    "candidate_state_unavailable",
    "candidate_preview_too_large",
    "ref_not_referenced",
    "ref_unavailable",
    "ref_id_invalid",
})

MAX_SOURCE_ROWS = 64


class PreviewError(Exception):
    """机器可读预览错误（code ∈ PREVIEW_CODES；绝不静默）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:  # pragma: no cover - 展示用
        return f"[{self.code}] {self.message}"


async def _owned_candidate(
    session_id: str, candidate_id: str, store: Any
) -> ScenarioCandidate:
    """归属校验：候选必须属于本会话，且分支会话 id 与注册表派生值一致。"""
    candidate = await get_candidate(session_id, candidate_id, store=store)
    if candidate.session_id != session_id:
        # 跨会话条目：不泄露存在性，按不存在处理。
        raise PreviewError("candidate_not_found", "候选不存在")
    try:
        derived = branch_session_id(session_id, candidate.branch_id)
    except BranchError as exc:
        raise PreviewError("candidate_ownership_invalid", exc.message) from exc
    if derived != candidate.branch_session_id:
        raise PreviewError(
            "candidate_ownership_invalid",
            "候选分支会话与注册表派生值不一致，拒绝预览",
        )
    return candidate


async def _descriptor(store: Any, session_id: str, ref_id: str) -> Optional[Dict[str, Any]]:
    getter = getattr(store, "get_ref_descriptor", None)
    if callable(getter):
        try:
            desc = await getter(session_id, ref_id)
        except Exception:  # noqa: BLE001 — 单 ref 读失败 = 未知（按不存在处理）
            return None
        if isinstance(desc, dict):
            return desc
        return None
    return None


async def _source_rows(
    parent: str, branch: str, spec: Dict[str, Any], store: Any
) -> tuple[List[Dict[str, Any]], bool]:
    """分支 spec 的源解析表（有界 ≤ MAX_SOURCE_ROWS）；返回是否被截断。"""
    rows: List[Dict[str, Any]] = []
    truncated = False
    sources = spec.get("sources")
    if not isinstance(sources, dict):
        return rows, truncated
    for source_id, source in sources.items():
        if len(rows) >= MAX_SOURCE_ROWS:
            truncated = True
            break
        if not isinstance(source, dict):
            continue
        row: Dict[str, Any] = {"source_id": str(source_id), "ref_id": None, "resolution": "none"}
        if source.get("inlineData") is not None or source.get("data") is not None:
            row["resolution"] = "inline"
        elif isinstance(source.get("tiles"), list) and source["tiles"]:
            row["resolution"] = "tiles"
        elif isinstance(source.get("url"), str) and source["url"]:
            row["resolution"] = "url"
        else:
            ref_id = source_ref(source)
            if isinstance(ref_id, str) and ref_id:
                row["ref_id"] = ref_id
                # 分支会话自有 store 优先：同名 ref 在两侧内容不同时，候选
                # 看到的必须是分支自己的数据（继承的 ref 只存在于父会话）。
                branch_desc = await _descriptor(store, branch, ref_id)
                if branch_desc is not None:
                    row["resolution"] = "branch"
                else:
                    parent_desc = await _descriptor(store, parent, ref_id)
                    row["resolution"] = "parent" if parent_desc is not None else "missing"
        rows.append(row)
    return rows, truncated


async def _branch_revision(store: Any, branch: str) -> int:
    try:
        state = await store.get_map_state(branch)
    except Exception:  # noqa: BLE001 — 读失败 = 未知（0）
        return 0
    if not isinstance(state, dict):
        return 0
    try:
        return int(state.get("_cartographic_mutation_revision", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _spec_bytes(spec: Dict[str, Any]) -> int:
    return len(json.dumps(spec, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


async def candidate_preview(
    session_id: str, candidate_id: str, *, store: Any = None
) -> Dict[str, Any]:
    """候选只读预览投影（零突变）。错误抛 ``PreviewError`` / ``RegistryError``。"""
    if store is None:
        from app.services.session_data import session_data_manager as store  # noqa: E702

    candidate = await _owned_candidate(session_id, candidate_id, store)
    branch = candidate.branch_session_id
    out: Dict[str, Any] = {
        "schema_version": PREVIEW_SCHEMA,
        "session_id": session_id,
        "candidate": candidate_summary(candidate),
        "zero_mutation": True,
        "publishable": False,
        "export_allowed": False,
        "review_only": True,
    }
    try:
        spec = await mapspec_store_instance.get_mapspec(branch)
    except Exception as exc:  # noqa: BLE001 — 读失败如实不可用
        logger.warning("[map-comparison] candidate branch spec read failed: %s", branch)
        out.update({"available": False, "code": "candidate_state_unavailable", "detail": str(exc)[:160]})
        return out
    if not isinstance(spec, dict) or not spec:
        out.update(
            {
                "available": False,
                "code": "candidate_state_unavailable",
                "detail": "候选分支的地图不存在或已被回收",
            }
        )
        return out

    spec_bytes = await asyncio.to_thread(_spec_bytes, spec)
    sources, sources_truncated = await _source_rows(session_id, branch, spec, store)
    out["branch"] = {
        "revision": await _branch_revision(store, branch),
        "fingerprint": fingerprint_mapspec(spec)[:16],
        "spec_bytes": spec_bytes,
    }
    out["sources"] = sources
    out["sources_truncated"] = sources_truncated
    out["layer_ids"] = [
        str(layer.get("id") or "")
        for layer in (spec.get("layers") or [])[:MAX_EVIDENCE_LAYERS]
        if isinstance(layer, dict)
    ]
    out["layer_count"] = len(spec.get("layers") or []) if isinstance(spec.get("layers"), list) else 0

    # 基准漂移 + 影响分级：只读纯函数（不写回 stale 状态、不算 compare_digest）。
    move_row: Optional[Dict[str, Any]] = None
    impact = {"level": "unknown", "reasons": []}
    try:
        move = await observe_baseline_move(session_id, candidate.baseline_id, store=store)
        parent_spec = await mapspec_store_instance.get_mapspec(session_id)
        level, reasons = decide_impact_level(
            move, candidate, parent_spec if isinstance(parent_spec, dict) else None
        )
        move_row = move.model_dump(mode="json")
        impact = {"level": level, "reasons": list(reasons)[:8]}
    except Exception:  # noqa: BLE001 — 增值披露失败 = unknown（不阻断预览）
        impact = {"level": "unknown", "reasons": ["baseline_unavailable"]}
    out["baseline_move"] = move_row
    out["impact"] = impact
    out["stale_reasons"] = list(candidate.stale_reasons)[:8]

    if sources_truncated:
        out.update(
            {
                "available": True,
                "code": "candidate_preview_too_large",
                "detail": f"candidate source count exceeds {MAX_SOURCE_ROWS}",
                "spec": None,
            }
        )
        return out

    if spec_bytes > MAX_PREVIEW_BYTES:
        out.update(
            {
                "available": True,
                "code": "candidate_preview_too_large",
                "spec": None,
            }
        )
        return out
    out.update({"available": True, "code": "ok", "spec": spec})
    return out


def _validate_ref_id(ref_id: Any) -> str:
    ref = str(ref_id or "")
    if not ref or len(ref) > 128 or any(ch.isspace() for ch in ref):
        raise PreviewError("ref_id_invalid", "非法 ref_id")
    return ref


async def resolve_candidate_ref(
    session_id: str,
    candidate_id: str,
    ref_id: str,
    *,
    store: Any = None,
) -> Tuple[Any, str]:
    """受约束 ref 读取：仅当 ref 被该候选当前分支 spec 的源引用。

    返回 ``(data, resolution)``；resolution ∈ {"parent", "branch"}。不存在 /
    未被引用一律 ``ref_not_referenced``（不泄露分支内其他 ref 的存在性）。
    """
    if store is None:
        from app.services.session_data import session_data_manager as store  # noqa: E702

    ref = _validate_ref_id(ref_id)
    candidate = await _owned_candidate(session_id, candidate_id, store)
    branch = candidate.branch_session_id
    spec = await mapspec_store_instance.get_mapspec(branch)
    if not isinstance(spec, dict) or not spec:
        raise PreviewError("candidate_state_unavailable", "候选分支的地图不存在或已被回收")
    referenced: Dict[str, str] = {}
    source_rows, _ = await _source_rows(session_id, branch, spec, store)
    for row in source_rows:
        if row["ref_id"]:
            referenced[row["ref_id"]] = row["resolution"]
    resolution = referenced.get(ref)
    if resolution == "parent":
        data = await store.get(session_id, ref)
    elif resolution == "branch":
        data = await store.get(branch, ref)
    else:
        raise PreviewError("ref_not_referenced", "ref 未被该候选当前地图引用")
    if data is None:
        raise PreviewError("ref_unavailable", "ref 数据不可用（已过期或被回收）")
    return data, str(resolution)


__all__ = [
    "PREVIEW_CODES",
    "PreviewError",
    "candidate_preview",
    "resolve_candidate_ref",
]
